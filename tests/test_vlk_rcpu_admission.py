"""Tests for the zero-float VL-K (`vlk.core.run@1`) and R-CPU (`rcpu.phase.admit@1`) admission contracts."""

from __future__ import annotations

import unittest

from mailcpu.observation import PhaseObservation
from mailcpu.virtual_layer import VirtualGroundRef
from mailcpu.vlk_rcpu_admission import (
    AdmissionContractError,
    RCPUPhaseSignalInput,
    VLKCoreRequest,
    admit_rcpu_phase_observation,
    admit_vlk_result,
    assert_zero_float,
    domain_separated_digest,
    rcpu_phase_operator_spec,
    vlk_operator_spec,
)

_PIN_A = "a" * 64
_STATE_0 = "1" * 64
_STATE_1 = "2" * 64
_GROUND = VirtualGroundRef(
    origin_digest="0" * 64,
    state_digest="3" * 64,
    coordinate=7,
    frontier_digest="4" * 64,
)


class ZeroFloatBoundaryTests(unittest.TestCase):
    def test_rejects_nested_float_and_bool_as_int(self) -> None:
        with self.assertRaises(AdmissionContractError):
            assert_zero_float({"nested": [1, 2.5]})
        with self.assertRaises(AdmissionContractError):
            VLKCoreRequest(
                operation="advance",
                source_pin_digest=_PIN_A,
                state_digest=_STATE_0,
                delta_t=True,  # type: ignore[arg-type]
                budget_work=10,
                parameters={},
            )

    def test_domain_separated_digest_is_deterministic_and_domain_bound(self) -> None:
        d1 = domain_separated_digest("domain.a", {"x": 1, "y": 2})
        d2 = domain_separated_digest("domain.a", {"y": 2, "x": 1})
        d3 = domain_separated_digest("domain.b", {"x": 1, "y": 2})
        self.assertEqual(d1, d2)
        self.assertNotEqual(d1, d3)
        self.assertEqual(len(d1), 64)


class VLKCoreAdmissionTests(unittest.TestCase):
    def test_operator_spec_is_pure_and_replay_safe(self) -> None:
        spec = vlk_operator_spec()
        self.assertEqual(spec.operator_id, "vlk.core.run")
        self.assertEqual(spec.version, 1)
        self.assertTrue(spec.replay_safe)
        self.assertEqual(spec.substrates, ("cpu",))

    def test_certified_ground_exact_admission(self) -> None:
        req = VLKCoreRequest(
            operation="advance",
            source_pin_digest=_PIN_A,
            state_digest=_STATE_0,
            delta_t=1000,
            budget_work=100,
            parameters={"kernel": "k1.affine", "modulus_bits": 32},
        )
        receipt = admit_vlk_result(
            system_ground=_GROUND,
            request=req,
            realization_mode="ground_exact",
            cost_ground=12,
            cost_ref=1000,
            next_state_digest=_STATE_1,
            oracle_verified=True,
            h1_obstruction=0,
        )
        self.assertEqual(receipt.verdict, "CERTIFIED")
        self.assertIsNone(receipt.refusal_reason)
        self.assertEqual(receipt.next_state_digest, _STATE_1)
        assert_zero_float(receipt.to_dict())

    def test_fail_closed_on_budget_cost_h1_and_unverified_oracle(self) -> None:
        req = VLKCoreRequest(
            operation="commit_fenced",
            source_pin_digest=_PIN_A,
            state_digest=_STATE_0,
            delta_t=10,
            budget_work=50,
            parameters={"epoch": 3},
        )
        over_budget = admit_vlk_result(
            system_ground=_GROUND,
            request=req,
            realization_mode="ground_exact",
            cost_ground=51,
            cost_ref=100,
            next_state_digest=_STATE_1,
            oracle_verified=True,
        )
        self.assertEqual(over_budget.verdict, "REFUSED")
        self.assertEqual(over_budget.refusal_reason, "cost_exceeds_budget")
        self.assertIsNone(over_budget.next_state_digest)

        not_cheaper = admit_vlk_result(
            system_ground=_GROUND,
            request=req,
            realization_mode="ground_exact",
            cost_ground=40,
            cost_ref=40,
            next_state_digest=_STATE_1,
            oracle_verified=True,
        )
        self.assertEqual(not_cheaper.verdict, "REFUSED")
        self.assertEqual(not_cheaper.refusal_reason, "ground_cost_not_strictly_below_ref")

        fallback_ok = admit_vlk_result(
            system_ground=_GROUND,
            request=req,
            realization_mode="conventional_fallback",
            cost_ground=40,
            cost_ref=40,
            next_state_digest=_STATE_1,
            oracle_verified=True,
        )
        self.assertEqual(fallback_ok.verdict, "CERTIFIED")

        sheaf_conflict = admit_vlk_result(
            system_ground=_GROUND,
            request=req,
            realization_mode="ground_exact",
            cost_ground=5,
            cost_ref=40,
            next_state_digest=_STATE_1,
            oracle_verified=True,
            h1_obstruction=1,
        )
        self.assertEqual(sheaf_conflict.verdict, "REFUSED")
        self.assertEqual(sheaf_conflict.refusal_reason, "sheaf_h1_obstruction_nonzero")

        unverified = admit_vlk_result(
            system_ground=_GROUND,
            request=req,
            realization_mode="ground_exact",
            cost_ground=5,
            cost_ref=40,
            next_state_digest=_STATE_1,
            oracle_verified=False,
        )
        self.assertEqual(unverified.verdict, "UNKNOWN")
        self.assertEqual(unverified.refusal_reason, "oracle_not_verified")
        self.assertIsNone(unverified.next_state_digest)


class RCPUPhaseAdmissionTests(unittest.TestCase):
    def test_operator_spec_and_certified_phase_observation(self) -> None:
        spec = rcpu_phase_operator_spec()
        self.assertEqual(spec.operator_id, "rcpu.phase.admit")
        self.assertTrue(spec.replay_safe)
        self.assertIn("sensor", spec.substrates)

        signal = RCPUPhaseSignalInput(
            source="rcpu/acoustic/loopback0",
            logical_time=42,
            signal8_residue=5,  # quadrant 2
            distance_ppm=12_000,
            uncertainty_ppm=8_000,
            qam_radius_ppm=100_000,
            phase_error_ppm=4_500,
            active_chronons=10,  # 10 % 4 == 2
            sector_reads=3,
            trace_length=16,
            period_header=0,
            period_length=4,
            period_stride=1,
            source_pin_digest=_PIN_A,
        )
        receipt = admit_rcpu_phase_observation(system_ground=_GROUND, signal_input=signal)
        self.assertEqual(receipt.verdict, "CERTIFIED")
        self.assertEqual(receipt.margin_ppm, 80_000)
        self.assertEqual(receipt.phase_quadrant, 2)
        self.assertIsInstance(receipt.phase_observation, PhaseObservation)
        assert receipt.phase_observation is not None
        self.assertEqual(receipt.phase_observation.phase_quadrant, 2)
        assert_zero_float(receipt.to_dict())

    def test_refuses_when_qam_uncertainty_crosses_boundary_or_quadrant_mismatches(self) -> None:
        boundary_hit = RCPUPhaseSignalInput(
            source="rcpu/acoustic/loopback0",
            logical_time=43,
            signal8_residue=3,  # quadrant 1
            distance_ppm=60_000,
            uncertainty_ppm=40_000,
            qam_radius_ppm=100_000,  # margin == 0 -> strict open-disk refusal
            phase_error_ppm=15_000,
            active_chronons=5,
            sector_reads=3,
            trace_length=16,
            period_header=0,
            period_length=4,
            period_stride=1,
            source_pin_digest=_PIN_A,
        )
        refused = admit_rcpu_phase_observation(system_ground=_GROUND, signal_input=boundary_hit)
        self.assertEqual(refused.verdict, "REFUSED")
        self.assertEqual(refused.refusal_reason, "qam_uncertainty_ball_crosses_decision_boundary")
        self.assertIsNone(refused.phase_observation)

        mismatch = RCPUPhaseSignalInput(
            source="rcpu/acoustic/loopback0",
            logical_time=44,
            signal8_residue=7,  # quadrant 3
            distance_ppm=10_000,
            uncertainty_ppm=5_000,
            qam_radius_ppm=100_000,
            phase_error_ppm=2_000,
            active_chronons=5,  # 5 % 4 == 1 != 3
            sector_reads=3,
            trace_length=16,
            period_header=0,
            period_length=4,
            period_stride=1,
            source_pin_digest=_PIN_A,
        )
        refused_q = admit_rcpu_phase_observation(system_ground=_GROUND, signal_input=mismatch)
        self.assertEqual(refused_q.verdict, "REFUSED")
        self.assertEqual(refused_q.refusal_reason, "phase_quadrant_mismatch_with_active_chronons")
        self.assertIsNone(refused_q.phase_observation)


if __name__ == "__main__":
    unittest.main()
