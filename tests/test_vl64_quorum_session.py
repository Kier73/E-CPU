"""SOI-004: real VL-64 worker migration with M1/M3-authoritative app state."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from threading import Event, Thread

import pytest

from mailcpu import HeadlessOS
from mailcpu.computational_host import (
    ComputationalBackendError,
    ComputationalHostReceipt,
    LocalComputationalHost,
)
from mailcpu.computational_objects import ComputationalObjectStore
from mailcpu.computational_session import (
    ComputationalSessionConflictError,
    ComputationalSessionStore,
)
from mailcpu.computational_transition import (
    ComputationalSessionTransitionAdapter,
    ComputationalTransitionError,
)
from mailcpu.model import Instruction, Op, Program
from mailcpu.recovery_lineage import RecoveryLineageAuthority, RecoveryLineageCoordinator
from mailcpu.seed_commit_quorum import SeedCommitMembership
from mailcpu.stream_os_session import OS_STATE_SCHEMA, restore_headless_state, serialize_headless_state
from mailcpu.vl64_runtime import (
    VL64BackendAdapter, _installed_vld, admit_vl64_runtime, vl64_backend_profile,
)
from mailcpu.vl64_session import (
    VL64QuorumSessionBackend,
    encode_vl64_session_operation,
    vl64_session_backend_fingerprint,
    vl64_session_contract,
)

try:
    vld = _installed_vld()
except ComputationalBackendError as _exc:
    pytest.skip(str(_exc), allow_module_level=True)

GENESIS = hashlib.sha256(b"mailcpu-recovery-lineage-genesis-v1").hexdigest()


class PageBacking:
    """M1 immutable 4KiB pages outside every disposable VL-64 worker process."""

    page_size = 4096

    def __init__(self) -> None:
        """Create the controller-owned content-addressed page table."""
        self.pages: dict[str, bytes] = {}

    def put_page(self, data: bytes) -> str:
        """Store immutable exact-size data under its SHA-256 address."""
        if not isinstance(data, bytes) or len(data) != self.page_size:
            raise ValueError("page geometry differs")
        digest = hashlib.sha256(data).hexdigest()
        if self.pages.setdefault(digest, data) != data:
            raise ValueError("page collision")
        return digest

    def get_page(self, digest: str) -> bytes:
        """Resolve an immutable page by the digest admitted earlier."""
        return self.pages[digest]


def _reference():
    """Construct an E-CPU M2 backend over VL-64's actual installed source."""
    manifest, root = admit_vl64_runtime()
    profile = vl64_backend_profile(manifest)
    return LocalComputationalHost(
        host_id="reference-vl64",
        manifest=manifest, artifact_root=root, profile=profile,
        adapter=VL64BackendAdapter(),
    )


def _store(root: Path, backing: PageBacking, reference: LocalComputationalHost):
    """Attach real durable three-member lineage journals to one OS session."""
    membership = SeedCommitMembership(
        "vl64-app-session", 1, ("A", "B", "C"), "A", 1, GENESIS,
    )
    authorities = {
        member: RecoveryLineageAuthority(
            membership, member, root / "authorities" / f"{member}.jsonl"
        ) for member in membership.member_ids
    }
    lineage = RecoveryLineageCoordinator(membership, authorities)
    return ComputationalSessionStore(
        root / "sessions",
        ComputationalObjectStore(backing, chunk_size=4096),
        lineage,
        artifact_manifest_digest=reference.manifest.manifest_digest,
        backend_fingerprint=vl64_session_backend_fingerprint(reference),
        state_schema_id=OS_STATE_SCHEMA,
        state_media_type="application/json",
    )


def _initial_os() -> bytes:
    """Boot native MailCPU work whose state changes during VL-64 operations."""
    machine = HeadlessOS()
    pid = machine.spawn(
        Program((
            Instruction(Op.SET, ("steps_remaining", 4)),
            Instruction(Op.SET, ("negative_one", -1)),
            Instruction(Op.ADD, ("steps_remaining", "steps_remaining", "negative_one")),
            Instruction(Op.ADD, ("steps_remaining", "steps_remaining", "negative_one")),
            Instruction(Op.ADD, ("steps_remaining", "steps_remaining", "negative_one")),
            Instruction(Op.HALT),
        )),
        "vl64-app-native-supervisor",
    )
    machine.run(max_ticks=1)
    assert machine.process(pid).status == "runnable"
    return serialize_headless_state(machine)


def _worker_env(repo_root: Path) -> dict[str, str]:
    """Absolutize inherited PYTHONPATH entries and prepend repo_root for cwd-isolated workers."""
    env = os.environ.copy()
    resolved: list[str] = [str(repo_root.resolve())]
    for entry in env.get("PYTHONPATH", "").split(os.pathsep):
        if not entry:
            continue
        abs_entry = str(Path(entry).resolve())
        if abs_entry not in resolved:
            resolved.append(abs_entry)
    env["PYTHONPATH"] = os.pathsep.join(resolved)
    return env


def _remote(
    remote_host: str, process_ids: list[int], reference: LocalComputationalHost,
):
    """Bind a disposable independent Python interpreter to one admitted host ID."""
    def execute(operation, operation_id, arguments, context):
        """Rebind the exact M3 context to a fresh one-shot real VL-64 process."""
        request = {
            "schema": "mailcpu.vl64-one-shot-host.v1",
            "host_id": remote_host,
            "context_binding_digest": context.binding_digest,
            "artifact_manifest_digest": reference.manifest.manifest_digest,
            "backend_fingerprint": reference.profile.fingerprint,
            "operation_id": operation_id,
            "session_id": context.session_id,
            "logical_time": context.logical_time,
            "operation": operation,
            "arguments": arguments,
        }
        repo_root = Path(__file__).resolve().parents[1]
        worker = subprocess.Popen(
            [sys.executable, "-m", "mailcpu.vl64_worker"],
            cwd=repo_root,
            env=_worker_env(repo_root),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        process_ids.append(worker.pid)
        output, error = worker.communicate(
            json.dumps(request, sort_keys=True, separators=(",", ":")).encode("utf-8"),
            timeout=30,
        )
        if worker.returncode != 0:
            raise RuntimeError(error.decode("utf-8", errors="replace")[-1200:])
        return json.loads(output)
    return execute


def _adapter(store, reference, remote):
    """Use original M3 session adapter with the native VL-64 state backend."""
    backend = VL64QuorumSessionBackend(
        reference, remote, allowed_remote_hosts=frozenset({"host-a", "host-b"}),
    )
    return backend, ComputationalSessionTransitionAdapter(
        store, vl64_session_contract(reference), backend,
    )


def _result(os_bytes, operation_id, logical_time):
    """Read a committed application result from the restored native OS VFS."""
    os_state = restore_headless_state(os_bytes)
    path = f"/vl64/results/{logical_time:08d}_{operation_id}.json"
    return json.loads(os_state.environment.kernel.fs.read_file(path))


def _affine(b: int):
    """Encode the genuine VL-64 long-horizon navigation operation."""
    return encode_vl64_session_operation(
        "affine.navigate",
        {"a": 5, "b": b, "x0": 3, "steps": 10**12 + 13, "modulus": 257},
    )


def test_full_vl64_app_history_survives_two_real_process_rehosts_and_m3_reopen(tmp_path: Path) -> None:
    """Native VFS results and VM supervisor state continue under one quorum identity."""
    reference = _reference()
    backing = PageBacking()
    store = _store(tmp_path, backing, reference)
    genesis = store.create_session(_initial_os())
    pids: list[int] = []
    backend_a, adapter_a = _adapter(store, reference, _remote("host-a", pids, reference))
    first = adapter_a.apply(
        _affine(1), operation_id="first", expected_revision=genesis.revision,
        expected_checkpoint_digest=genesis.checkpoint_digest,
    )
    assert first.revision == 2
    one = _result(first.state_bytes, "first", 1)
    assert one["result"]["value"] == vld.affine_navigate(5, 1, 3, 10**12 + 13, 257)
    assert one["logical_time"] == 1

    # Dispose local worker authority, reopen M3 and continue on another host.
    new_store = _store(tmp_path, backing, reference)
    backend_b, adapter_b = _adapter(new_store, reference, _remote("host-b", pids, reference))
    second = adapter_b.apply(
        _affine(2), operation_id="second",
        expected_revision=first.revision,
        expected_checkpoint_digest=first.checkpoint_digest,
    )
    assert second.revision == 3
    assert len(pids) == 2 and pids[0] != pids[1]
    assert _result(second.state_bytes, "first", 1) == one
    two = _result(second.state_bytes, "second", 2)
    assert two["result"]["value"] == vld.affine_navigate(5, 2, 3, 10**12 + 13, 257)
    assert two["result"]["value"] != one["result"]["value"]
    assert backend_a.remote_calls == backend_b.remote_calls == 1
    latest = _store(tmp_path, backing, reference).load_latest()
    assert latest.revision == 3
    assert latest.checkpoint_digest == second.checkpoint_digest
    assert latest.state_bytes == second.state_bytes
    assert latest.checkpoint.predecessor_checkpoint_digest == first.checkpoint_digest
    assert latest.checkpoint.predecessor_lineage_digest == first.lineage_manifest.digest

    def forbidden(*_args):
        """A lost reply must replay without creating a third VL-64 interpreter."""
        raise AssertionError("committed VL64 replay re-entered remote host")

    replay_backend, replay_adapter = _adapter(_store(tmp_path, backing, reference), reference, forbidden)
    replay = replay_adapter.apply(
        _affine(2), operation_id="second",
        expected_revision=first.revision,
        expected_checkpoint_digest=first.checkpoint_digest,
    )
    assert replay.replayed
    assert replay.checkpoint_digest == second.checkpoint_digest
    assert replay_backend.remote_calls == 0
    assert len(pids) == 2


def test_forged_vl64_receipt_and_context_are_rejected_before_m3_commit(tmp_path: Path) -> None:
    """Changed output with a valid reconstructed M2 receipt still fails semantic equivalence."""
    reference = _reference()
    backing = PageBacking()
    store = _store(tmp_path, backing, reference)
    genesis = store.create_session(_initial_os())

    def changed_context(operation, operation_id, arguments, context):
        """Corrupt the echoed context digest without altering the VL-64 computation."""
        result = _remote("host-a", [], reference)(operation, operation_id, arguments, context)
        result["context_binding_digest"] = "0" * 64
        return result

    backend, adapter = _adapter(store, reference, changed_context)
    with pytest.raises(ComputationalTransitionError, match="context"):
        adapter.apply(_affine(1), operation_id="wrong-context")
    assert store.load_latest().checkpoint_digest == genesis.checkpoint_digest

    def forged_value(operation, operation_id, arguments, context):
        """Reissue a well-formed receipt over a different, incorrect output."""
        result = _remote("host-a", [], reference)(operation, operation_id, arguments, context)
        result["output"]["result"]["value"] += 1
        old = ComputationalHostReceipt.from_dict(result["receipt"])
        output_bytes = json.dumps(
            result["output"], sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        ).encode("utf-8")
        result["receipt"] = ComputationalHostReceipt.create(
            host_id=old.host_id,
            artifact_manifest_digest=old.artifact_manifest_digest,
            backend_fingerprint=old.backend_fingerprint,
            request_id=old.request_id, workload_id=old.workload_id,
            logical_time=old.logical_time, input_digest=old.input_digest,
            output_digest=hashlib.sha256(output_bytes).hexdigest(),
            output_size_bytes=len(output_bytes),
        ).to_dict()
        return result

    forged_backend, forged_adapter = _adapter(store, reference, forged_value)
    with pytest.raises(ComputationalTransitionError, match="reference"):
        forged_adapter.apply(_affine(1), operation_id="forged-output")
    assert forged_backend.remote_calls == 1
    assert store.load_latest().checkpoint_digest == genesis.checkpoint_digest


def test_old_real_vl64_worker_cannot_publish_after_new_host_wins_m3(tmp_path: Path) -> None:
    """An independently executed valid result remains obsolete after a competing CAS."""
    reference = _reference()
    backing = PageBacking()
    store = _store(tmp_path, backing, reference)
    initial = store.create_session(_initial_os())
    staged = Event()
    release = Event()
    old_outcomes: list[object] = []
    pids = []

    def delayed_old_host(operation, operation_id, arguments, context):
        """Run actual VL-64 in host-a but hold its output until host-b commits."""
        result = _remote("host-a", pids, reference)(operation, operation_id, arguments, context)
        staged.set()
        assert release.wait(timeout=30)
        return result

    old_backend, old_adapter = _adapter(store, reference, delayed_old_host)
    new_backend, new_adapter = _adapter(store, reference, _remote("host-b", pids, reference))
    def old_writer():
        """Attempt obsolete publication from the prior M3 state coordinate."""
        try:
            old_outcomes.append(old_adapter.apply(
                _affine(1), operation_id="obsolete",
                expected_revision=initial.revision,
                expected_checkpoint_digest=initial.checkpoint_digest,
            ))
        except Exception as exc:
            old_outcomes.append(exc)

    thread = Thread(target=old_writer, name="old-vl64-host", daemon=True)
    thread.start()
    try:
        assert staged.wait(timeout=30)
        accepted = new_adapter.apply(
            _affine(2), operation_id="winner",
            expected_revision=initial.revision,
            expected_checkpoint_digest=initial.checkpoint_digest,
        )
    finally:
        release.set()
        thread.join(timeout=30)
    assert not thread.is_alive()
    assert len(old_outcomes) == 1
    assert isinstance(old_outcomes[0], ComputationalSessionConflictError)
    assert old_backend.remote_calls == new_backend.remote_calls == 1
    assert len(pids) == 2 and pids[0] != pids[1]
    latest = store.load_latest()
    assert latest.checkpoint_digest == accepted.checkpoint_digest
    assert _result(latest.state_bytes, "winner", 1)["result"]["value"] == vld.affine_navigate(
        5, 2, 3, 10**12 + 13, 257
    )
    assert not any("obsolete" in item for item in restore_headless_state(latest.state_bytes).environment.kernel.fs.listdir("/vl64/results"))


def test_lost_worker_result_recovers_from_latest_m3_os_state(tmp_path: Path) -> None:
    """A killed/unreachable observer cannot advance M3; a replacement can."""
    reference = _reference()
    backing = PageBacking()
    store = _store(tmp_path, backing, reference)
    genesis = store.create_session(_initial_os())

    def interrupted(operation, operation_id, arguments, context):
        """Execute a real VL64 child then lose its response before M3 publication."""
        _remote("host-a", [], reference)(operation, operation_id, arguments, context)
        raise ConnectionError("injected loss of VL64 worker response")

    backend, adapter = _adapter(store, reference, interrupted)
    with pytest.raises(ComputationalTransitionError, match="backend failed"):
        adapter.apply(_affine(1), operation_id="retry-op")
    assert backend.remote_calls == 1
    assert store.load_latest().checkpoint_digest == genesis.checkpoint_digest

    pids = []
    replacement, new_adapter = _adapter(
        _store(tmp_path, backing, reference), reference, _remote("host-b", pids, reference),
    )
    recovery = new_adapter.apply(
        _affine(1), operation_id="retry-op",
        expected_revision=genesis.revision,
        expected_checkpoint_digest=genesis.checkpoint_digest,
    )
    assert recovery.revision == 2
    assert replacement.remote_calls == 1
    assert _result(recovery.state_bytes, "retry-op", 1)["result"]["value"] == vld.affine_navigate(
        5, 1, 3, 10**12 + 13, 257
    )



def _crash_cut_remote(cut, reference, process_ids):
    """Execute real VL-64 then kill its independent interpreter at a known cut."""
    def execute(operation, operation_id, arguments, context):
        """Return published bytes only when the kill cut occurs after publication."""
        request = {
            "schema": "mailcpu.vl64-one-shot-host.v1",
            "host_id": "host-a",
            "context_binding_digest": context.binding_digest,
            "artifact_manifest_digest": reference.manifest.manifest_digest,
            "backend_fingerprint": reference.profile.fingerprint,
            "operation_id": operation_id,
            "session_id": context.session_id,
            "logical_time": context.logical_time,
            "operation": operation,
            "arguments": arguments,
        }
        payload = json.dumps(request, sort_keys=True, separators=(",", ":")).encode("utf-8")
        repo_root = Path(__file__).resolve().parents[1]
        process = subprocess.Popen(
            [sys.executable, "-m", "mailcpu.vl64_worker", "--crash-cut", cut],
            cwd=repo_root,
            env=_worker_env(repo_root),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        process_ids.append(process.pid)
        try:
            if cut == "before_publish":
                output, error = process.communicate(payload, timeout=30)
                assert process.returncode != 0
                assert not output
                raise ConnectionError("worker killed after computation before publication")
            assert process.stdin is not None and process.stdout is not None
            process.stdin.write(payload)
            process.stdin.close()
            line = process.stdout.readline()
            assert line, "worker never published VL-64 result before hard kill"
            assert process.poll() is None, "worker completed before deliberate hard kill"
            process.kill()
            process.wait(timeout=20)
            assert process.returncode != 0
            return json.loads(line)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=20)
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None:
                    stream.close()
    return execute


def test_real_vl64_worker_killed_before_publication_recovers_same_m3_lineage(tmp_path: Path) -> None:
    """No committed VL-64 work is invented when its host dies with private output."""
    reference = _reference()
    backing = PageBacking()
    store = _store(tmp_path, backing, reference)
    initial = store.create_session(_initial_os())
    process_ids = []
    interrupted, interrupted_adapter = _adapter(
        store, reference, _crash_cut_remote("before_publish", reference, process_ids),
    )
    with pytest.raises(ComputationalTransitionError, match="backend failed"):
        interrupted_adapter.apply(_affine(1), operation_id="hard-kill-before")
    assert interrupted.remote_calls == 1
    assert store.load_latest().checkpoint_digest == initial.checkpoint_digest
    accepted_backend, accepted_adapter = _adapter(
        _store(tmp_path, backing, reference), reference,
        _remote("host-b", process_ids, reference),
    )
    accepted = accepted_adapter.apply(
        _affine(1), operation_id="hard-kill-before",
        expected_revision=initial.revision,
        expected_checkpoint_digest=initial.checkpoint_digest,
    )
    assert accepted.revision == 2
    assert accepted_backend.remote_calls == 1
    assert len(process_ids) == len(set(process_ids)) == 2
    assert _result(accepted.state_bytes, "hard-kill-before", 1)["result"]["value"] == (
        vld.affine_navigate(5, 1, 3, 10**12 + 13, 257)
    )


def test_real_vl64_worker_killed_after_result_publish_commits_then_replays(tmp_path: Path) -> None:
    """OS state is quorum-committed once even though worker died before its final ACK."""
    reference = _reference()
    backing = PageBacking()
    store = _store(tmp_path, backing, reference)
    initial = store.create_session(_initial_os())
    processes = []
    backend, adapter = _adapter(
        store, reference, _crash_cut_remote("after_publish", reference, processes),
    )
    accepted = adapter.apply(
        _affine(1), operation_id="hard-kill-after",
        expected_revision=initial.revision,
        expected_checkpoint_digest=initial.checkpoint_digest,
    )
    assert accepted.revision == 2
    assert backend.remote_calls == 1
    assert len(processes) == 1
    assert _result(accepted.state_bytes, "hard-kill-after", 1)["result"]["value"] == (
        vld.affine_navigate(5, 1, 3, 10**12 + 13, 257)
    )
    replay, replay_adapter = _adapter(
        _store(tmp_path, backing, reference), reference,
        lambda *_args: (_ for _ in ()).throw(AssertionError("worker was relaunched")),
    )
    duplicate = replay_adapter.apply(_affine(1), operation_id="hard-kill-after")
    assert duplicate.replayed
    assert duplicate.checkpoint_digest == accepted.checkpoint_digest
    assert replay.remote_calls == 0



def test_mutable_vl64_pagespace_survives_three_rehosted_session_revisions(tmp_path: Path) -> None:
    """Actual vld.PageSpace state is reconstructed and advanced, not reset with host PID."""
    reference = _reference()
    backing = PageBacking()
    genesis_store = _store(tmp_path, backing, reference)
    current = genesis_store.create_session(_initial_os())
    process_ids: list[int] = []

    writes = (
        (0, b"vl64", "host-a"),
        (4, b"-m3-", "host-b"),
        (8, b"state", "host-a"),
    )
    expected = bytearray(256)
    results = []
    for step_index, (offset, data, worker) in enumerate(writes, start=1):
        current_store = _store(tmp_path, backing, reference)
        backend, adapter = _adapter(
            current_store, reference, _remote(worker, process_ids, reference),
        )
        operation = encode_vl64_session_operation(
            "page.session", {"offset": offset, "write_hex": data.hex()},
        )
        successor = adapter.apply(
            operation,
            operation_id=f"page-write-{step_index}",
            expected_revision=current.revision,
            expected_checkpoint_digest=current.checkpoint_digest,
        )
        assert successor.revision == current.revision + 1
        expected[offset:offset + len(data)] = data
        machine = restore_headless_state(successor.state_bytes)
        saved = json.loads(machine.environment.kernel.fs.read_file("/vl64/session/page-state.json"))
        assert bytes.fromhex(saved["state_hex"]) == bytes(expected)
        assert saved["logical_time"] == step_index
        assert saved["state_digest"] == hashlib.sha256(
            bytes(expected) + bytes(4096 - 256)
        ).hexdigest()
        output = _result(successor.state_bytes, f"page-write-{step_index}", step_index)
        assert output["result"]["state_hex"] == bytes(expected).hex()
        assert output["result"]["page_bytes"] == 4096
        assert machine.environment.kernel.journal.verify()
        assert backend.remote_calls == 1
        results.append(successor)
        current = successor

    assert len(process_ids) == len(set(process_ids)) == 3
    final_store = _store(tmp_path, backing, reference)
    latest = final_store.load_latest()
    assert latest.revision == 4
    assert latest.checkpoint_digest == results[-1].checkpoint_digest
    assert latest.state_bytes == results[-1].state_bytes
    assert _result(latest.state_bytes, "page-write-1", 1)["result"]["state_hex"].startswith(b"vl64".hex())
    assert _result(latest.state_bytes, "page-write-2", 2)["result"]["state_hex"].startswith(b"vl64-m3-".hex())
    assert _result(latest.state_bytes, "page-write-3", 3)["result"]["state_hex"].startswith(b"vl64-m3-state".hex())

    def no_repeat(*_args):
        """A committed persistent page write cannot be executed twice."""
        raise AssertionError("duplicate page write entered worker")
    replay_backend, replay_adapter = _adapter(final_store, reference, no_repeat)
    duplicate = replay_adapter.apply(
        encode_vl64_session_operation("page.session", {
            "offset": 8, "write_hex": b"state".hex(),
        }),
        operation_id="page-write-3",
    )
    assert duplicate.replayed and duplicate.revision == latest.revision
    assert replay_backend.remote_calls == 0


def test_mutable_vl64_pagespace_rejects_corrupt_prior_os_state_before_remote(tmp_path: Path) -> None:
    """Never use a forged app checkpoint as a source for the next pure computation."""
    reference = _reference()
    machine = restore_headless_state(_initial_os())
    machine.install_source("/vl64/session/page-state.json", json.dumps({
        "schema": "mailcpu.vl64-persistent-page.v1",
        "state_hex": "00" * 256,
        "state_digest": "f" * 64,
        "logical_time": 0,
    }))
    backing = PageBacking()
    store = _store(tmp_path, backing, reference)
    initial = store.create_session(serialize_headless_state(machine))
    backend, adapter = _adapter(
        store, reference, lambda *_args: (_ for _ in ()).throw(
            AssertionError("corrupt app state reached worker")
        ),
    )
    operation = encode_vl64_session_operation(
        "page.session", {"offset": 0, "write_hex": "ff"},
    )
    with pytest.raises(ComputationalTransitionError, match="integrity"):
        adapter.apply(operation, operation_id="reject-corrupt-app")
    assert backend.remote_calls == 0
    assert store.load_latest().checkpoint_digest == initial.checkpoint_digest
