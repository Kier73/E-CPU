"""Tests for E-CPU's Byzantine-Resilient Distributed Addressable Compute Fabric."""
from __future__ import annotations

import copy
import hashlib
import json
import sys
from fractions import Fraction
from pathlib import Path

import pytest

from mailcpu.byzantine_dag_fabric import (
    BELNAP_CONFLICT,
    BELNAP_FALSE,
    BELNAP_NEITHER,
    BELNAP_TRUE,
    BelnapValue,
    ByzantineDAGCoordinator,
    ByzantineFabricError,
    ByzantineWorkerFleet,
    ByzantineWorkerServer,
    Kleene3,
    QuorumUnavailableError,
    WorkerFaultProfile,
    WorkerEndpoint,
    analyze_peer_sheaf_quorum,
    build_sliced_filevisor_dag,
    compute_exact_slice_observables,
    ensure_filevisor_importable,
    execute_byzantine_dag_capability,
    execute_sheaf_belnap_verifier_capability,
    run_live_byzantine_dag_scenario,
    verify_byzantine_dag_audit_receipt,
    verify_capability_execution_receipt,
    verify_fredholm_witness,
)
from mailcpu.headless import HeadlessOS


def test_rpc_timeout_contract_uses_exact_integer_milliseconds() -> None:
    peers = (
        WorkerEndpoint("peer-a", "worker", "http://127.0.0.1:19001"),
        WorkerEndpoint("peer-b", "worker", "http://127.0.0.1:19002"),
    )
    coordinator = ByzantineDAGCoordinator(
        bus_url="http://127.0.0.1:19000",
        resource_id="timeout-contract-test",
        pinned_etag='"test-etag"',
        pinned_revision="revision-1",
        total_bytes=1,
        peers=peers,
        rpc_timeout_milliseconds=250,
    )
    assert coordinator.rpc_timeout_seconds == pytest.approx(0.25)

    with pytest.raises(ByzantineFabricError, match="integer from 50 through 10000"):
        ByzantineDAGCoordinator(
            bus_url="http://127.0.0.1:19000",
            resource_id="timeout-contract-test",
            pinned_etag='"test-etag"',
            pinned_revision="revision-1",
            total_bytes=1,
            peers=peers,
            rpc_timeout_milliseconds=250.0,
        )

def _deterministic_bytes(size: int, tag: bytes = b"ecpu-byz-test-v1") -> bytes:
    seed = hashlib.sha256(tag).digest()
    chunks = [hashlib.sha256(seed + i.to_bytes(4, "little")).digest() for i in range((size + 31) // 32)]
    return b"".join(chunks)[:size]


def test_belnap_dunn_lossless_separation_and_conflict_preserving_guards() -> None:
    """Lossless Belnap-Dunn projection never conflates NEITHER (silent) with CONFLICT (lying)."""
    assert BELNAP_NEITHER.to_kleene3_with_conflict() == (Kleene3.UNKNOWN, False)
    assert BELNAP_CONFLICT.to_kleene3_with_conflict() == (Kleene3.UNKNOWN, True)
    assert BELNAP_NEITHER.to_kleene3_with_conflict() != BELNAP_CONFLICT.to_kleene3_with_conflict()

    for val in (BELNAP_NEITHER, BELNAP_TRUE, BELNAP_FALSE, BELNAP_CONFLICT):
        k3, conflict = val.to_kleene3_with_conflict()
        assert BelnapValue.from_kleene3_with_conflict(k3, conflict) == val
        assert BelnapValue.from_dict(val.to_dict()) == val

    # Information-order join merges affirmative claim with refutation into CONFLICT.
    assert BELNAP_TRUE.oplus(BELNAP_FALSE) == BELNAP_CONFLICT

    # Conflict-preserving guards never collapse CONFLICT paired with NEITHER.
    assert BELNAP_NEITHER.guard_and(BELNAP_CONFLICT) == BELNAP_CONFLICT
    assert BELNAP_NEITHER.guard_or(BELNAP_CONFLICT) == BELNAP_CONFLICT

    with pytest.raises(ByzantineFabricError):
        BelnapValue.from_kleene3_with_conflict(Kleene3.TRUE, True)


def test_exact_q_sheaf_h1_obstruction_isolates_subtle_byzantine_peer() -> None:
    """Exact Q augmented RREF isolates a single subtly corrupted peer via verified Fredholm 1-cocycle."""
    # Subtle 1-unit corruption among 3 responding peers + 1 silent peer.
    diag = analyze_peer_sheaf_quorum(
        {
            "p1": [1000, 50000, 42, 2048, 99991],
            "p2": [1000, 50000, 42, 2048, 99991],
            "p3-liar": [1001, 50001, 42, 2048, 99991],
        },
        silent_peers=("p4-silent",),
        quorum_size=2,
    )
    assert not diag.consistent_all_respondents
    assert diag.quorum_reached
    assert diag.honest_quorum_peers == ("p1", "p2")
    assert diag.byzantine_peers == ("p3-liar",)
    assert diag.silent_neither_peers == ("p4-silent",)
    assert diag.peer_belnap["p3-liar"] == BELNAP_CONFLICT
    assert diag.peer_belnap["p4-silent"] == BELNAP_NEITHER
    assert diag.peer_belnap["p1"] == BELNAP_TRUE

    wit = diag.per_byzantine_witnesses["p3-liar"]["obstruction"]
    assert wit["consistent"] is False
    assert wit["fredholm_verified"] is True
    assert verify_fredholm_witness(
        wit["n0_dim"],
        wit["n1_dim"],
        wit["delta0_sparse"],
        wit["cochain_c"],
        wit["obstruction_witness_y"],
    )

    # 1-vs-1 tie with 1 silent peer MUST preserve CONFLICT without guessing or falsely quarantining!
    tie = analyze_peer_sheaf_quorum(
        {"p1": [100, 200], "p2": [101, 200]},
        silent_peers=("p3-silent",),
        quorum_size=2,
    )
    assert not tie.quorum_reached
    assert tie.byzantine_peers == ()
    assert set(tie.ambiguous_conflict_peers) == {"p1", "p2"}
    assert tie.peer_belnap["p3-silent"] == BELNAP_NEITHER
    assert tie.peer_belnap["p1"] == BELNAP_CONFLICT
    assert tie.peer_belnap["p2"] == BELNAP_CONFLICT

    # Exact rational conservation anchor catches a lying majority on reduce stages!
    anchored = analyze_peer_sheaf_quorum(
        {
            "r1-liar": [Fraction(101, 1), Fraction(200, 1)],
            "r2-liar": [Fraction(101, 1), Fraction(200, 1)],
            "r3-honest": [Fraction(100, 1), Fraction(200, 1)],
            "r4-honest": [Fraction(100, 1), Fraction(200, 1)],
        },
        quorum_size=2,
        expected_anchor_vector=[Fraction(100, 1), Fraction(200, 1)],
    )
    assert anchored.quorum_reached
    assert anchored.honest_quorum_peers == ("r3-honest", "r4-honest")
    assert anchored.byzantine_peers == ("r1-liar", "r2-liar")


def test_live_byzantine_dag_isolates_all_attacks_reroutes_honestly_and_verifies_receipts() -> None:
    """End-to-end live loopback FileVisor HTTP-206 + 7-worker Byzantine DAG with all 3 attack classes."""
    result = run_live_byzantine_dag_scenario(
        resource_size_bytes=1_048_576,  # 1 MiB external resource
        slice_bytes=2048,
        quorum_size=2,
        rpc_timeout_seconds=0.25,
        attach_headless_os=True,
    )

    # 1. DAG completed completely with sub-linear partial byte observation << total_bytes.
    assert result.dag.is_complete
    assert result.total_resource_bytes == 1_048_576
    assert result.total_bytes_observed < 16_384  # ~8 KiB across all 5 DAG nodes << 1 MiB!
    assert result.observation_ratio < 0.02

    # 2. ONLY the 3 Byzantine peers were quarantined; silent peer remained strictly NEITHER!
    assert result.quarantined_peers == ("peer-byz-corrupt", "peer-byz-etag", "peer-byz-forged")
    assert result.stalled_neither_peers == ("peer-silent",)
    assert result.honest_peers == ("peer-honest-1", "peer-honest-2", "peer-honest-3")

    # 3. Rerouting automatically healed all faulted stages!
    assert len(result.reroute_events) >= 3
    rerouted_nodes = {ev["node_id"] for ev in result.reroute_events}
    assert {"stage0-map-head", "stage0-map-mid", "stage0-map-upper"}.issubset(rerouted_nodes)

    # 4. Audit receipt passes full independent cryptographic + sheaf Fredholm + Belnap verification.
    assert verify_byzantine_dag_audit_receipt(result.audit_receipt) is True

    # 5. Cross-check every DAG node's capability receipt against The Virtual Layer's verifier!
    vl_python = Path(__file__).resolve().parents[2] / "The Virtual Layer" / "python"
    if vl_python.is_dir():
        if str(vl_python) not in sys.path:
            sys.path.insert(0, str(vl_python))
        from vl.capability_protocol import verify_execution_receipt as vl_verify_receipt

        for node in result.dag.nodes:
            cap_rec = result.dag.result(node.node_id)["capability_receipt"]
            assert verify_capability_execution_receipt(cap_rec) is True
            assert vl_verify_receipt(cap_rec) is True

    # 6. Verify exact ground-truth numerical computation matches direct slice reduction bit-for-bit!
    raw = _deterministic_bytes(1_048_576, tag=b"ecpu-byzantine-dag-resource-v1")
    s1 = 1_048_576 // 3
    s2 = (2 * 1_048_576) // 3
    s_tail = 1_048_576 - 2048
    obs_head = compute_exact_slice_observables(
        [(0, 1023, raw[0:1024]), (1032, 2055, raw[1032:2056])]
    )
    obs_mid = compute_exact_slice_observables([(s1, s1 + 2047, raw[s1 : s1 + 2048])])
    obs_upper = compute_exact_slice_observables([(s2, s2 + 2047, raw[s2 : s2 + 2048])])
    obs_tail = compute_exact_slice_observables(
        [(s_tail, s_tail + 2047, raw[s_tail : s_tail + 2048])],
        upstream_observables={"stage0-map-head": obs_head, "stage0-map-mid": obs_mid},
    )
    obs_final = compute_exact_slice_observables(
        (),
        upstream_observables={"stage0-map-upper": obs_upper, "stage1-verify-tail": obs_tail},
    )
    assert result.dag.result("stage2-reduce-global")["observables"] == obs_final


def test_quarantined_peers_never_receive_subsequent_stages_and_headless_os_persists_audit() -> None:
    """Once quarantined in stage 0, a Byzantine peer is never dispatched again; HeadlessOS logs every event."""
    ensure_filevisor_importable()
    from filevisor.range_bus import LoopbackRangeBusServer

    raw = _deterministic_bytes(262_144)
    os_env = HeadlessOS()
    workers = [
        ByzantineWorkerServer("honest-a", role="reducer"),
        ByzantineWorkerServer("honest-b", role="auditor"),
        ByzantineWorkerServer("honest-c", role="backup"),
        ByzantineWorkerServer(
            "liar-1",
            role="corrupted-node",
            fault_profile=WorkerFaultProfile(mode="corrupt_numeric", numeric_delta=7),
        ),
        ByzantineWorkerServer(
            "silent-1",
            role="slow-edge",
            fault_profile=WorkerFaultProfile(mode="silent_stalled", stall_seconds=1.0),
        ),
    ]

    with LoopbackRangeBusServer() as bus, ByzantineWorkerFleet(workers) as fleet:
        meta = bus.register_resource("audit.bin", raw)
        dag = build_sliced_filevisor_dag(
            resource_id="audit.bin",
            total_bytes=meta.size,
            pinned_revision=meta.revision_id,
            slice_bytes=1024,
        )
        coord = ByzantineDAGCoordinator(
            bus_url=bus.base_url,
            resource_id="audit.bin",
            pinned_etag=meta.etag,
            pinned_revision=meta.revision_id,
            total_bytes=meta.size,
            peers=fleet.endpoints,
            quorum_size=2,
            rpc_timeout_seconds=0.2,
            headless_os=os_env,
        )
        res = coord.execute_dag(
            dag,
            stage_peer_assignments={
                "stage0-map-head": ("honest-a", "liar-1", "silent-1"),
                # Intentionally list liar-1 again on later stages — coordinator MUST filter it out!
                "stage1-verify-tail": ("liar-1", "honest-a", "honest-b"),
                "stage2-reduce-global": ("liar-1", "honest-b", "honest-c"),
            },
        )
        liar_calls = fleet.by_id("liar-1").invocations
        assert len(liar_calls) == 1
        assert liar_calls[0]["node_id"] == "stage0-map-head"

    assert res.quarantined_peers == ("liar-1",)
    assert res.stalled_neither_peers == ("silent-1",)
    assert verify_byzantine_dag_audit_receipt(res.audit_receipt) is True

    # Verify HeadlessOS VFS & kernel journal recorded the verified Byzantine audit!
    vfs_bytes = os_env.environment.kernel.fs.read_file("/var/byzantine_dag/audit_receipt.json")
    persisted = json.loads(vfs_bytes.decode("utf-8"))
    assert persisted["audit_receipt_sha256"] == res.audit_receipt["audit_receipt_sha256"]
    assert verify_byzantine_dag_audit_receipt(persisted) is True


def test_audit_receipt_tampering_and_belnap_conflation_are_rejected_fail_closed() -> None:
    """Tampering with digest, Fredholm witness, or conflating NEITHER into quarantine fails verification."""
    res = run_live_byzantine_dag_scenario(
        resource_size_bytes=131_072,
        slice_bytes=1024,
        quorum_size=2,
        rpc_timeout_seconds=0.2,
        attach_headless_os=False,
    )
    assert verify_byzantine_dag_audit_receipt(res.audit_receipt) is True

    # 1. Tamper audit digest
    bad_digest = copy.deepcopy(res.audit_receipt)
    bad_digest["audit_receipt_sha256"] = "0" * 64
    assert verify_byzantine_dag_audit_receipt(bad_digest) is False

    # 2. Tamper Fredholm witness (making y = [0, 0, ...]) and re-sign outer digest -> still MUST fail!
    from mailcpu.byzantine_dag_fabric import (
        BYZANTINE_AUDIT_RECEIPT_SCHEMA,
        domain_digest,
    )

    bad_wit = copy.deepcopy(res.audit_receipt)
    for qrec in bad_wit["quarantine_records"]:
        if qrec["fredholm_witness"] is not None:
            qrec["fredholm_witness"]["obstruction"]["obstruction_witness_y"] = ["0"] * qrec[
                "fredholm_witness"
            ]["obstruction"]["n1_dim"]
    body = {k: v for k, v in bad_wit.items() if k != "audit_receipt_sha256"}
    bad_wit["audit_receipt_sha256"] = domain_digest(BYZANTINE_AUDIT_RECEIPT_SCHEMA, body)
    assert verify_byzantine_dag_audit_receipt(bad_wit) is False

    # 3. Falsely conflate silent NEITHER peer into quarantined_peers -> MUST fail!
    conflated = copy.deepcopy(res.audit_receipt)
    conflated["quarantined_peers"].append("peer-silent")
    body2 = {k: v for k, v in conflated.items() if k != "audit_receipt_sha256"}
    conflated["audit_receipt_sha256"] = domain_digest(BYZANTINE_AUDIT_RECEIPT_SCHEMA, body2)
    assert verify_byzantine_dag_audit_receipt(conflated) is False


def test_mid_dag_filevisor_mutation_triggers_412_and_refuses_mixed_revision_commit() -> None:
    """If the FileVisor resource mutates mid-DAG, pinned HTTP 412 prevents mixed-revision DAG commits."""
    ensure_filevisor_importable()
    from filevisor.range_bus import LoopbackRangeBusServer

    raw_v1 = _deterministic_bytes(131_072, tag=b"v1")
    raw_v2 = _deterministic_bytes(131_072, tag=b"v2")

    workers = [
        ByzantineWorkerServer("h1"),
        ByzantineWorkerServer("h2"),
    ]
    with LoopbackRangeBusServer() as bus, ByzantineWorkerFleet(workers) as fleet:
        meta = bus.register_resource("drift.bin", raw_v1)
        dag = build_sliced_filevisor_dag(
            resource_id="drift.bin",
            total_bytes=meta.size,
            pinned_revision=meta.revision_id,
            slice_bytes=1024,
        )
        # Mutate BEFORE execution while coordinator still holds v1 strong ETag pin -> workers hit HTTP 412!
        bus.mutate_resource("drift.bin", raw_v2, writer_id="external-writer")

        coord = ByzantineDAGCoordinator(
            bus_url=bus.base_url,
            resource_id="drift.bin",
            pinned_etag=meta.etag,
            pinned_revision=meta.revision_id,
            total_bytes=meta.size,
            peers=fleet.endpoints,
            quorum_size=2,
            rpc_timeout_seconds=0.3,
        )
        with pytest.raises(QuorumUnavailableError):
            coord.execute_dag(dag)
        assert not dag.is_complete


def test_capability_entrypoints_execute_and_verify() -> None:
    """Both E-CPU Byzantine DAG capability entrypoints return verified contract-compliant payloads."""
    dag_out = execute_byzantine_dag_capability(
        {
            "resource_size_bytes": 262_144,
            "slice_bytes": 1024,
            "quorum_size": 2,
            "rpc_timeout_milliseconds": 200,
        }
    )
    assert dag_out["status"] == "verified"
    assert dag_out["audit_verified"] is True
    assert dag_out["dag_complete"] is True
    assert dag_out["total_bytes_observed"] < dag_out["total_resource_bytes"]
    assert type(dag_out["observation_ratio_ppm"]) is int
    assert 0 <= dag_out["observation_ratio_ppm"] <= 1_000_000
    assert type(dag_out["total_elapsed_ms"]) is int
    assert all(type(value) is int for value in dag_out["byzantine_detection_latencies_ms"].values())
    assert "observation_ratio" not in dag_out
    assert dag_out["quarantined_peers"] == ["peer-byz-corrupt", "peer-byz-etag", "peer-byz-forged"]
    assert dag_out["stalled_neither_peers"] == ["peer-silent"]

    ver_out = execute_sheaf_belnap_verifier_capability(
        {
            "peer_vectors": {
                "a": [10, 20, 30],
                "b": [10, 20, 30],
                "c-byz": [11, 20, 30],
            },
            "silent_peers": ["d-silent"],
            "quorum_size": 2,
        }
    )
    assert ver_out["status"] == "verified"
    assert ver_out["quorum_reached"] is True
    assert ver_out["byzantine_peers"] == ["c-byz"]
    assert ver_out["silent_neither_peers"] == ["d-silent"]


def test_cascading_multi_round_reroute_and_filevisor_cas_writeback_closure() -> None:
    """Rerouting cascades cleanly through forged/etag peers to honest peers, then CAS-writes result back to FileVisor."""
    ensure_filevisor_importable()
    from filevisor.range_bus import LoopbackRangeBusClient, LoopbackRangeBusServer

    raw = _deterministic_bytes(524_288, tag=b"cascade-cas-closure")
    # Put faulty peers ahead of honest-2 so round-2 reroute encounters forged/etag faults before round-3 heals!
    workers = [
        ByzantineWorkerServer("honest-1", role="reducer"),
        ByzantineWorkerServer(
            "corrupt-1",
            role="corrupt-node",
            fault_profile=WorkerFaultProfile(mode="corrupt_numeric", numeric_delta=3),
        ),
        ByzantineWorkerServer(
            "silent-1",
            role="stalled-node",
            fault_profile=WorkerFaultProfile(mode="silent_stalled", stall_seconds=1.0),
        ),
        ByzantineWorkerServer(
            "forged-1",
            role="forged-node",
            fault_profile=WorkerFaultProfile(mode="forged_receipt"),
        ),
        ByzantineWorkerServer(
            "etag-1",
            role="etag-spoofer",
            fault_profile=WorkerFaultProfile(mode="wrong_etag"),
        ),
        ByzantineWorkerServer("honest-2", role="honest-auditor"),
        ByzantineWorkerServer("honest-3", role="honest-backup"),
    ]

    with LoopbackRangeBusServer() as bus, ByzantineWorkerFleet(workers) as fleet:
        meta = bus.register_resource("input-tensor.bin", raw)
        out_meta = bus.register_resource("dag-result.json", b'{"status":"pending"}', writer_id="genesis")
        dag = build_sliced_filevisor_dag(
            resource_id="input-tensor.bin",
            total_bytes=meta.size,
            pinned_revision=meta.revision_id,
            slice_bytes=1024,
        )
        coord = ByzantineDAGCoordinator(
            bus_url=bus.base_url,
            resource_id="input-tensor.bin",
            pinned_etag=meta.etag,
            pinned_revision=meta.revision_id,
            total_bytes=meta.size,
            peers=fleet.endpoints,
            quorum_size=2,
            rpc_timeout_seconds=0.2,
        )
        res = coord.execute_dag(
            dag,
            stage_peer_assignments={
                "stage0-map-head": ("honest-1", "corrupt-1", "silent-1"),
            },
        )
        assert res.dag.is_complete
        assert res.quarantined_peers == ("corrupt-1", "etag-1", "forged-1")
        assert res.stalled_neither_peers == ("silent-1",)
        assert len(res.reroute_events) >= 2
        assert verify_byzantine_dag_audit_receipt(res.audit_receipt) is True

        # Close the full read -> Byzantine DAG compute -> CAS writeback loop on FileVisor!
        summary_bytes = json.dumps(
            {
                "status": "verified",
                "audit_receipt_sha256": res.audit_receipt["audit_receipt_sha256"],
                "dag_digest": res.dag.digest,
                "quarantined_peers": list(res.quarantined_peers),
                "observation_ratio": res.observation_ratio,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        client = LoopbackRangeBusClient(bus.base_url)
        cas_receipt = client.cas_write(
            "dag-result.json",
            summary_bytes,
            expected_revision=out_meta.revision_id,
            expected_etag=out_meta.etag,
            writer_id="ecpu-byzantine-coordinator",
        )
        assert cas_receipt.verify() is True
        assert cas_receipt.version == 2

