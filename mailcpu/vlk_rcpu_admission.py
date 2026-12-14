"""Mathematics: Receiver-admitted zero-float contracts for `vlk.core.run@1` and R-CPU `PhaseObservation`.

This module binds VL-K's kernel intention/realization ABI (`admit`, `observe`,
`advance`, `commit_fenced`) and R-CPU's uncertainty-gated Signal8 observations
to E-CPU's `VirtualLayer` operator contract and `PhaseObservation` record,
preserving The Virtual Layer's canonical zero-float boundary (`contains_float
== False`), domain-separated SHA-256 digests, and fail-closed Kleene K3
admission semantics.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Mapping

from .observation import PhaseObservation
from .virtual_layer import OperatorSpec, VirtualGroundRef

VLK_OPERATOR_ID = "vlk.core.run"
VLK_OPERATOR_VERSION = 1
VLK_REQUEST_SCHEMA = "mailcpu.vlk-core-run.request.v1"
VLK_RECEIPT_SCHEMA = "mailcpu.vlk-core-run.receipt.v1"
VLK_OPERATIONS = frozenset({"admit", "observe", "advance", "commit_fenced"})
VLK_REALIZATION_MODES = frozenset({"ground_exact", "conventional_fallback"})
VLK_CAPSULE_SCHEMA = "vl.key-state-capsule.v1"

RCPU_PHASE_OPERATOR_ID = "rcpu.phase.admit"
RCPU_PHASE_OPERATOR_VERSION = 1
RCPU_PHASE_REQUEST_SCHEMA = "mailcpu.rcpu-phase-observation.request.v1"
RCPU_PHASE_RECEIPT_SCHEMA = "mailcpu.rcpu-phase-observation.receipt.v1"
SIGNAL8_ODD_RESIDUES = frozenset({1, 3, 5, 7})

KLEENE_VERDICTS = frozenset({"CERTIFIED", "REFUSED", "UNKNOWN"})


class AdmissionContractError(ValueError):
    """Mathematics: A VL-K or R-CPU admission payload violates a structural or zero-float invariant."""


def assert_zero_float(value: Any, label: str = "value") -> None:
    """Mathematics: Enforce `contains_float(value) == False` over the finite JSON-integer algebra."""
    if isinstance(value, float):
        raise AdmissionContractError(f"{label} violates zero-float boundary (found float)")
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise AdmissionContractError(f"{label} object keys must be strings")
            assert_zero_float(item, f"{label}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            assert_zero_float(item, f"{label}[{index}]")
        return
    raise AdmissionContractError(f"{label} contains unsupported type {type(value).__name__}")


def canonical_json_bytes(value: Any, label: str = "value") -> bytes:
    """Mathematics: Encode a zero-float value canonically as UTF-8 JSON with sorted keys and no whitespace."""
    assert_zero_float(value, label)
    try:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise AdmissionContractError(f"{label} cannot be canonically encoded") from exc


def domain_separated_digest(domain: str, payload: Mapping[str, Any]) -> str:
    """Mathematics: Compute `nu = SHA256(domain || 0x00 || canon(payload))` over zero-float JSON."""
    if not isinstance(domain, str) or not domain or "\x00" in domain:
        raise AdmissionContractError("domain must be a non-empty string without NUL")
    if not isinstance(payload, Mapping):
        raise AdmissionContractError("payload must be a mapping")
    body = canonical_json_bytes(payload, domain)
    return hashlib.sha256(domain.encode("utf-8") + b"\x00" + body).hexdigest()


def _require_sha256(value: Any, label: str) -> str:
    """Mathematics: Validate a 64-character lowercase hexadecimal SHA-256 digest."""
    if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        raise AdmissionContractError(f"{label} must be a lowercase 64-hex SHA-256 digest")
    return value


def _require_int(value: Any, label: str, *, minimum: int | None = None) -> int:
    """Mathematics: Require exact integer `value in Z` (rejecting `bool` and `float`) with optional lower bound."""
    if type(value) is not int:
        raise AdmissionContractError(f"{label} must be an exact int")
    if minimum is not None and value < minimum:
        raise AdmissionContractError(f"{label} must be >= {minimum}")
    return value


def _require_nonempty_str(value: Any, label: str) -> str:
    """Mathematics: Require `value in Sigma^+` without NUL or whitespace-only content."""
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise AdmissionContractError(f"{label} must be a non-empty string without NUL")
    return value


def vlk_operator_spec() -> OperatorSpec:
    """Mathematics: Return the declarative pure `OperatorSpec` for `vlk.core.run@1` on E-CPU VirtualLayer."""
    return OperatorSpec(
        operator_id=VLK_OPERATOR_ID,
        version=VLK_OPERATOR_VERSION,
        description="Pure receiver-admitted VL-K kernel intention/realization operator (admit/observe/advance/commit_fenced).",
        input_kind="object",
        output_kind="object",
        substrates=("cpu",),
        required_rights=frozenset({"compute"}),
        base_energy=1,
        energy_per_byte=1,
        max_input_bytes=65_536,
        max_output_bytes=65_536,
        deterministic=True,
        effect_mode="pure",
        structural_memory_access="read",
    )


def rcpu_phase_operator_spec() -> OperatorSpec:
    """Mathematics: Return the declarative pure `OperatorSpec` for `rcpu.phase.admit@1` on E-CPU VirtualLayer."""
    return OperatorSpec(
        operator_id=RCPU_PHASE_OPERATOR_ID,
        version=RCPU_PHASE_OPERATOR_VERSION,
        description="Pure receiver-admitted R-CPU Signal8 QAM refusal gate to E-CPU PhaseObservation bridge.",
        input_kind="object",
        output_kind="object",
        substrates=("sensor", "cpu"),
        required_rights=frozenset({"compute"}),
        base_energy=1,
        energy_per_byte=1,
        max_input_bytes=16_384,
        max_output_bytes=16_384,
        deterministic=True,
        effect_mode="pure",
        structural_memory_access="read",
    )


@dataclass(frozen=True)
class VLKCoreRequest:
    """Mathematics: Zero-float request `I = (op, pin, state_digest, delta_t, budget, params)` for `vlk.core.run@1`."""

    operation: str
    source_pin_digest: str
    state_digest: str
    delta_t: int
    budget_work: int
    parameters: Mapping[str, Any]
    capsule_schema: str = VLK_CAPSULE_SCHEMA
    schema: str = VLK_REQUEST_SCHEMA

    def __post_init__(self) -> None:
        """Mathematics: Enforce VL-K operation membership, SHA-256 pins, integer bounds, and zero-float parameters."""
        if self.schema != VLK_REQUEST_SCHEMA:
            raise AdmissionContractError(f"schema must be {VLK_REQUEST_SCHEMA}")
        if self.operation not in VLK_OPERATIONS:
            raise AdmissionContractError(f"unsupported VL-K operation: {self.operation}")
        _require_sha256(self.source_pin_digest, "source_pin_digest")
        _require_sha256(self.state_digest, "state_digest")
        _require_int(self.delta_t, "delta_t", minimum=0)
        _require_int(self.budget_work, "budget_work", minimum=1)
        _require_nonempty_str(self.capsule_schema, "capsule_schema")
        if not isinstance(self.parameters, Mapping):
            raise AdmissionContractError("parameters must be a mapping")
        assert_zero_float(self.parameters, "parameters")

    def to_dict(self) -> dict[str, Any]:
        """Mathematics: Project `VLKCoreRequest` to its canonical zero-float JSON object."""
        return {
            "schema": self.schema,
            "operation": self.operation,
            "source_pin_digest": self.source_pin_digest,
            "state_digest": self.state_digest,
            "delta_t": self.delta_t,
            "budget_work": self.budget_work,
            "capsule_schema": self.capsule_schema,
            "parameters": dict(self.parameters),
        }

    @property
    def request_digest(self) -> str:
        """Mathematics: Compute domain-separated SHA-256 identity of this VL-K request."""
        return domain_separated_digest(VLK_REQUEST_SCHEMA, self.to_dict())


@dataclass(frozen=True)
class VLKCoreReceipt:
    """Mathematics: Receiver-verified zero-float admission receipt for one `vlk.core.run@1` transition."""

    schema: str
    operator_id: str
    operator_version: int
    system_ground: VirtualGroundRef
    request_digest: str
    source_pin_digest: str
    operation: str
    realization_mode: str
    verdict: str
    refusal_reason: str | None
    cost_ground: int
    cost_ref: int
    h1_obstruction: int
    oracle_verified: bool
    next_state_digest: str | None
    capsule_schema: str
    receipt_digest: str

    def to_dict(self) -> dict[str, Any]:
        """Mathematics: Project `VLKCoreReceipt` to a canonical zero-float JSON object."""
        return {
            "schema": self.schema,
            "operator_id": self.operator_id,
            "operator_version": self.operator_version,
            "system_ground": self.system_ground.to_dict(),
            "request_digest": self.request_digest,
            "source_pin_digest": self.source_pin_digest,
            "operation": self.operation,
            "realization_mode": self.realization_mode,
            "verdict": self.verdict,
            "refusal_reason": self.refusal_reason,
            "cost_ground": self.cost_ground,
            "cost_ref": self.cost_ref,
            "h1_obstruction": self.h1_obstruction,
            "oracle_verified": self.oracle_verified,
            "next_state_digest": self.next_state_digest,
            "capsule_schema": self.capsule_schema,
            "receipt_digest": self.receipt_digest,
        }


def admit_vlk_result(
    *,
    system_ground: VirtualGroundRef,
    request: VLKCoreRequest,
    realization_mode: str,
    cost_ground: int,
    cost_ref: int,
    next_state_digest: str | None,
    oracle_verified: bool,
    h1_obstruction: int = 0,
    proposed_verdict: str = "CERTIFIED",
) -> VLKCoreReceipt:
    """Mathematics: Fail-closed VL-K C0.8 admission gate checking `Cost(G) <= B`, `Cost(G) < Cost_ref` (for ground_exact), `H^1 == 0`, and oracle verification."""
    if not isinstance(system_ground, VirtualGroundRef):
        raise AdmissionContractError("system_ground must be a VirtualGroundRef")
    if not isinstance(request, VLKCoreRequest):
        raise AdmissionContractError("request must be a VLKCoreRequest")
    if realization_mode not in VLK_REALIZATION_MODES:
        raise AdmissionContractError(f"unsupported realization_mode: {realization_mode}")
    if proposed_verdict not in KLEENE_VERDICTS:
        raise AdmissionContractError(f"unsupported verdict: {proposed_verdict}")
    if not isinstance(oracle_verified, bool):
        raise AdmissionContractError("oracle_verified must be bool")
    _require_int(cost_ground, "cost_ground", minimum=0)
    _require_int(cost_ref, "cost_ref", minimum=0)
    _require_int(h1_obstruction, "h1_obstruction", minimum=0)
    if next_state_digest is not None:
        _require_sha256(next_state_digest, "next_state_digest")

    verdict = proposed_verdict
    refusal_reason: str | None = None
    accepted_next_state = next_state_digest

    if proposed_verdict != "CERTIFIED":
        refusal_reason = f"proposed_verdict={proposed_verdict}"
        accepted_next_state = None
    elif cost_ground > request.budget_work:
        verdict = "REFUSED"
        refusal_reason = "cost_exceeds_budget"
        accepted_next_state = None
    elif realization_mode == "ground_exact" and cost_ground >= cost_ref:
        verdict = "REFUSED"
        refusal_reason = "ground_cost_not_strictly_below_ref"
        accepted_next_state = None
    elif h1_obstruction != 0:
        verdict = "REFUSED"
        refusal_reason = "sheaf_h1_obstruction_nonzero"
        accepted_next_state = None
    elif not oracle_verified:
        verdict = "UNKNOWN"
        refusal_reason = "oracle_not_verified"
        accepted_next_state = None
    elif next_state_digest is None:
        verdict = "REFUSED"
        refusal_reason = "missing_next_state_digest"
        accepted_next_state = None

    body: dict[str, Any] = {
        "schema": VLK_RECEIPT_SCHEMA,
        "operator_id": VLK_OPERATOR_ID,
        "operator_version": VLK_OPERATOR_VERSION,
        "system_ground": system_ground.to_dict(),
        "request_digest": request.request_digest,
        "source_pin_digest": request.source_pin_digest,
        "operation": request.operation,
        "realization_mode": realization_mode,
        "verdict": verdict,
        "refusal_reason": refusal_reason,
        "cost_ground": cost_ground,
        "cost_ref": cost_ref,
        "h1_obstruction": h1_obstruction,
        "oracle_verified": oracle_verified,
        "next_state_digest": accepted_next_state,
        "capsule_schema": request.capsule_schema,
    }
    digest = domain_separated_digest(VLK_RECEIPT_SCHEMA, body)
    return VLKCoreReceipt(
        schema=VLK_RECEIPT_SCHEMA,
        operator_id=VLK_OPERATOR_ID,
        operator_version=VLK_OPERATOR_VERSION,
        system_ground=system_ground,
        request_digest=request.request_digest,
        source_pin_digest=request.source_pin_digest,
        operation=request.operation,
        realization_mode=realization_mode,
        verdict=verdict,
        refusal_reason=refusal_reason,
        cost_ground=cost_ground,
        cost_ref=cost_ref,
        h1_obstruction=h1_obstruction,
        oracle_verified=oracle_verified,
        next_state_digest=accepted_next_state,
        capsule_schema=request.capsule_schema,
        receipt_digest=digest,
    )


@dataclass(frozen=True)
class RCPUPhaseSignalInput:
    """Mathematics: Zero-float R-CPU Signal8 / QAMRefusalGate observation input for `rcpu.phase.admit@1`."""

    source: str
    logical_time: int
    signal8_residue: int
    distance_ppm: int
    uncertainty_ppm: int
    qam_radius_ppm: int
    phase_error_ppm: int
    active_chronons: int
    sector_reads: int
    trace_length: int
    period_header: int
    period_length: int
    period_stride: int
    source_pin_digest: str
    schema: str = RCPU_PHASE_REQUEST_SCHEMA

    def __post_init__(self) -> None:
        """Mathematics: Enforce exact integer Signal8 residue in `{1,3,5,7}` and non-negative ppm bounds."""
        if self.schema != RCPU_PHASE_REQUEST_SCHEMA:
            raise AdmissionContractError(f"schema must be {RCPU_PHASE_REQUEST_SCHEMA}")
        _require_nonempty_str(self.source, "source")
        _require_int(self.logical_time, "logical_time", minimum=0)
        _require_int(self.signal8_residue, "signal8_residue", minimum=1)
        if self.signal8_residue not in SIGNAL8_ODD_RESIDUES:
            raise AdmissionContractError("signal8_residue must be an odd residue in {1, 3, 5, 7}")
        _require_int(self.distance_ppm, "distance_ppm", minimum=0)
        _require_int(self.uncertainty_ppm, "uncertainty_ppm", minimum=0)
        _require_int(self.qam_radius_ppm, "qam_radius_ppm", minimum=1)
        _require_int(self.phase_error_ppm, "phase_error_ppm", minimum=0)
        _require_int(self.active_chronons, "active_chronons", minimum=0)
        _require_int(self.sector_reads, "sector_reads", minimum=0)
        _require_int(self.trace_length, "trace_length", minimum=0)
        _require_int(self.period_header, "period_header", minimum=0)
        _require_int(self.period_length, "period_length", minimum=1)
        _require_int(self.period_stride, "period_stride")
        _require_sha256(self.source_pin_digest, "source_pin_digest")

    def to_dict(self) -> dict[str, Any]:
        """Mathematics: Project `RCPUPhaseSignalInput` to its canonical zero-float JSON object."""
        return {
            "schema": self.schema,
            "source": self.source,
            "logical_time": self.logical_time,
            "signal8_residue": self.signal8_residue,
            "distance_ppm": self.distance_ppm,
            "uncertainty_ppm": self.uncertainty_ppm,
            "qam_radius_ppm": self.qam_radius_ppm,
            "phase_error_ppm": self.phase_error_ppm,
            "active_chronons": self.active_chronons,
            "sector_reads": self.sector_reads,
            "trace_length": self.trace_length,
            "period_header": self.period_header,
            "period_length": self.period_length,
            "period_stride": self.period_stride,
            "source_pin_digest": self.source_pin_digest,
        }

    @property
    def request_digest(self) -> str:
        """Mathematics: Compute domain-separated SHA-256 identity of this R-CPU observation input."""
        return domain_separated_digest(RCPU_PHASE_REQUEST_SCHEMA, self.to_dict())


@dataclass(frozen=True)
class RCPUPhaseAdmissionReceipt:
    """Mathematics: Receiver-admitted zero-float receipt bridging R-CPU Signal8 to E-CPU `PhaseObservation`."""

    schema: str
    operator_id: str
    operator_version: int
    system_ground: VirtualGroundRef
    request_digest: str
    source_pin_digest: str
    verdict: str
    refusal_reason: str | None
    margin_ppm: int
    phase_quadrant: int
    phase_observation: PhaseObservation | None
    receipt_digest: str

    def to_dict(self) -> dict[str, Any]:
        """Mathematics: Project `RCPUPhaseAdmissionReceipt` to its canonical zero-float JSON object."""
        return {
            "schema": self.schema,
            "operator_id": self.operator_id,
            "operator_version": self.operator_version,
            "system_ground": self.system_ground.to_dict(),
            "request_digest": self.request_digest,
            "source_pin_digest": self.source_pin_digest,
            "verdict": self.verdict,
            "refusal_reason": self.refusal_reason,
            "margin_ppm": self.margin_ppm,
            "phase_quadrant": self.phase_quadrant,
            "phase_observation_payload": (
                list(self.phase_observation.to_payload())
                if self.phase_observation is not None
                else None
            ),
            "receipt_digest": self.receipt_digest,
        }


def admit_rcpu_phase_observation(
    *,
    system_ground: VirtualGroundRef,
    signal_input: RCPUPhaseSignalInput,
) -> RCPUPhaseAdmissionReceipt:
    """Mathematics: Admit R-CPU Signal8 iff `distance_ppm + uncertainty_ppm < qam_radius_ppm` and `(r-1)/2 == active_chronons mod 4`."""
    if not isinstance(system_ground, VirtualGroundRef):
        raise AdmissionContractError("system_ground must be a VirtualGroundRef")
    if not isinstance(signal_input, RCPUPhaseSignalInput):
        raise AdmissionContractError("signal_input must be an RCPUPhaseSignalInput")

    margin_ppm = signal_input.qam_radius_ppm - (signal_input.distance_ppm + signal_input.uncertainty_ppm)
    quadrant = (signal_input.signal8_residue - 1) // 2

    verdict = "CERTIFIED"
    refusal_reason: str | None = None
    observation: PhaseObservation | None = None

    if margin_ppm <= 0:
        verdict = "REFUSED"
        refusal_reason = "qam_uncertainty_ball_crosses_decision_boundary"
    elif quadrant != signal_input.active_chronons % 4:
        verdict = "REFUSED"
        refusal_reason = "phase_quadrant_mismatch_with_active_chronons"
    else:
        observation = PhaseObservation(
            source=signal_input.source,
            logical_time=signal_input.logical_time,
            active_chronons=signal_input.active_chronons,
            sector_reads=signal_input.sector_reads,
            trace_length=signal_input.trace_length,
            phase_quadrant=quadrant,
            period_header=signal_input.period_header,
            period_length=signal_input.period_length,
            period_stride=signal_input.period_stride,
        )

    body: dict[str, Any] = {
        "schema": RCPU_PHASE_RECEIPT_SCHEMA,
        "operator_id": RCPU_PHASE_OPERATOR_ID,
        "operator_version": RCPU_PHASE_OPERATOR_VERSION,
        "system_ground": system_ground.to_dict(),
        "request_digest": signal_input.request_digest,
        "source_pin_digest": signal_input.source_pin_digest,
        "verdict": verdict,
        "refusal_reason": refusal_reason,
        "margin_ppm": margin_ppm,
        "phase_quadrant": quadrant,
        "phase_observation_payload": (
            list(observation.to_payload()) if observation is not None else None
        ),
    }
    digest = domain_separated_digest(RCPU_PHASE_RECEIPT_SCHEMA, body)
    return RCPUPhaseAdmissionReceipt(
        schema=RCPU_PHASE_RECEIPT_SCHEMA,
        operator_id=RCPU_PHASE_OPERATOR_ID,
        operator_version=RCPU_PHASE_OPERATOR_VERSION,
        system_ground=system_ground,
        request_digest=signal_input.request_digest,
        source_pin_digest=signal_input.source_pin_digest,
        verdict=verdict,
        refusal_reason=refusal_reason,
        margin_ppm=margin_ppm,
        phase_quadrant=quadrant,
        phase_observation=observation,
        receipt_digest=digest,
    )
