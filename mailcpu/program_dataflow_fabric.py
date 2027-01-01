"""Operation-native execution of compiled MailCPU dataflow frontiers over the E-CPU fabric.

The compiler's dependency DAG remains independent of the communication topology.
This module binds one ready binary frontier to one semantic vector-add request,
dispatches that request through the existing Computational Fabric, and maps
its typed result lanes back to the original DAG node identities.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from .computation_dag import ComputationDAGError, NavigableComputationDAG
from .computational_fabric import (
    ComputationalFabricResolver,
)
from .computational_fabric_forwarding import (
    ComputationalFabricForwardingClient,
    ComputationalFabricForwardingEnvelope,
    ComputationalFabricHopReceipt,
)
from .computational_resolver import ComputationalAddress
from .evidence_path_resolver import RouteMetricKey
from .interpreter import compare_values
from .model import Op, RunStatus
from .program_dataflow import (
    CompiledMailCPUDataflow,
    DataflowExecutionReport,
)
from .orbit_fabric import ContextualOrbitDataflowInput
from .seed import SystemIdentity
from .structural_memory import StructuralMemoryReadReceipt
from .semantic_translation import canonical_value_digest
from .transferable_execution_claim import (
    PortableExecutionClaimBundle,
    TransferableExecutionClaimStore,
    TransferableExecutionClaimError,
)
from .virtual_layer import (
    OperatorSpec,
    VirtualBudget,
    VirtualGroundRef,
    VirtualLayerWorkload,
    VirtualOperatorRef,
    VirtualStructuralMemoryRef,
)


class OperationNativeDataflowError(ValueError):
    """A dataflow operation could not be safely dispatched, verified, or committed."""


_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_NODE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
_HOST_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
_PEER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
_REGISTER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z")
_LANE_MEMORY_BINDING = re.compile(r"pc-[0-9]{6}\.(?:left|right)\Z")
_MAX_BINARY_LANES = 64
_MAX_CONTEXTUAL_ORBIT_INPUTS = 64
_MAX_BINARY_INTEGER_BITS = 4096


def _bounded_binary_integer(value: Any, label: str) -> int:
    """Mathematics: enforce the shared CPU/E-GPU binary integer domain of strict integers with at most 4096 bits."""
    result = _strict_integer(value, label)
    if result.bit_length() > _MAX_BINARY_INTEGER_BITS:
        raise OperationNativeDataflowError(f"{label} exceeds the common {_MAX_BINARY_INTEGER_BITS}-bit binary integer domain")
    return result


def _memory_reference_with_binding(
    reference: VirtualStructuralMemoryRef,
    binding: str,
) -> VirtualStructuralMemoryRef:
    """Mathematics: rebind one immutable revision-pinned memory address to a unique lane-side name."""
    return VirtualStructuralMemoryRef(
        binding=binding,
        memory_id=reference.memory_id,
        revision=reference.revision,
        context=reference.context,
        coordinate=reference.coordinate,
        spec_digest=reference.spec_digest,
        certificate_digest=reference.certificate_digest,
    )




def _digest(value: Any, label: str) -> str:
    """Mathematics: admit only a lowercase 256-bit content identity."""
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise OperationNativeDataflowError(f"{label} must be a lowercase SHA-256 digest")
    return value


def _strict_integer(value: Any, label: str) -> int:
    """Mathematics: distinguish ℤ from booleans and machine-specific coercions."""
    if type(value) is not int:
        raise OperationNativeDataflowError(f"{label} must be a strict integer")
    return value


@dataclass(frozen=True)
class DataflowBinaryLane:
    """One stable binary DAG node with two scalar operands and optional typed orbit provenance."""

    node_id: str
    node_digest: str
    destination: str
    left: int | None
    right: int | None
    left_register: str | None = None
    right_register: str | None = None
    left_reference: VirtualStructuralMemoryRef | None = None
    right_reference: VirtualStructuralMemoryRef | None = None
    left_orbit_inputs: tuple[ContextualOrbitDataflowInput, ...] = ()
    right_orbit_inputs: tuple[ContextualOrbitDataflowInput, ...] = ()

    def __post_init__(self) -> None:
        """Mathematics: validate each scalar operand, optional pinned memory address, and typed orbit provenance."""
        if not isinstance(self.node_id, str) or _NODE_ID.fullmatch(self.node_id) is None:
            raise OperationNativeDataflowError("lane node_id is invalid")
        _digest(self.node_digest, "lane node_digest")
        if not isinstance(self.destination, str) or _REGISTER.fullmatch(self.destination) is None:
            raise OperationNativeDataflowError("lane destination register is invalid")
        for side in ("left", "right"):
            value = getattr(self, side)
            register = getattr(self, f"{side}_register")
            reference = getattr(self, f"{side}_reference")
            orbit_inputs = tuple(getattr(self, f"{side}_orbit_inputs"))
            if value is not None:
                _bounded_binary_integer(value, f"lane {side} operand")
                if reference is not None:
                    raise OperationNativeDataflowError(f"lane {side} cannot contain both a value and memory reference")
            elif not isinstance(reference, VirtualStructuralMemoryRef):
                raise OperationNativeDataflowError(f"lane {side} requires a value or VirtualStructuralMemoryRef")
            if orbit_inputs:
                if reference is not None or value is None:
                    raise OperationNativeDataflowError(f"lane {side} cannot combine contextual-orbit provenance with unresolved Structural Memory")
                if len(orbit_inputs) > _MAX_CONTEXTUAL_ORBIT_INPUTS:
                    raise OperationNativeDataflowError(f"lane {side} contextual-orbit provenance exceeds {_MAX_CONTEXTUAL_ORBIT_INPUTS} inputs")
                if any(not isinstance(item, ContextualOrbitDataflowInput) for item in orbit_inputs):
                    raise OperationNativeDataflowError(f"lane {side} contextual-orbit provenance must contain typed inputs")
                if orbit_inputs != tuple(sorted(orbit_inputs, key=lambda item: item.digest)):
                    raise OperationNativeDataflowError(f"lane {side} contextual-orbit provenance must be sorted by digest")
                if len({item.digest for item in orbit_inputs}) != len(orbit_inputs):
                    raise OperationNativeDataflowError(f"lane {side} contextual-orbit provenance must be unique")
            object.__setattr__(self, f"{side}_orbit_inputs", orbit_inputs)
            if reference is not None:
                if not isinstance(register, str) or _REGISTER.fullmatch(register) is None:
                    raise OperationNativeDataflowError(f"lane {side} memory operand requires its source register")
                if reference.binding != f"{self.node_id}.{side}":
                    raise OperationNativeDataflowError(f"lane {side} memory binding must be unique to its DAG node side")
            elif register is not None and (not isinstance(register, str) or _REGISTER.fullmatch(register) is None):
                raise OperationNativeDataflowError(f"lane {side} source register is invalid")

    def to_dict(self) -> dict[str, Any]:
        """Mathematics: serialize the exact typed operation identity and its inline or symbolic operand sides."""
        return {
            "node_id": self.node_id,
            "node_digest": self.node_digest,
            "destination": self.destination,
            "left": self.left,
            "right": self.right,
            "left_register": self.left_register,
            "right_register": self.right_register,
            "left_reference": None if self.left_reference is None else self.left_reference.to_dict(),
            "right_reference": None if self.right_reference is None else self.right_reference.to_dict(),
            "left_orbit_inputs": [item.to_dict() for item in self.left_orbit_inputs],
            "right_orbit_inputs": [item.to_dict() for item in self.right_orbit_inputs],
        }


DataflowAddLane = DataflowBinaryLane


@dataclass(frozen=True)
class DataflowAddFrontierRequest:
    """A content-bound batch of independent ADD nodes from one exact DAG frontier."""

    plan_digest: str
    context_digest: str
    frontier_index: int
    lanes: tuple[DataflowAddLane, ...]

    def __post_init__(self) -> None:
        _digest(self.plan_digest, "plan_digest")
        _digest(self.context_digest, "context_digest")
        if type(self.frontier_index) is not int or self.frontier_index < 0:
            raise OperationNativeDataflowError("frontier_index must be a non-negative strict integer")
        lanes = tuple(self.lanes)
        if not lanes or len(lanes) > _MAX_BINARY_LANES or any(not isinstance(item, DataflowAddLane) for item in lanes):
            raise OperationNativeDataflowError(f"binary frontier request requires 1..{_MAX_BINARY_LANES} typed lanes")
        if lanes != tuple(sorted(lanes, key=lambda item: item.node_id)):
            raise OperationNativeDataflowError("binary frontier lanes must be sorted by stable node identity")
        if len({item.node_id for item in lanes}) != len(lanes):
            raise OperationNativeDataflowError("binary frontier node identities must be unique")
        object.__setattr__(self, "lanes", lanes)

    @property
    def digest(self) -> str:
        """Mathematics: identify the canonical ordered frontier request or remote result."""
        return canonical_value_digest(self.to_dict())

    @property
    def left_values(self) -> tuple[int, ...]:
        """Mathematics: project aligned inline left values; refuse unresolved receiver-side references."""
        if any(item.left is None for item in self.lanes):
            raise OperationNativeDataflowError("left operand vector contains receiver-resolved Structural Memory references")
        return tuple(item.left for item in self.lanes if item.left is not None)

    @property
    def right_values(self) -> tuple[int, ...]:
        """Mathematics: project aligned inline right values; refuse unresolved receiver-side references."""
        if any(item.right is None for item in self.lanes):
            raise OperationNativeDataflowError("right operand vector contains receiver-resolved Structural Memory references")
        return tuple(item.right for item in self.lanes if item.right is not None)

    def to_dict(self) -> dict[str, Any]:
        """Mathematics: serialize the exact typed operation identity and its bound fields."""
        return {
            "schema": "mailcpu.dataflow.add-frontier-request.v3",
            "plan_digest": self.plan_digest,
            "context_digest": self.context_digest,
            "frontier_index": self.frontier_index,
            "lanes": [item.to_dict() for item in self.lanes],
        }


class DataflowCompareFrontierRequest(DataflowAddFrontierRequest):
    """A content-bound batch of independent COMPARE nodes from one exact DAG frontier."""

    def to_dict(self) -> dict[str, Any]:
        """Mathematics: serialize the exact typed comparison frontier and its bound operands."""
        return {
            "schema": "mailcpu.dataflow.compare-frontier-request.v1",
            "plan_digest": self.plan_digest,
            "context_digest": self.context_digest,
            "frontier_index": self.frontier_index,
            "lanes": [item.to_dict() for item in self.lanes],
        }


class DataflowMultiplyFrontierRequest(DataflowAddFrontierRequest):
    """A content-bound batch of independent MUL nodes from one exact DAG frontier."""

    def to_dict(self) -> dict[str, Any]:
        """Mathematics: serialize the exact typed multiplication frontier and its bound operands."""
        return {
            "schema": "mailcpu.dataflow.multiply-frontier-request.v1",
            "plan_digest": self.plan_digest,
            "context_digest": self.context_digest,
            "frontier_index": self.frontier_index,
            "lanes": [item.to_dict() for item in self.lanes],
        }


@dataclass(frozen=True)
class DataflowAddFrontierReceipt:
    """Verified transport result retaining lane-to-node and route identities."""

    request_digest: str
    results: tuple[tuple[str, int], ...]
    host_id: str
    peer_id: str
    peer_path: tuple[str, ...]
    route_witness_digest: str
    forwarding_receipt_digest: str
    operator_effect_digest: str
    implementation_fingerprint: str
    backend_receipt_digest: str
    structural_memory_receipts: tuple[tuple[str, StructuralMemoryReadReceipt], ...] = ()
    execution_claim: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        _digest(self.request_digest, "request_digest")
        results = tuple(self.results)
        if not results:
            raise OperationNativeDataflowError("frontier receipt requires at least one result lane")
        for node_id, value in results:
            if not isinstance(node_id, str) or _NODE_ID.fullmatch(node_id) is None:
                raise OperationNativeDataflowError("frontier result node identity is invalid")
            _bounded_binary_integer(value, "frontier result value")
        if results != tuple(sorted(results, key=lambda item: item[0])):
            raise OperationNativeDataflowError("frontier result lanes must be sorted by node identity")
        if len({item[0] for item in results}) != len(results):
            raise OperationNativeDataflowError("frontier result node identities must be unique")
        object.__setattr__(self, "results", results)
        if not isinstance(self.host_id, str) or _HOST_ID.fullmatch(self.host_id) is None:
            raise OperationNativeDataflowError("target logical host identity is invalid")
        if not isinstance(self.peer_id, str) or _PEER_ID.fullmatch(self.peer_id) is None:
            raise OperationNativeDataflowError("target peer identity is invalid")
        path = tuple(self.peer_path)
        if len(path) < 2 or any(not isinstance(item, str) or _PEER_ID.fullmatch(item) is None for item in path):
            raise OperationNativeDataflowError("operation-native receipt must describe a remote peer path")
        if len(set(path)) != len(path) or path[-1] != self.peer_id:
            raise OperationNativeDataflowError("receipt peer path is cyclic or does not terminate at its target")
        object.__setattr__(self, "peer_path", path)
        for name in (
            "route_witness_digest",
            "forwarding_receipt_digest",
            "operator_effect_digest",
            "implementation_fingerprint",
            "backend_receipt_digest",
        ):
            _digest(getattr(self, name), name)
        memory_receipts = tuple(self.structural_memory_receipts)
        if memory_receipts != tuple(sorted(memory_receipts, key=lambda item: item[0])):
            raise OperationNativeDataflowError("Structural Memory receipts must be sorted by binding")
        if len({binding for binding, _ in memory_receipts}) != len(memory_receipts):
            raise OperationNativeDataflowError("Structural Memory receipt bindings must be unique")
        for binding, receipt in memory_receipts:
            if not isinstance(binding, str) or _LANE_MEMORY_BINDING.fullmatch(binding) is None:
                raise OperationNativeDataflowError("Structural Memory receipt binding is invalid")
            if not isinstance(receipt, StructuralMemoryReadReceipt):
                raise OperationNativeDataflowError("Structural Memory receipt must be a typed read receipt")
            expected_value_digest = canonical_value_digest({"type": "integer", "value": receipt.value})
            if receipt.value_digest != expected_value_digest:
                raise OperationNativeDataflowError("Structural Memory receipt value digest is inconsistent")
        object.__setattr__(self, "structural_memory_receipts", memory_receipts)
        if self.execution_claim is not None:
            claim = dict(self.execution_claim)
            if set(claim) != {
                "schema", "claim_id", "assignment_epoch", "ticket_digest", "state_generation",
                "state_manifest_digest",
            }:
                raise OperationNativeDataflowError("execution claim receipt attestation fields are malformed")
            if claim.get("schema") != "mailcpu.execution-claim-attestation.v1":
                raise OperationNativeDataflowError("execution claim receipt attestation schema is unsupported")
            _digest(claim.get("claim_id"), "execution claim id")
            _digest(claim.get("ticket_digest"), "execution claim ticket digest")
            _digest(claim.get("state_manifest_digest"), "execution claim manifest digest")
            if (
                type(claim.get("assignment_epoch")) is not int
                or claim["assignment_epoch"] < 1
                or type(claim.get("state_generation")) is not int
                or claim["state_generation"] < 1
            ):
                raise OperationNativeDataflowError("execution claim attestation epoch/generation must be positive strict integers")
            object.__setattr__(self, "execution_claim", claim)

    @property
    def digest(self) -> str:
        """Mathematics: identify the canonical ordered frontier request or remote result."""
        return canonical_value_digest(self.to_dict())

    def to_dict(self) -> dict[str, Any]:
        """Mathematics: serialize the exact typed operation identity and its bound fields."""
        return {
            "schema": "mailcpu.dataflow.add-frontier-receipt.v3",
            "request_digest": self.request_digest,
            "results": [[node_id, value] for node_id, value in self.results],
            "host_id": self.host_id,
            "peer_id": self.peer_id,
            "peer_path": list(self.peer_path),
            "route_witness_digest": self.route_witness_digest,
            "forwarding_receipt_digest": self.forwarding_receipt_digest,
            "operator_effect_digest": self.operator_effect_digest,
            "implementation_fingerprint": self.implementation_fingerprint,
            "backend_receipt_digest": self.backend_receipt_digest,
            "structural_memory_receipts": [
                [binding, receipt.to_dict()]
                for binding, receipt in self.structural_memory_receipts
            ],
            **({"execution_claim": dict(self.execution_claim)} if self.execution_claim is not None else {}),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "DataflowAddFrontierReceipt":
        """Mathematics: rehydrate a versioned binary operation receipt and revalidate every route/read field."""
        expected_schema = {
            "DataflowAddFrontierReceipt": "mailcpu.dataflow.add-frontier-receipt.v3",
            "DataflowCompareFrontierReceipt": "mailcpu.dataflow.compare-frontier-receipt.v1",
            "DataflowMultiplyFrontierReceipt": "mailcpu.dataflow.multiply-frontier-receipt.v1",
        }.get(cls.__name__)
        if expected_schema is None:
            raise OperationNativeDataflowError("unsupported typed binary frontier receipt class")
        expected = {
            "schema", "request_digest", "results", "host_id", "peer_id", "peer_path",
            "route_witness_digest", "forwarding_receipt_digest", "operator_effect_digest",
            "implementation_fingerprint", "backend_receipt_digest", "structural_memory_receipts",
        }
        if not isinstance(payload, Mapping) or set(payload) not in (expected, expected | {"execution_claim"}):
            raise OperationNativeDataflowError("binary frontier receipt fields are invalid")
        if payload["schema"] != expected_schema:
            raise OperationNativeDataflowError("binary frontier receipt schema does not match its typed operation")
        if (
            not isinstance(payload["results"], list)
            or not isinstance(payload["peer_path"], list)
            or not isinstance(payload["structural_memory_receipts"], list)
        ):
            raise OperationNativeDataflowError("binary frontier receipt result/path/read fields are malformed")
        results = []
        for item in payload["results"]:
            if not isinstance(item, list) or len(item) != 2:
                raise OperationNativeDataflowError("binary frontier receipt result lane is malformed")
            results.append((item[0], item[1]))
        memory_receipts = []
        for item in payload["structural_memory_receipts"]:
            if not isinstance(item, list) or len(item) != 2 or not isinstance(item[1], Mapping):
                raise OperationNativeDataflowError("binary frontier Structural Memory receipt entry is malformed")
            memory_receipts.append((item[0], StructuralMemoryReadReceipt.from_dict(item[1])))
        return cls(
            request_digest=payload["request_digest"],
            results=tuple(results),
            host_id=payload["host_id"],
            peer_id=payload["peer_id"],
            peer_path=tuple(payload["peer_path"]),
            route_witness_digest=payload["route_witness_digest"],
            forwarding_receipt_digest=payload["forwarding_receipt_digest"],
            operator_effect_digest=payload["operator_effect_digest"],
            implementation_fingerprint=payload["implementation_fingerprint"],
            backend_receipt_digest=payload["backend_receipt_digest"],
            structural_memory_receipts=tuple(memory_receipts),
            execution_claim=payload.get("execution_claim"),
        )


class DataflowCompareFrontierReceipt(DataflowAddFrontierReceipt):
    """Verified transport result for a COMPARE frontier, retaining lane and route identities."""

    def to_dict(self) -> dict[str, Any]:
        """Mathematics: serialize comparison execution evidence under its distinct operation schema."""
        payload = super().to_dict()
        payload["schema"] = "mailcpu.dataflow.compare-frontier-receipt.v1"
        return payload


class DataflowMultiplyFrontierReceipt(DataflowAddFrontierReceipt):
    """Verified transport result for a MUL frontier, retaining lane and route identities."""

    def to_dict(self) -> dict[str, Any]:
        """Mathematics: serialize multiplication execution evidence under its distinct operation schema."""
        payload = super().to_dict()
        payload["schema"] = "mailcpu.dataflow.multiply-frontier-receipt.v1"
        return payload


@dataclass(frozen=True)
class OperationNativeDataflowReport:
    """Local DAG result plus independently retained remote operation receipts."""

    execution: DataflowExecutionReport
    frontier_receipts: tuple[DataflowAddFrontierReceipt, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.execution, DataflowExecutionReport):
            raise OperationNativeDataflowError("execution must be a DataflowExecutionReport")
        receipts = tuple(self.frontier_receipts)
        from .partitioned_dataflow import BinaryFrontierCompositeReceipt
        if any(
            not isinstance(item, DataflowAddFrontierReceipt)
            and not isinstance(item, BinaryFrontierCompositeReceipt)
            for item in receipts
        ):
            raise OperationNativeDataflowError("frontier_receipts must contain typed single-host or composite receipts")
        if len({item.request_digest for item in receipts}) != len(receipts):
            raise OperationNativeDataflowError("one execution cannot repeat an binary frontier request identity")
        object.__setattr__(self, "frontier_receipts", receipts)

    def _payload(self) -> dict[str, Any]:
        """Mathematics: project the report fields that participate in its content digest."""
        return {
            "schema": "mailcpu.operation-native-dataflow-execution.v2",
            "execution": self.execution.to_dict(),
            "frontier_receipts": [item.to_dict() for item in self.frontier_receipts],
        }

    @property
    def digest(self) -> str:
        """Mathematics: bind the local execution and all route-bound remote frontier receipts."""
        return canonical_value_digest(self._payload())

    def to_dict(self) -> dict[str, Any]:
        """Mathematics: serialize the exact typed operation identity and its bound fields."""
        return {**self._payload(), "digest": self.digest}


def _contextual_orbit_predecessors(
    graph: NavigableComputationDAG,
    operand: Mapping[str, Any],
    node_id: str,
) -> tuple[ContextualOrbitDataflowInput, ...]:
    """Mathematics: collect compact, verified orbit provenance from the dependency's DAG ancestry."""
    if operand.get("kind") != "dependency":
        return ()
    dependency_id = operand.get("node_id")
    if not isinstance(dependency_id, str):
        raise OperationNativeDataflowError(f"node {node_id!r} has a malformed dependency operand")
    ancestor_ids = set(graph.lineage(dependency_id)) | {dependency_id}
    collected: dict[str, ContextualOrbitDataflowInput] = {}
    for ancestor_id in sorted(ancestor_ids):
        result = graph.result(ancestor_id)
        raw = result.get("contextual_orbit_input")
        if raw is None:
            continue
        if not isinstance(raw, Mapping):
            raise OperationNativeDataflowError(f"node {node_id!r} has malformed contextual-orbit predecessor evidence")
        try:
            predecessor = ContextualOrbitDataflowInput.from_dict(raw)
        except (TypeError, ValueError, KeyError) as exc:
            raise OperationNativeDataflowError(f"node {node_id!r} contextual-orbit predecessor failed verification: {exc}") from exc
        if (
            result.get("predecessor_digest") != predecessor.digest
            or result.get("value") != predecessor.value
            or result.get("selected_coordinate") != predecessor.selected_coordinate
            or result.get("selected_value") != predecessor.selected_value
            or result.get("receipt_digest") != predecessor.receipt.digest
        ):
            raise OperationNativeDataflowError(f"node {node_id!r} contextual-orbit predecessor result was altered")
        collected[predecessor.digest] = predecessor
    return tuple(collected[key] for key in sorted(collected))


def _operand_value(
    graph: NavigableComputationDAG,
    operand: Mapping[str, Any],
    node_id: str,
) -> int | VirtualStructuralMemoryRef:
    """Mathematics: resolve a literal/value/predecessor or preserve a pinned symbolic memory address without reading it."""
    kind = operand.get("kind")
    if kind in {"literal", "initial"}:
        value = operand.get("value")
    elif kind == "dependency":
        dependency_id = operand.get("node_id")
        if not isinstance(dependency_id, str):
            raise OperationNativeDataflowError(f"node {node_id!r} has a malformed dependency operand")
        dependency = graph.result(dependency_id)
        value = dependency.get("value")
    elif kind == "structural_memory":
        raw_reference = operand.get("reference")
        if not isinstance(raw_reference, Mapping):
            raise OperationNativeDataflowError(f"node {node_id!r} has a malformed symbolic Structural Memory operand")
        reference = VirtualStructuralMemoryRef.from_dict(raw_reference)
        if reference.binding != operand.get("register"):
            raise OperationNativeDataflowError(f"node {node_id!r} Structural Memory binding differs from its source register")
        return reference
    else:
        raise OperationNativeDataflowError(f"node {node_id!r} has an unsupported operand source")
    return _bounded_binary_integer(value, f"operand for node {node_id}")


def _lane_operand(
    value: int | VirtualStructuralMemoryRef,
    *,
    node_id: str,
    side: str,
    source_register: Any,
) -> tuple[int | None, str | None, VirtualStructuralMemoryRef | None]:
    """Mathematics: map one compiled register operand into a stable inline or lane-bound symbolic reference."""
    if isinstance(value, VirtualStructuralMemoryRef):
        if not isinstance(source_register, str) or _REGISTER.fullmatch(source_register) is None:
            raise OperationNativeDataflowError("symbolic ADD operand is missing its source register")
        return None, source_register, _memory_reference_with_binding(value, f"{node_id}.{side}")
    return _bounded_binary_integer(value, f"{side} ADD operand"), (
        source_register if isinstance(source_register, str) else None
    ), None


def _validate_memory_receipt_for_reference(
    reference: VirtualStructuralMemoryRef,
    receipt: StructuralMemoryReadReceipt,
) -> None:
    """Mathematics: require a receiver read receipt to match every pinned memory coordinate and evidence identity."""
    if (
        receipt.memory_id != reference.memory_id
        or receipt.revision != reference.revision
        or receipt.coordinate != reference.coordinate
        or receipt.spec_digest != reference.spec_digest
        or receipt.certificate_digest != reference.certificate_digest
        or receipt.context_digest != canonical_value_digest(dict(reference.context))
        or receipt.value_digest != canonical_value_digest({"type": "integer", "value": receipt.value})
    ):
        raise OperationNativeDataflowError("receiver Structural Memory receipt differs from the exact pinned reference")


def _materialize_frontier_operands(
    value: Mapping[str, Any],
) -> tuple[list[int], list[int], int]:
    """Mathematics: realize aligned lane operands from inline literals or receiver-authorized Structural Memory bindings."""
    if not isinstance(value, Mapping):
        raise OperationNativeDataflowError("binary frontier input must be an object")
    if set(value) == {"input", "structural_memory"}:
        raw = value["input"]
        memory = value["structural_memory"]
    else:
        raw = value
        memory = {}
    if not isinstance(raw, Mapping) or set(raw) != {"lanes", "max_steps"}:
        raise OperationNativeDataflowError("binary frontier input fields are invalid")
    if not isinstance(memory, Mapping):
        raise OperationNativeDataflowError("resolved Structural Memory input must be an object")
    lanes = raw["lanes"]
    if not isinstance(lanes, (list, tuple)) or not 1 <= len(lanes) <= _MAX_BINARY_LANES:
        raise OperationNativeDataflowError(f"binary frontier must contain 1..{_MAX_BINARY_LANES} lanes")
    max_steps = raw["max_steps"]
    if type(max_steps) is not int or not 1 <= max_steps <= 10_000:
        raise OperationNativeDataflowError("binary frontier max_steps is outside its bounded profile")

    left_values: list[int] = []
    right_values: list[int] = []
    used_memory_bindings: set[str] = set()
    for index, lane in enumerate(lanes):
        if not isinstance(lane, Mapping) or set(lane) != {"node_id", "left", "right"}:
            raise OperationNativeDataflowError(f"binary frontier lane {index} has invalid fields")
        if not isinstance(lane["node_id"], str) or _NODE_ID.fullmatch(lane["node_id"]) is None:
            raise OperationNativeDataflowError(f"binary frontier lane {index} has an invalid node identity")
        for side in ("left", "right"):
            operand = lane[side]
            if not isinstance(operand, Mapping):
                raise OperationNativeDataflowError(f"binary frontier lane {index} {side} operand must be typed")
            if set(operand) == {"kind", "value"} and operand["kind"] == "inline":
                resolved = _bounded_binary_integer(operand["value"], f"lane {index} {side} value")
            elif set(operand) == {"kind", "binding"} and operand["kind"] == "structural_memory":
                binding = operand["binding"]
                if not isinstance(binding, str) or not binding:
                    raise OperationNativeDataflowError(f"binary frontier lane {index} {side} memory binding is invalid")
                used_memory_bindings.add(binding)
                entry = memory.get(binding)
                if not isinstance(entry, Mapping) or set(entry) != {"value", "receipt"}:
                    raise OperationNativeDataflowError(f"receiver did not resolve Structural Memory binding {binding!r}")
                receipt_payload = entry["receipt"]
                if not isinstance(receipt_payload, Mapping):
                    raise OperationNativeDataflowError(f"Structural Memory binding {binding!r} has no typed receipt")
                receipt = StructuralMemoryReadReceipt.from_dict(receipt_payload)
                resolved = _bounded_binary_integer(entry["value"], f"Structural Memory value {binding}")
                if receipt.value != resolved:
                    raise OperationNativeDataflowError(f"Structural Memory binding {binding!r} value differs from its receipt")
            elif set(operand) == {"kind", "value", "inputs"} and operand["kind"] == "contextual_orbit":
                raw_inputs = operand["inputs"]
                if (
                    not isinstance(raw_inputs, (list, tuple))
                    or not raw_inputs
                    or len(raw_inputs) > _MAX_CONTEXTUAL_ORBIT_INPUTS
                ):
                    raise OperationNativeDataflowError(
                        f"binary frontier lane {index} {side} contextual-orbit provenance is empty, malformed, or exceeds {_MAX_CONTEXTUAL_ORBIT_INPUTS} inputs"
                    )
                try:
                    predecessors = tuple(
                        ContextualOrbitDataflowInput.from_dict(item)
                        for item in raw_inputs
                        if isinstance(item, Mapping)
                    )
                except (TypeError, ValueError, KeyError) as exc:
                    raise OperationNativeDataflowError(f"binary frontier lane {index} {side} contextual-orbit evidence failed verification: {exc}") from exc
                if len(predecessors) != len(raw_inputs) or predecessors != tuple(sorted(predecessors, key=lambda item: item.digest)):
                    raise OperationNativeDataflowError(f"binary frontier lane {index} {side} contextual-orbit provenance ordering or shape is invalid")
                if len({item.digest for item in predecessors}) != len(predecessors):
                    raise OperationNativeDataflowError(f"binary frontier lane {index} {side} contextual-orbit provenance is duplicated")
                resolved = _bounded_binary_integer(operand["value"], f"contextual-orbit-derived value lane {index} {side}")
            else:
                raise OperationNativeDataflowError(f"binary frontier lane {index} {side} operand descriptor is unsupported")
            (left_values if side == "left" else right_values).append(resolved)
    if used_memory_bindings != set(memory):
        raise OperationNativeDataflowError("resolved Structural Memory bindings differ from the lane operand descriptors")
    return left_values, right_values, max_steps


def execute_dataflow_operation_native(
    plan: CompiledMailCPUDataflow,
    dispatcher: Callable[[DataflowAddFrontierRequest], DataflowAddFrontierReceipt] | None = None,
    *,
    operation_dispatchers: Mapping[str, Callable[[Any], Any]] | None = None,
    max_work_units: int | None = None,
    timing_probe: Any | None = None,
) -> OperationNativeDataflowReport:
    """Execute operation-native dataflow and optionally record endpoint-local phase timings."""
    token = None
    if timing_probe is not None:
        if not callable(getattr(timing_probe, "measure", None)) or not callable(getattr(timing_probe, "start", None)) or not callable(getattr(timing_probe, "finish", None)):
            raise OperationNativeDataflowError("timing_probe must expose start/finish/measure")
        token = timing_probe.start(
            "total_completion",
            correlation_id=plan.digest if isinstance(plan, CompiledMailCPUDataflow) else None,
        )
    try:
        return _execute_dataflow_operation_native_impl(
            plan,
            dispatcher,
            operation_dispatchers=operation_dispatchers,
            max_work_units=max_work_units,
            timing_probe=timing_probe,
        )
    finally:
        if token is not None:
            timing_probe.finish(token)


def _execute_dataflow_operation_native_impl(
    plan: CompiledMailCPUDataflow,
    dispatcher: Callable[[DataflowAddFrontierRequest], DataflowAddFrontierReceipt] | None = None,
    *,
    operation_dispatchers: Mapping[str, Callable[[Any], Any]] | None = None,
    max_work_units: int | None = None,
    timing_probe: Any | None = None,
) -> OperationNativeDataflowReport:
    """Mathematics: evaluate a DAG while optionally dispatching typed ADD, COMPARE, and MUL frontiers.

    SET, COPY, and HALT remain local. COMPARE and MUL remain local unless
    their operation-specific dispatchers are supplied. Remote binary frontiers
    are packed into ordered lanes and checked against independent scalar
    definitions before commit.
    """
    if not isinstance(plan, CompiledMailCPUDataflow):
        raise OperationNativeDataflowError("plan must be a CompiledMailCPUDataflow")
    if timing_probe is not None and not callable(getattr(timing_probe, "measure", None)):
        raise OperationNativeDataflowError("timing_probe must expose a measure context manager")
    dispatchers: dict[str, Callable[[Any], Any]] = {}
    if dispatcher is not None:
        if not callable(dispatcher):
            raise OperationNativeDataflowError("dispatcher must be callable")
        dispatchers["ADD"] = dispatcher
    if operation_dispatchers is not None:
        if not isinstance(operation_dispatchers, Mapping):
            raise OperationNativeDataflowError("operation_dispatchers must be a mapping")
        for operation, operation_dispatcher in operation_dispatchers.items():
            if operation not in {"ADD", "COMPARE", "MUL"} or not callable(operation_dispatcher):
                raise OperationNativeDataflowError("operation_dispatchers keys must be ADD, COMPARE, or MUL with callable dispatchers")
            dispatchers[operation] = operation_dispatcher
    if not dispatchers:
        raise OperationNativeDataflowError("at least one operation-native dispatcher is required")
    limit = len(plan.nodes) if max_work_units is None else max_work_units
    if type(limit) is not int or limit < 1 or len(plan.nodes) > limit:
        raise OperationNativeDataflowError("compiled graph exceeds max_work_units")

    graph = plan.graph()
    node_by_id = {node.node_id: node for node in plan.nodes}
    receipts: list[DataflowAddFrontierReceipt] = []
    resolved_initial_registers: dict[str, int] = {}
    executed_frontiers: list[tuple[str, ...]] = []
    committed: list[str] = []

    for frontier_index, expected_frontier in enumerate(plan.frontiers):
        ready = tuple(node.node_id for node in graph.ready_nodes())
        if ready != expected_frontier:
            raise OperationNativeDataflowError("live DAG readiness differs from the compiled frontier")

        pending: dict[str, dict[str, Any]] = {}
        operation_lanes: dict[str, list[DataflowBinaryLane]] = {"ADD": [], "COMPARE": [], "MUL": []}
        for node_id in expected_frontier:
            node = node_by_id[node_id]
            payload = node.payload
            opcode = payload.get("opcode")
            destination = payload.get("destination")
            if payload.get("kind") == "mailcpu.register-dataflow.contextual-orbit-input":
                register = payload.get("register")
                predecessor = dict(plan.contextual_orbit_inputs).get(register)
                if (
                    not isinstance(register, str)
                    or predecessor is None
                    or payload.get("source_digest") != predecessor.digest
                    or payload.get("field") != predecessor.field
                    or payload.get("request_digest") != predecessor.request.digest
                    or payload.get("receipt_digest") != predecessor.receipt.digest
                ):
                    raise OperationNativeDataflowError("contextual-orbit predecessor node differs from the compiled typed input")
                resolved_initial_registers[register] = predecessor.value
                pending[node_id] = {
                    "register": register,
                    "value": predecessor.value,
                    "contextual_orbit_input": predecessor.to_dict(),
                    "predecessor_digest": predecessor.digest,
                    "selected_coordinate": predecessor.selected_coordinate,
                    "selected_value": predecessor.selected_value,
                    "receipt_digest": predecessor.receipt.digest,
                }
                continue
            if opcode == Op.HALT.value:
                pending[node_id] = {
                    "status": RunStatus.HALTED.value,
                    "pc": payload["pc"],
                    "steps": payload["instruction_count"],
                    "halted": True,
                    "blocked": False,
                }
                continue

            operands = payload.get("operands")
            if not isinstance(operands, list):
                raise OperationNativeDataflowError(f"node {node_id!r} has no typed operand list")
            if opcode == Op.ADD.value or (opcode in {Op.COMPARE.value, Op.MUL.value} and opcode in dispatchers):
                operation = opcode
                if len(operands) != 2:
                    raise OperationNativeDataflowError(f"{operation} node {node_id!r} must have two operands")
                left_value = _operand_value(graph, operands[0], node_id)
                right_value = _operand_value(graph, operands[1], node_id)
                left_orbit_inputs = _contextual_orbit_predecessors(graph, operands[0], node_id)
                right_orbit_inputs = _contextual_orbit_predecessors(graph, operands[1], node_id)
                left, left_register, left_reference = _lane_operand(
                    left_value,
                    node_id=node_id,
                    side="left",
                    source_register=operands[0].get("register"),
                )
                right, right_register, right_reference = _lane_operand(
                    right_value,
                    node_id=node_id,
                    side="right",
                    source_register=operands[1].get("register"),
                )
                operation_lanes[operation].append(DataflowBinaryLane(
                    node_id=node_id,
                    node_digest=node.digest,
                    destination=destination,
                    left=left,
                    right=right,
                    left_register=left_register,
                    right_register=right_register,
                    left_reference=left_reference,
                    right_reference=right_reference,
                    left_orbit_inputs=left_orbit_inputs,
                    right_orbit_inputs=right_orbit_inputs,
                ))
                continue

            values = [_operand_value(graph, item, node_id) for item in operands]
            if any(isinstance(item, VirtualStructuralMemoryRef) for item in values):
                raise OperationNativeDataflowError(
                    f"symbolic Structural Memory operands are only admitted by remote ADD/COMPARE/MUL in this execution profile (node {node_id!r})"
                )
            if opcode in {Op.SET.value, Op.COPY.value}:
                if len(values) != 1:
                    raise OperationNativeDataflowError(f"{opcode} node {node_id!r} must have one operand")
                result_value = values[0]
            elif opcode == Op.MUL.value:
                if len(values) != 2:
                    raise OperationNativeDataflowError("MUL node must have two operands")
                if timing_probe is None:
                    result_value = values[0] * values[1]
                else:
                    with timing_probe.measure("local_compute", correlation_id=plan.digest):
                        result_value = values[0] * values[1]
            elif opcode == Op.COMPARE.value:
                if len(values) != 2:
                    raise OperationNativeDataflowError("COMPARE node must have two operands")
                result_value = compare_values(values[0], values[1])
            else:
                raise OperationNativeDataflowError(f"compiled opcode {opcode!r} is unsupported")

            if not isinstance(destination, str):
                raise OperationNativeDataflowError(f"node {node_id!r} has no destination register")
            pending[node_id] = {
                "register": destination,
                "value": _strict_integer(result_value, f"result for node {node_id}"),
            }

        for operation in ("ADD", "COMPARE", "MUL"):
            lanes = operation_lanes[operation]
            if not lanes:
                continue
            operation_dispatcher = dispatchers.get(operation)
            if operation_dispatcher is None:
                raise OperationNativeDataflowError(f"no operation-native dispatcher is configured for {operation}")
            expected_operator_spec = {
                "ADD": dataflow_add_operator_spec,
                "COMPARE": dataflow_compare_operator_spec,
                "MUL": dataflow_multiply_operator_spec,
            }[operation]()
            operator_spec = getattr(operation_dispatcher, "operator_spec", expected_operator_spec)
            if not isinstance(operator_spec, OperatorSpec) or operator_spec.digest != expected_operator_spec.digest:
                raise OperationNativeDataflowError(
                    f"{operation} dispatcher does not advertise the canonical {expected_operator_spec.operator_id}@{expected_operator_spec.version} contract"
                )
            request_type = {
                "ADD": DataflowAddFrontierRequest,
                "COMPARE": DataflowCompareFrontierRequest,
                "MUL": DataflowMultiplyFrontierRequest,
            }[operation]
            receipt_type = {
                "ADD": DataflowAddFrontierReceipt,
                "COMPARE": DataflowCompareFrontierReceipt,
                "MUL": DataflowMultiplyFrontierReceipt,
            }[operation]
            request = request_type(
                plan_digest=plan.digest,
                context_digest=plan.context_digest,
                frontier_index=frontier_index,
                lanes=tuple(sorted(lanes, key=lambda item: item.node_id)),
            )
            receipt = operation_dispatcher(request)
            from .partitioned_dataflow import BinaryFrontierCompositeReceipt
            is_composite = (
                isinstance(receipt, BinaryFrontierCompositeReceipt)
                and receipt.operation == operation
            )
            if type(receipt) is not receipt_type and not is_composite:
                raise OperationNativeDataflowError(
                    f"dispatcher did not return the exact typed {operation} frontier receipt or its verified composite parent receipt"
                )
            if receipt.request_digest != request.digest:
                raise OperationNativeDataflowError("remote receipt belongs to a different frontier request")
            expected_ids = tuple(item.node_id for item in request.lanes)
            actual_ids = tuple(item[0] for item in receipt.results)
            if actual_ids != expected_ids:
                raise OperationNativeDataflowError("remote result lane identities differ from the exact request ordering")

            returned = dict(receipt.results)
            expected_memory_references = {
                reference.binding: reference
                for lane in request.lanes
                for reference in (lane.left_reference, lane.right_reference)
                if reference is not None
            }
            received_memory_receipts = dict(receipt.structural_memory_receipts)
            if set(received_memory_receipts) != set(expected_memory_references):
                raise OperationNativeDataflowError(
                    "receiver Structural Memory receipt bindings differ from the exact frontier request"
                )
            for binding, reference in expected_memory_references.items():
                memory_receipt = received_memory_receipts[binding]
                _validate_memory_receipt_for_reference(reference, memory_receipt)
                matching_registers = {
                    lane.left_register
                    for lane in request.lanes
                    if lane.left_reference is not None and lane.left_reference.binding == binding
                } | {
                    lane.right_register
                    for lane in request.lanes
                    if lane.right_reference is not None and lane.right_reference.binding == binding
                }
                if len(matching_registers) != 1:
                    raise OperationNativeDataflowError("Structural Memory binding does not identify exactly one source register")
                source_register = next(iter(matching_registers))
                previous_value = resolved_initial_registers.get(source_register)
                if previous_value is not None and previous_value != memory_receipt.value:
                    raise OperationNativeDataflowError("one symbolic Structural Memory register resolved inconsistently across frontiers")
                resolved_initial_registers[source_register] = memory_receipt.value

            def verify_lane(lane: DataflowBinaryLane) -> None:
                """Mathematics: evaluate the exact lane operation after resolving only its pinned receiver-side operands."""
                # The independent scalar oracle consumes receiver-resolved values
                # only after checking their exact pinned memory identities.
                left_value = lane.left
                if lane.left_reference is not None:
                    left_value = received_memory_receipts[lane.left_reference.binding].value
                right_value = lane.right
                if lane.right_reference is not None:
                    right_value = received_memory_receipts[lane.right_reference.binding].value
                left_integer = _bounded_binary_integer(left_value, f"left operand for {lane.node_id}")
                right_integer = _bounded_binary_integer(right_value, f"right operand for {lane.node_id}")
                if operation == "ADD":
                    expected_value = _bounded_binary_integer(
                        left_integer + right_integer, f"ADD result for {lane.node_id}"
                    )
                elif operation == "MUL":
                    expected_value = _bounded_binary_integer(
                        left_integer * right_integer, f"MUL result for {lane.node_id}"
                    )
                else:
                    expected_value = compare_values(left_integer, right_integer)
                if returned[lane.node_id] != expected_value:
                    raise OperationNativeDataflowError(
                        f"remote {operation} result for {lane.node_id!r} failed the independent scalar oracle"
                    )
                pending[lane.node_id] = {
                    "register": lane.destination,
                    "value": expected_value,
                    "operation": operation,
                    "operator_id": operator_spec.operator_id,
                    "operator_version": operator_spec.version,
                    "operator_contract_digest": operator_spec.digest,
                    "frontier_request_digest": request.digest,
                    "operation_receipt": receipt.to_dict(),
                    "operation_receipt_digest": receipt.digest,
                }

            for lane in request.lanes:
                if timing_probe is None:
                    verify_lane(lane)
                else:
                    with timing_probe.measure("origin_verification", correlation_id=request.digest):
                        verify_lane(lane)
            receipts.append(receipt)

        # The frontier is published only after every remote lane has passed
        # identity, cardinality, type and independent semantic checks. The
        # complete local/remote result map crosses one atomic DAG boundary.
        try:
            graph.commit_frontier(
                pending,
                expected_node_ids=expected_frontier,
            )
        except ComputationDAGError as exc:
            raise OperationNativeDataflowError(f"could not atomically commit verified frontier: {exc}") from exc
        committed.extend(expected_frontier)
        executed_frontiers.append(expected_frontier)

    halt_nodes = [item for item in plan.nodes if item.payload.get("opcode") == Op.HALT.value]
    if len(halt_nodes) != 1:
        raise OperationNativeDataflowError("compiled plan must have exactly one terminal HALT node")
    halt = graph.result(halt_nodes[0].node_id)
    if halt.get("status") != RunStatus.HALTED.value:
        raise OperationNativeDataflowError("terminal node did not commit a HALTED result")

    registers: dict[str, int] = {}
    for source in plan.final_register_sources:
        if source.kind == "initial":
            value = source.value
        elif source.kind == "structural_memory":
            value = resolved_initial_registers.get(source.register)
        else:
            value = graph.result(source.node_id or "").get("value")
        registers[source.register] = _strict_integer(value, f"final register {source.register}")

    snapshot_json = __import__("json").dumps(
        graph.snapshot(),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    report = DataflowExecutionReport(
        plan_digest=plan.digest,
        status=RunStatus.HALTED.value,
        pc=halt["pc"],
        steps=halt["steps"],
        halted=True,
        blocked=False,
        registers=tuple(sorted(registers.items())),
        committed_node_ids=tuple(committed),
        executed_frontiers=tuple(executed_frontiers),
        _dag_snapshot_json=snapshot_json,
        resolved_initial_registers=tuple(sorted(resolved_initial_registers.items())),
    )
    return OperationNativeDataflowReport(report, tuple(receipts))


def dataflow_multiply_operator_spec() -> OperatorSpec:
    """Mathematics: define a strict integer product contract for CPU and E-GPU realizations."""
    return OperatorSpec(
        operator_id="mailcpu.dataflow.multiply_frontier",
        version=1,
        description="Apply integer multiplication to 1..64 aligned strict-integer lanes; operands and results are bounded to 4096 bits and contextual-orbit predecessors are verified at the receiver",
        input_kind="object",
        output_kind="object",
        substrates=("cpu", "gpu"),
        required_rights=frozenset({"compute"}),
        base_energy=16,
        energy_per_byte=2,
        max_input_bytes=262_144,
        max_output_bytes=262_144,
        deterministic=True,
        effect_mode="pure",
    )


def make_cpu_dataflow_multiply_handler(
    *,
    timing_probe: Any | None = None,
) -> Callable[[Mapping[str, Any], VirtualLayerWorkload], dict[str, Any]]:
    """Mathematics: construct the CPU realization of the common bounded integer-product Ground."""
    if timing_probe is not None and not callable(getattr(timing_probe, "measure", None)):
        raise OperationNativeDataflowError("timing_probe must expose a measure context manager")

    def execute(value: Mapping[str, Any], workload: VirtualLayerWorkload) -> dict[str, Any]:
        """Mathematics: map aligned strict integer pairs through the product law."""
        if timing_probe is None:
            left, right, _max_steps = _materialize_frontier_operands(value)
            outputs = [
                _bounded_binary_integer(a * b, f"CPU MUL result[{index}]")
                for index, (a, b) in enumerate(zip(left, right))
            ]
        else:
            with timing_probe.measure("receiver_provenance_validation", correlation_id=workload.digest):
                left, right, _max_steps = _materialize_frontier_operands(value)
            with timing_probe.measure("backend_compute", correlation_id=workload.digest):
                outputs = [
                    _bounded_binary_integer(a * b, f"CPU MUL result[{index}]")
                    for index, (a, b) in enumerate(zip(left, right))
                ]
        backend = {
            "implementation": "mailcpu.cpu.strict-integer-vector-multiply.v1",
            "values": outputs,
        }
        return {
            "values": outputs,
            "backend_method": "cpu.vector.multiply",
            "backend_receipt_digest": canonical_value_digest(backend),
        }
    return execute


def make_egpu_dataflow_multiply_handler(
    egpu_host: Any,
    *,
    timing_probe: Any | None = None,
) -> Callable[[Mapping[str, Any], VirtualLayerWorkload], dict[str, Any]]:
    """Mathematics: bind the common product Ground to the existing receiver-local E-GPU vector.multiply method."""
    from .egpu import EGPUHost

    if not isinstance(egpu_host, EGPUHost):
        raise OperationNativeDataflowError("E-GPU MUL handler requires an EGPUHost instance")
    if (
        egpu_host.simt_host.max_lanes < _MAX_BINARY_LANES
        or egpu_host.simt_host.max_integer_bits < _MAX_BINARY_INTEGER_BITS
    ):
        raise OperationNativeDataflowError(
            "E-GPU host does not implement the full shared 64-lane/4096-bit MUL domain"
        )
    if timing_probe is not None and not callable(getattr(timing_probe, "measure", None)):
        raise OperationNativeDataflowError("timing_probe must expose a measure context manager")

    def execute(value: Mapping[str, Any], workload: VirtualLayerWorkload) -> dict[str, Any]:
        """Mathematics: compute lane-wise products through the existing bounded E-GPU SIMT method and verify them."""
        if timing_probe is None:
            left, right, max_steps = _materialize_frontier_operands(value)
            result = egpu_host.execute_authorized_method(
                "vector.multiply",
                {
                    "method": "vector.multiply",
                    "left": left,
                    "right": right,
                    "max_steps": max_steps,
                },
            )
        else:
            with timing_probe.measure("receiver_provenance_validation", correlation_id=workload.digest):
                left, right, max_steps = _materialize_frontier_operands(value)
            with timing_probe.measure("backend_compute", correlation_id=workload.digest):
                result = egpu_host.execute_authorized_method(
                    "vector.multiply",
                    {
                        "method": "vector.multiply",
                        "left": left,
                        "right": right,
                        "max_steps": max_steps,
                    },
                )
        def verify_result() -> list[int]:
            """Mathematics: compare every E-GPU output lane with an independent bounded integer multiplication oracle."""
            raw_values = result["result"]["outputs"]["result"]
            if not isinstance(raw_values, list) or len(raw_values) != len(left):
                raise OperationNativeDataflowError("E-GPU MUL returned a result vector outside the shared lane shape")
            values = [
                _bounded_binary_integer(item, f"E-GPU MUL result[{index}]")
                for index, item in enumerate(raw_values)
            ]
            expected = [
                _bounded_binary_integer(a * b, f"MUL reference result[{index}]")
                for index, (a, b) in enumerate(zip(left, right))
            ]
            if values != expected:
                raise OperationNativeDataflowError("E-GPU MUL failed its independent scalar reference check")
            return values
        if timing_probe is None:
            values = verify_result()
        else:
            with timing_probe.measure("receiver_backend_verification", correlation_id=workload.digest):
                values = verify_result()
        return {
            "values": values,
            "backend_method": "egpu.vector.multiply",
            "backend_receipt_digest": result["receipt_digest"],
            "backend_host_id": result["host_id"],
        }
    return execute


def dataflow_compare_operator_spec() -> OperatorSpec:
    """Mathematics: define a strict integer sign-comparison contract for CPU and E-GPU realizations."""
    return OperatorSpec(
        operator_id="mailcpu.dataflow.compare_frontier",
        version=1,
        description="Apply sign(left-right) to 1..64 aligned strict-integer lanes bounded to 4096 bits; verify typed contextual-orbit predecessors at the receiver",
        input_kind="object",
        output_kind="object",
        substrates=("cpu", "gpu"),
        required_rights=frozenset({"compute"}),
        base_energy=16,
        energy_per_byte=2,
        max_input_bytes=262_144,
        max_output_bytes=262_144,
        deterministic=True,
        effect_mode="pure",
    )


def make_cpu_dataflow_compare_handler() -> Callable[[Mapping[str, Any], VirtualLayerWorkload], dict[str, Any]]:
    """Mathematics: construct the CPU realization of the common sign-comparison Ground."""
    def execute(value: Mapping[str, Any], _workload: VirtualLayerWorkload) -> dict[str, Any]:
        """Mathematics: map aligned strict integer pairs through MailCPU compare_values."""
        left, right, _max_steps = _materialize_frontier_operands(value)
        outputs = [compare_values(a, b) for a, b in zip(left, right)]
        backend = {
            "implementation": "mailcpu.cpu.strict-integer-vector-compare.v1",
            "values": outputs,
        }
        return {
            "values": outputs,
            "backend_method": "cpu.vector.compare",
            "backend_receipt_digest": canonical_value_digest(backend),
        }
    return execute


def make_egpu_dataflow_compare_handler(egpu_host: Any) -> Callable[[Mapping[str, Any], VirtualLayerWorkload], dict[str, Any]]:
    """Mathematics: bind the sign-comparison Ground to a bounded receiver-local E-GPU SIMT kernel."""
    from .egpu import EGPUHost

    if not isinstance(egpu_host, EGPUHost):
        raise OperationNativeDataflowError("E-GPU COMPARE handler requires an EGPUHost instance")
    if (
        egpu_host.simt_host.max_lanes < _MAX_BINARY_LANES
        or egpu_host.simt_host.max_integer_bits < _MAX_BINARY_INTEGER_BITS
    ):
        raise OperationNativeDataflowError(
            "E-GPU host does not implement the full shared 64-lane/4096-bit COMPARE domain"
        )

    program = [
        ["load", "a", "left"],
        ["load", "b", "right"],
        ["lt", "less", "a", "b"],
        ["lt", "greater", "b", "a"],
        ["const", "zero", 0],
        ["const", "negative", -1],
        ["const", "positive", 1],
        ["copy", "result", "zero"],
        ["if", "less"],
        ["copy", "result", "negative"],
        ["endif"],
        ["if", "greater"],
        ["copy", "result", "positive"],
        ["endif"],
        ["store", "result", "result"],
        ["halt"],
    ]

    def execute(value: Mapping[str, Any], _workload: VirtualLayerWorkload) -> dict[str, Any]:
        """Mathematics: compute sign(a-b) through the existing E-GPU SIMT kernel and check its scalar projection."""
        left, right, _max_steps = _materialize_frontier_operands(value)
        result = egpu_host.execute_authorized_method(
            "simt.kernel",
            {
                "method": "simt.kernel",
                "lanes": len(left),
                "inputs": {"left": left, "right": right},
                "program": program,
                "max_steps": 32,
            },
        )
        raw_values = result["result"]["outputs"]["result"]
        if not isinstance(raw_values, list) or len(raw_values) != len(left):
            raise OperationNativeDataflowError("E-GPU COMPARE kernel returned a result vector outside the declared lane shape")
        values = [
            _bounded_binary_integer(item, f"E-GPU COMPARE result[{index}]")
            for index, item in enumerate(raw_values)
        ]
        expected = [compare_values(a, b) for a, b in zip(left, right)]
        if values != expected:
            raise OperationNativeDataflowError("E-GPU COMPARE kernel failed its independent scalar reference check")
        backend = {
            "values": values,
            "egpu_host_id": result["host_id"],
            "egpu_receipt_digest": result["receipt_digest"],
        }
        return {
            "values": values,
            "backend_method": "egpu.simt.compare",
            "backend_receipt_digest": result["receipt_digest"],
            "backend_host_id": result["host_id"],
        }
    return execute


def dataflow_add_operator_spec() -> OperatorSpec:
    """Mathematics: define one strict integer vector-add contract for CPU and E-GPU realizations."""
    return OperatorSpec(
        operator_id="mailcpu.dataflow.add_frontier",
        version=3,
        description="Apply strict integer addition to 1..64 aligned lanes with signed operands and results bounded to 4096 bits; resolve pinned Structural Memory operands and verify contextual-orbit predecessor inputs at the receiver",
        input_kind="object",
        output_kind="object",
        substrates=("cpu", "gpu"),
        required_rights=frozenset({"compute"}),
        base_energy=16,
        energy_per_byte=2,
        max_input_bytes=262_144,
        max_output_bytes=262_144,
        deterministic=True,
        effect_mode="pure",
    )


def make_cpu_dataflow_add_handler() -> Callable[[Mapping[str, Any], VirtualLayerWorkload], dict[str, Any]]:
    """Mathematics: construct the CPU realization of the common vector-add Ground."""
    def execute(value: Mapping[str, Any], _workload: VirtualLayerWorkload) -> dict[str, Any]:
        """Mathematics: map aligned strict integer pairs through the local CPU addition law."""
        left, right, _max_steps = _materialize_frontier_operands(value)
        outputs = []
        for index, (a, b) in enumerate(zip(left, right)):
            outputs.append(_bounded_binary_integer(a + b, f"CPU ADD result[{index}]"))
        backend = {
            "implementation": "mailcpu.cpu.strict-integer-vector-add.v1",
            "values": outputs,
        }
        return {
            "values": outputs,
            "backend_method": "cpu.vector.add",
            "backend_receipt_digest": canonical_value_digest(backend),
        }
    return execute


def make_egpu_dataflow_add_handler(egpu_host: Any) -> Callable[[Mapping[str, Any], VirtualLayerWorkload], dict[str, Any]]:
    """Mathematics: bind the common vector-add Ground to one trusted local EGPUHost instance."""
    from .egpu import EGPUHost

    if not isinstance(egpu_host, EGPUHost):
        raise OperationNativeDataflowError("E-GPU ADD handler requires an EGPUHost instance")
    if (
        egpu_host.simt_host.max_lanes < _MAX_BINARY_LANES
        or egpu_host.simt_host.max_integer_bits < _MAX_BINARY_INTEGER_BITS
    ):
        raise OperationNativeDataflowError(
            "E-GPU host does not implement the full shared 64-lane/4096-bit ADD domain"
        )

    def execute(value: Mapping[str, Any], _workload: VirtualLayerWorkload) -> dict[str, Any]:
        """Mathematics: realize the ordered vector-add observation through the local E-GPU method graph."""
        left, right, max_steps = _materialize_frontier_operands(value)
        result = egpu_host.execute_authorized_method(
            "vector.add",
            {
                "method": "vector.add",
                "left": left,
                "right": right,
                "max_steps": max_steps,
            },
        )
        values = result["result"]["outputs"]["result"]
        if not isinstance(values, list) or len(values) != len(left):
            raise OperationNativeDataflowError("E-GPU returned a result vector outside the shared ADD shape")
        values = [
            _bounded_binary_integer(item, f"E-GPU ADD result[{index}]")
            for index, item in enumerate(values)
        ]
        backend = {
            "values": values,
            "egpu_host_id": result["host_id"],
            "egpu_receipt_digest": result["receipt_digest"],
        }
        return {
            "values": values,
            "backend_method": "egpu.vector.add",
            "backend_receipt_digest": result["receipt_digest"],
            "backend_host_id": result["host_id"],
        }
    return execute


class ComputationalFabricDataflowBinaryDispatcher:
    """Turn one typed binary frontier into a Virtual Layer workload and multi-hop operation request."""

    def __init__(
        self,
        *,
        origin_peer_id: str,
        directory: Any,
        forwarding_clients: Mapping[str, ComputationalFabricForwardingClient],
        system: SystemIdentity,
        ground: VirtualGroundRef,
        operator_spec: OperatorSpec,
        operation: str = "ADD",
        computational_ground_fingerprint: str = "",
        budget: VirtualBudget,
        eligible_nodes_by_frontier: Mapping[int, Sequence[str]] | Callable[[DataflowAddFrontierRequest], Sequence[str]],
        origin_channel: str,
        first_sequence: int,
        logical_time: int = 0,
        max_hops: int = 8,
        metric_order: Sequence[RouteMetricKey],
        max_steps: int = 64,
        timing_probe: Any | None = None,
        execution_claim_store: TransferableExecutionClaimStore | None = None,
    ) -> None:
        from .computational_fabric import ComputationalFabricDirectory

        if not isinstance(directory, ComputationalFabricDirectory):
            raise OperationNativeDataflowError("dispatcher requires a ComputationalFabricDirectory")
        if directory.local_peer_id != origin_peer_id:
            raise OperationNativeDataflowError("origin peer must own the supplied fabric directory")
        if not forwarding_clients:
            raise OperationNativeDataflowError("dispatcher requires at least one authenticated next-hop client")
        clients = dict(forwarding_clients)
        if any(
            not isinstance(client, ComputationalFabricForwardingClient)
            or peer_id != client.remote_endpoint.peer_id
            or client.local_peer_id != origin_peer_id
            or client.origin_channel != origin_channel
            for peer_id, client in clients.items()
        ):
            raise OperationNativeDataflowError("forwarding clients are not bound to this origin/channel")
        if not isinstance(system, SystemIdentity) or not isinstance(ground, VirtualGroundRef):
            raise OperationNativeDataflowError("dispatcher requires typed System and Virtual Grounds")
        if not isinstance(operator_spec, OperatorSpec) or not operator_spec.replay_safe:
            raise OperationNativeDataflowError("dispatcher requires a deterministic pure OperatorSpec")
        expected_operator = {
            "ADD": ("mailcpu.dataflow.add_frontier", 3),
            "COMPARE": ("mailcpu.dataflow.compare_frontier", 1),
            "MUL": ("mailcpu.dataflow.multiply_frontier", 1),
        }.get(operation)
        if expected_operator is None or (operator_spec.operator_id, operator_spec.version) != expected_operator:
            raise OperationNativeDataflowError("dispatcher operator contract does not match its binary operation")
        _digest(computational_ground_fingerprint, "computational_ground_fingerprint")
        if not isinstance(budget, VirtualBudget):
            raise OperationNativeDataflowError("dispatcher requires a VirtualBudget")
        if not isinstance(origin_channel, str) or not origin_channel.strip():
            raise OperationNativeDataflowError("origin_channel must be non-empty")
        if type(first_sequence) is not int or first_sequence < 1:
            raise OperationNativeDataflowError("first_sequence must be a positive strict integer")
        if type(logical_time) is not int or logical_time < 0:
            raise OperationNativeDataflowError("logical_time must be a non-negative strict integer")
        if type(max_hops) is not int or max_hops < 1:
            raise OperationNativeDataflowError("max_hops must be a positive strict integer")
        if type(max_steps) is not int or not 1 <= max_steps <= 10_000:
            raise OperationNativeDataflowError("max_steps is outside the bounded E-GPU method range")
        if timing_probe is not None and not callable(getattr(timing_probe, "measure", None)):
            raise OperationNativeDataflowError("timing_probe must expose a measure context manager")
        if execution_claim_store is not None:
            if not isinstance(execution_claim_store, TransferableExecutionClaimStore):
                raise OperationNativeDataflowError("execution_claim_store must be a TransferableExecutionClaimStore or None")
            if execution_claim_store.coordinator.membership.owner_id != origin_peer_id:
                raise OperationNativeDataflowError("execution claim authority owner must equal the computational origin peer")
        metrics = tuple(metric_order)
        if not metrics or any(not isinstance(item, RouteMetricKey) for item in metrics):
            raise OperationNativeDataflowError("metric_order must contain RouteMetricKey values")
        self.origin_peer_id = origin_peer_id
        self.directory = directory
        self.forwarding_clients = clients
        self.system = system
        self.ground = ground
        self.operator_spec = operator_spec
        self.operation = operation
        self.computational_ground_fingerprint = computational_ground_fingerprint
        self.budget = budget
        self.eligible_nodes_by_frontier = eligible_nodes_by_frontier
        self.origin_channel = origin_channel
        self.first_sequence = first_sequence
        self.frontier_sequence_stride = 1
        self.logical_time = logical_time
        self.max_hops = max_hops
        self.metric_order = metrics
        self.max_steps = max_steps
        self.timing_probe = timing_probe
        self.execution_claim_store = execution_claim_store

    def prepare_execution_claims(
        self,
        parent_request: DataflowAddFrontierRequest | DataflowCompareFrontierRequest | DataflowMultiplyFrontierRequest,
        partitions: Sequence[Any],
    ) -> dict[str, PortableExecutionClaimBundle]:
        """Mathematics: Batch-create or refresh every child claim under one quorum generation before any sibling is dispatched."""
        if self.execution_claim_store is None:
            return {}
        if not isinstance(partitions, (list, tuple)) or not 1 <= len(partitions) <= 64:
            raise OperationNativeDataflowError("claim preparation requires one to 64 typed child partitions")
        specifications = []
        keys = []
        for partition in partitions:
            address = getattr(partition, "address", None)
            route = getattr(partition, "route_witness", None)
            child_request = getattr(partition, "request", None)
            if (
                not isinstance(address, ComputationalAddress)
                or type(child_request) not in {
                    DataflowAddFrontierRequest,
                    DataflowCompareFrontierRequest,
                    DataflowMultiplyFrontierRequest,
                }
                or route is None
                or route.address_digest != address.digest
                or route.target_host.implementation_fingerprint is None
            ):
                raise OperationNativeDataflowError("claim preparation received an incomplete typed child partition")
            if address.operator_contract_digest != self.operator_spec.digest:
                raise OperationNativeDataflowError("claim child address uses a different operator contract")
            if address.computational_ground_fingerprint != self.computational_ground_fingerprint:
                raise OperationNativeDataflowError("claim child address uses a different Computational Ground")
            keys.append(partition.digest)
            specifications.append({
                "parent_request_digest": parent_request.digest,
                "child_request_digest": child_request.digest,
                "address_digest": address.digest,
                "operator_spec": self.operator_spec,
                "computational_ground_fingerprint": self.computational_ground_fingerprint,
                "owner_peer_id": route.target_host.peer_id,
                "owner_host_id": route.target_host.host_id,
                "implementation_fingerprint": route.target_host.implementation_fingerprint,
            })
        try:
            bundles = self.execution_claim_store.create_many(tuple(specifications))
        except TransferableExecutionClaimError as exc:
            raise OperationNativeDataflowError(f"cannot prepare quorum-bound child execution claims: {exc}") from exc
        if len(bundles) != len(keys):
            raise OperationNativeDataflowError("claim authority returned the wrong number of child tickets")
        return dict(zip(keys, bundles))

    def refresh_execution_claims(
        self,
        claim_ids: Sequence[str],
    ) -> dict[str, PortableExecutionClaimBundle]:
        """Mathematics: Refresh multiple child tickets from one current quorum high-water for recovery/admission retries."""
        if self.execution_claim_store is None:
            raise OperationNativeDataflowError("execution claim refresh requires a configured claim store")
        try:
            bundles = self.execution_claim_store.get_many(claim_ids)
        except TransferableExecutionClaimError as exc:
            raise OperationNativeDataflowError(f"cannot refresh current execution claims: {exc}") from exc
        return {bundle.claim.claim_id: bundle for bundle in bundles}

    def address_for(
        self,
        request: DataflowAddFrontierRequest | DataflowCompareFrontierRequest | DataflowMultiplyFrontierRequest,
    ) -> ComputationalAddress:
        """Build the exact child ComputationalAddress without dispatching or admitting work."""
        from .virtual_layer import VirtualOperatorRef

        expected_request_type = {
            "ADD": DataflowAddFrontierRequest,
            "COMPARE": DataflowCompareFrontierRequest,
            "MUL": DataflowMultiplyFrontierRequest,
        }[self.operation]
        if type(request) is not expected_request_type:
            raise OperationNativeDataflowError(f"dispatcher requires a typed {self.operation} frontier request")
        if callable(self.eligible_nodes_by_frontier):
            eligible_nodes = tuple(self.eligible_nodes_by_frontier(request))
        else:
            eligible_nodes = tuple(self.eligible_nodes_by_frontier.get(request.frontier_index, ()))
        if not eligible_nodes or any(not isinstance(item, str) or not item for item in eligible_nodes):
            raise OperationNativeDataflowError("frontier has no declared eligible execution node")

        structural_references: dict[str, VirtualStructuralMemoryRef] = {}
        wire_lanes: list[dict[str, Any]] = []
        for lane in request.lanes:
            wire_lane: dict[str, Any] = {"node_id": lane.node_id}
            for side in ("left", "right"):
                reference = getattr(lane, f"{side}_reference")
                operand_value = getattr(lane, side)
                if reference is not None:
                    if reference.binding in structural_references:
                        raise OperationNativeDataflowError("frontier Structural Memory binding identities must be unique")
                    structural_references[reference.binding] = reference
                    wire_lane[side] = {"kind": "structural_memory", "binding": reference.binding}
                else:
                    orbit_inputs = getattr(lane, f"{side}_orbit_inputs")
                    if orbit_inputs:
                        wire_lane[side] = {
                            "kind": "contextual_orbit",
                            "value": _bounded_binary_integer(operand_value, f"{lane.node_id} {side} operand"),
                            "inputs": [item.to_dict() for item in orbit_inputs],
                        }
                    else:
                        wire_lane[side] = {
                            "kind": "inline",
                            "value": _bounded_binary_integer(operand_value, f"{lane.node_id} {side} operand"),
                        }
            wire_lanes.append(wire_lane)
        input_value = {"lanes": wire_lanes, "max_steps": self.max_steps}
        operator_reference = VirtualOperatorRef(
            self.operator_spec.operator_id,
            self.operator_spec.version,
            structural_memory=tuple(structural_references[key] for key in sorted(structural_references)),
        )
        workload_id = f"dataflow-{self.operation.lower()}-{request.plan_digest[:12]}-{request.frontier_index:04d}"
        workload = VirtualLayerWorkload(
            workload_id=workload_id,
            system=self.system,
            ground=self.ground,
            intention={
                "goal": {
                    "kind": self.operator_spec.operator_id,
                    "plan_digest": request.plan_digest,
                    "context_digest": request.context_digest,
                    "request_digest": request.digest,
                    "frontier_index": request.frontier_index,
                    "lanes": [item.to_dict() for item in request.lanes],
                }
            },
            operators=(operator_reference,),
            input_value=input_value,
            budget=self.budget,
            logical_time=self.logical_time + request.frontier_index,
            eligible_nodes=eligible_nodes,
            max_hops=self.max_hops,
            schema_version=2 if structural_references else 1,
        )
        return ComputationalAddress.from_workload(
            workload,
            self.operator_spec.operator_id,
            self.operator_spec,
            self.computational_ground_fingerprint,
            program_fingerprint=None,
            metric_order=self.metric_order,
        )

    def prepare_routes(
        self,
        request: DataflowAddFrontierRequest | DataflowCompareFrontierRequest | DataflowMultiplyFrontierRequest,
        *,
        max_candidates: int = 128,
    ) -> tuple[ComputationalAddress, Any]:
        """Return one exact child address and a bounded, non-authoritative set of feasible remote routes."""
        from .computational_fabric import ComputationalFabricResolver

        if type(max_candidates) is not int or not 1 <= max_candidates <= 128:
            raise OperationNativeDataflowError("max_candidates must be in the range 1..128")
        address = self.address_for(request)
        resolver = ComputationalFabricResolver()
        if self.timing_probe is None:
            placements = resolver.resolve_candidates(
                address,
                self.directory,
                origin_peer_id=self.origin_peer_id,
                max_hops=self.max_hops,
                max_candidates=max_candidates,
            )
        else:
            with self.timing_probe.measure("fabric_route_resolution", correlation_id=request.digest):
                placements = resolver.resolve_candidates(
                    address,
                    self.directory,
                    origin_peer_id=self.origin_peer_id,
                    max_hops=self.max_hops,
                    max_candidates=max_candidates,
                )
        return address, placements

    def __call__(
        self,
        request: DataflowAddFrontierRequest | DataflowCompareFrontierRequest | DataflowMultiplyFrontierRequest,
        *,
        route_witness: Any | None = None,
        origin_sequence: int | None = None,
        parent_request_digest: str | None = None,
        claim_bundle: PortableExecutionClaimBundle | None = None,
    ) -> DataflowAddFrontierReceipt | DataflowCompareFrontierReceipt | DataflowMultiplyFrontierReceipt:
        from .computational_fabric import ComputationalFabricStatus
        from .virtual_layer import VirtualOperatorRef

        address = self.address_for(request)
        operator_reference = address.workload.operator_ref(self.operator_spec.operator_id)
        structural_references = {
            reference.binding: reference for reference in operator_reference.structural_memory
        }
        if route_witness is None:
            if self.timing_probe is None:
                planned = ComputationalFabricResolver().resolve(
                    address,
                    self.directory,
                    origin_peer_id=self.origin_peer_id,
                    max_hops=self.max_hops,
                )
            else:
                with self.timing_probe.measure("fabric_route_resolution", correlation_id=request.digest):
                    planned = ComputationalFabricResolver().resolve(
                        address,
                        self.directory,
                        origin_peer_id=self.origin_peer_id,
                        max_hops=self.max_hops,
                    )
            if planned.status is not ComputationalFabricStatus.FOUND or planned.witness is None:
                details = "; ".join(item.detail for item in planned.blockers[:4])
                raise OperationNativeDataflowError(
                    f"fabric could not resolve {self.operation} frontier to an eligible host: {planned.status.value}: {details}"
                )
            route = planned.witness
        else:
            from .computational_fabric import ComputationalFabricRouteWitness

            if not isinstance(route_witness, ComputationalFabricRouteWitness):
                raise OperationNativeDataflowError("preplanned route must be a typed ComputationalFabricRouteWitness")
            _selected_address, placements = self.prepare_routes(request, max_candidates=128)
            matching = tuple(item for item in placements.candidates if item.digest == route_witness.digest)
            if not matching or route_witness.address_digest != address.digest:
                raise OperationNativeDataflowError(
                    "preplanned child route is no longer an exact candidate for the current authenticated directory/topology view"
                )
            route = matching[0]
        if origin_sequence is None:
            selected_origin_sequence = self.first_sequence + request.frontier_index * self.frontier_sequence_stride
        else:
            if type(origin_sequence) is not int or origin_sequence < 1:
                raise OperationNativeDataflowError("origin_sequence override must be a positive strict integer")
            selected_origin_sequence = origin_sequence
        if len(route.peer_path) < 2:
            raise OperationNativeDataflowError("operation-native dispatcher expected a remote host, not local execution")
        if route.target_host.implementation_fingerprint is None:
            raise OperationNativeDataflowError("target host has no pinned implementation fingerprint")
        next_peer = route.peer_path[1]
        client = self.forwarding_clients.get(next_peer)
        if client is None:
            raise OperationNativeDataflowError(f"no authenticated forwarding client is configured for first hop {next_peer!r}")

        if (claim_bundle is None) != (parent_request_digest is None):
            raise OperationNativeDataflowError("parent request digest and portable execution claim must be supplied together")
        if claim_bundle is not None and not isinstance(claim_bundle, PortableExecutionClaimBundle):
            raise OperationNativeDataflowError("claim_bundle must be a typed PortableExecutionClaimBundle")
        if claim_bundle is not None and self.execution_claim_store is None:
            raise OperationNativeDataflowError("claim-bound dispatch requires the origin's live TransferableExecutionClaimStore")
        envelope = ComputationalFabricForwardingEnvelope.begin(
            address,
            route,
            origin_channel=self.origin_channel,
            origin_sequence=selected_origin_sequence,
            parent_request_digest=parent_request_digest,
            claim_bundle=claim_bundle,
        )
        if self.timing_probe is None:
            hop_receipt = client.forward(envelope, self.directory)
        else:
            with self.timing_probe.measure("origin_round_trip", correlation_id=request.digest):
                hop_receipt = client.forward(envelope, self.directory)
        if not isinstance(hop_receipt, ComputationalFabricHopReceipt):
            raise OperationNativeDataflowError(
                "fabric forwarding returned no typed ComputationalFabricHopReceipt"
            )
        if not hop_receipt.succeeded:
            terminal = hop_receipt
            while terminal.downstream is not None:
                terminal = terminal.downstream
            outcome = terminal.terminal_execution or {}
            reason = outcome.get("reason") or outcome.get("refusal_reason") or outcome.get("status")
            raise OperationNativeDataflowError(
                "fabric forwarding did not commit a successful terminal execution "
                f"(terminal_peer={terminal.peer_id!r}, status={terminal.status!r}, "
                f"reason={reason!r}, outcome_keys={sorted(outcome)})"
            )
        if hop_receipt.operation_digest != envelope.operation_digest:
            raise OperationNativeDataflowError("forwarding receipt belongs to a different semantic operation")
        terminal = hop_receipt
        while terminal.next_peer_id is not None:
            if terminal.downstream is None:
                raise OperationNativeDataflowError("forwarding receipt has an incomplete downstream chain")
            terminal = terminal.downstream
        if terminal.peer_id != route.peer_path[-1] or not isinstance(terminal.terminal_execution, Mapping):
            raise OperationNativeDataflowError("forwarding receipt does not terminate at the selected host peer")

        terminal_execution = terminal.terminal_execution
        if (
            terminal_execution.get("accepted") is not True
            or terminal_execution.get("executed") is not True
            or terminal_execution.get("status") not in {"executed", "replayed"}
            or not isinstance(terminal_execution.get("execution"), Mapping)
        ):
            raise OperationNativeDataflowError("terminal peer did not return an accepted Hypervisor execution")
        execution_claim_attestation = terminal_execution.get("execution_claim")
        if claim_bundle is not None:
            expected_attestation = {
                "schema": "mailcpu.execution-claim-attestation.v1",
                "claim_id": claim_bundle.claim.claim_id,
                "assignment_epoch": claim_bundle.claim.current_assignment.epoch,
                "ticket_digest": claim_bundle.digest,
                "state_generation": claim_bundle.manifest.generation,
                "state_manifest_digest": claim_bundle.manifest.digest,
            }
            if not isinstance(execution_claim_attestation, Mapping) or dict(execution_claim_attestation) != expected_attestation:
                raise OperationNativeDataflowError("terminal receipt does not preserve the exact admitted claim identity, epoch and quorum ticket")
            try:
                current_bundle = self.refresh_execution_claims((claim_bundle.claim.claim_id,))[claim_bundle.claim.claim_id]
            except OperationNativeDataflowError:
                raise
            current_claim = current_bundle.claim
            if (
                current_claim.status.value != "assigned"
                or current_claim.claim_id != claim_bundle.claim.claim_id
                or current_claim.current_assignment != claim_bundle.claim.current_assignment
                or current_claim.parent_request_digest != claim_bundle.claim.parent_request_digest
                or current_claim.child_request_digest != claim_bundle.claim.child_request_digest
                or current_claim.address_digest != claim_bundle.claim.address_digest
            ):
                raise OperationNativeDataflowError(
                    "origin refused the child result because its assignment changed before receipt acceptance"
                )
        elif execution_claim_attestation is not None:
            raise OperationNativeDataflowError("unclaimed dispatch received an unexpected execution-claim attestation")
        execution = terminal_execution["execution"]
        if execution.get("action") != "allow" or not isinstance(execution.get("effect"), Mapping):
            raise OperationNativeDataflowError("terminal operation is missing its local Hypervisor ALLOW effect")
        effect = execution["effect"]
        if (
            effect.get("kind") != "virtual_layer.operator_result"
            or effect.get("workload_id") != address.workload.workload_id
            or effect.get("workload_digest") != address.workload.digest
            or effect.get("operator_id") != self.operator_spec.operator_id
            or effect.get("operator_version") != self.operator_spec.version
            or effect.get("operator_contract_digest") != self.operator_spec.digest
            or effect.get("input_digest") != address.input_digest
            or not isinstance(effect.get("result"), Mapping)
        ):
            raise OperationNativeDataflowError("terminal operator effect does not bind the addressed workload and contract")
        operator_result = effect["result"]
        if canonical_value_digest(operator_result) != effect.get("result_digest"):
            raise OperationNativeDataflowError("terminal operator result digest is inconsistent")
        values = operator_result.get("values")
        if not isinstance(values, list) or len(values) != len(request.lanes):
            raise OperationNativeDataflowError(f"terminal operator returned the wrong number of {self.operation} lanes")
        results = tuple(
            (lane.node_id, _strict_integer(value, f"remote result for {lane.node_id}"))
            for lane, value in zip(request.lanes, values)
        )
        backend_receipt = operator_result.get("backend_receipt_digest")
        _digest(backend_receipt, "backend_receipt_digest")
        raw_memory_receipts = effect.get("structural_memory_receipts", {})
        if not isinstance(raw_memory_receipts, Mapping):
            raise OperationNativeDataflowError("terminal Structural Memory receipts must be an object")
        expected_bindings = set(structural_references)
        if set(raw_memory_receipts) != expected_bindings:
            raise OperationNativeDataflowError("terminal Structural Memory receipt bindings differ from requested references")
        memory_receipts: list[tuple[str, StructuralMemoryReadReceipt]] = []
        for binding in sorted(expected_bindings):
            payload = raw_memory_receipts[binding]
            if not isinstance(payload, Mapping):
                raise OperationNativeDataflowError(f"terminal Structural Memory receipt {binding!r} is malformed")
            memory_receipt = StructuralMemoryReadReceipt.from_dict(payload)
            _validate_memory_receipt_for_reference(structural_references[binding], memory_receipt)
            memory_receipts.append((binding, memory_receipt))

        receipt_type = {
            "ADD": DataflowAddFrontierReceipt,
            "COMPARE": DataflowCompareFrontierReceipt,
            "MUL": DataflowMultiplyFrontierReceipt,
        }[self.operation]
        return receipt_type(
            request_digest=request.digest,
            results=results,
            host_id=route.target_host.host_id,
            peer_id=route.target_host.peer_id,
            peer_path=route.peer_path,
            route_witness_digest=route.digest,
            forwarding_receipt_digest=hop_receipt.digest,
            operator_effect_digest=effect["result_digest"],
            implementation_fingerprint=route.target_host.implementation_fingerprint,
            backend_receipt_digest=backend_receipt,
            structural_memory_receipts=tuple(memory_receipts),
            execution_claim=None if execution_claim_attestation is None else dict(execution_claim_attestation),
        )


class ComputationalFabricDataflowAddDispatcher(ComputationalFabricDataflowBinaryDispatcher):
    """Dispatch strict integer binary frontiers through the shared binary-operation fabric adapter."""

    def __init__(self, **kwargs: Any) -> None:
        """Mathematics: bind the existing ADD@3 contract to the shared binary dispatcher."""
        super().__init__(operation="ADD", **kwargs)


class ComputationalFabricDataflowCompareDispatcher(ComputationalFabricDataflowBinaryDispatcher):
    """Dispatch sign-COMPARE frontiers through the shared binary-operation fabric adapter."""

    def __init__(self, **kwargs: Any) -> None:
        """Mathematics: bind the sign-COMPARE@1 contract to the shared binary dispatcher."""
        super().__init__(operation="COMPARE", **kwargs)


class ComputationalFabricDataflowMultiplyDispatcher(ComputationalFabricDataflowBinaryDispatcher):
    """Dispatch strict integer MUL frontiers through the shared binary-operation fabric adapter."""

    def __init__(self, **kwargs: Any) -> None:
        """Mathematics: bind the multiply@1 contract to the shared binary dispatcher."""
        super().__init__(operation="MUL", **kwargs)


__all__ = [
    "ComputationalFabricDataflowAddDispatcher",
    "ComputationalFabricDataflowBinaryDispatcher",
    "ComputationalFabricDataflowCompareDispatcher",
    "ComputationalFabricDataflowMultiplyDispatcher",
    "DataflowAddFrontierReceipt",
    "DataflowAddFrontierRequest",
    "DataflowAddLane",
    "DataflowBinaryLane",
    "DataflowCompareFrontierReceipt",
    "DataflowCompareFrontierRequest",
    "DataflowMultiplyFrontierReceipt",
    "DataflowMultiplyFrontierRequest",
    "OperationNativeDataflowError",
    "OperationNativeDataflowReport",
    "dataflow_add_operator_spec",
    "dataflow_compare_operator_spec",
    "dataflow_multiply_operator_spec",
    "execute_dataflow_operation_native",
    "make_cpu_dataflow_add_handler",
    "make_cpu_dataflow_compare_handler",
    "make_cpu_dataflow_multiply_handler",
    "make_egpu_dataflow_add_handler",
    "make_egpu_dataflow_compare_handler",
    "make_egpu_dataflow_multiply_handler",
]
