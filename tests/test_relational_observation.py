"""Tests for exact relational observation joins."""
import unittest

import mailcpu
from mailcpu.relational_observation import (
    FiniteObservation,
    ObservationRefused,
    distinguishability_gain,
    join_observations,
    observation_synergy,
    minimal_distinguishing_family,
)


class RelationalObservationTests(unittest.TestCase):
    def test_shared_manifest_round_trip_and_digest_tampering_refusal(self):
        observer = FiniteObservation("shared-observer", ("north", "south", None, "north"))
        manifest = observer.to_manifest()
        restored = FiniteObservation.from_manifest(manifest)
        self.assertEqual(restored, observer)
        self.assertEqual(restored.digest, observer.digest)
        self.assertEqual(observer.digest, "09408e9d2e5f1f7c9c3b225cc306cb4303897b8637590402d9f1379a0b0229eb")
        tampered = dict(manifest)
        tampered["labels"] = ["north", "north", None, "north"]
        with self.assertRaises(ObservationRefused):
            FiniteObservation.from_manifest(tampered)

    def test_public_package_exports_match_module_api(self):
        self.assertIs(mailcpu.FiniteObservation, FiniteObservation)
        self.assertIs(mailcpu.join_observations, join_observations)
        self.assertIs(mailcpu.minimal_distinguishing_family, minimal_distinguishing_family)

    def test_two_incomplete_observers_jointly_identify_every_state(self):
        # Each observer sees only one bit; together the pair is a 2-bit address.
        a = FiniteObservation("observer-a", ("0", "0", "1", "1"))
        b = FiniteObservation("observer-b", ("0", "1", "0", "1"))
        self.assertFalse(a.injective)
        self.assertFalse(b.injective)
        joint = join_observations(a, b)
        self.assertTrue(joint.injective)
        self.assertTrue(observation_synergy(a, b))
        self.assertEqual(joint.class_count, 4)
        self.assertEqual(joint.class_sizes, (1, 1, 1, 1))
        self.assertEqual(distinguishability_gain(a, b), 2)

    def test_join_is_commutative_as_a_partition(self):
        a = FiniteObservation("a", ("x", "x", "y", "y"))
        b = FiniteObservation("b", (0, 1, 0, 1))
        ab = join_observations(a, b)
        ba = join_observations(b, a)
        self.assertEqual(ab.class_sizes, ba.class_sizes)
        self.assertEqual(ab.class_count, ba.class_count)
        self.assertNotEqual(ab.partition_digest, ba.partition_digest)

    def test_join_never_merges_distinctions(self):
        a = FiniteObservation("a", ("x", "x", "y", "y"))
        b = FiniteObservation("b", ("u", "v", "u", "v"))
        joint = join_observations(a, b)
        for left in range(4):
            for right in range(4):
                if a.distinguishes(left, right):
                    self.assertTrue(joint.distinguishes(left, right))
                if b.distinguishes(left, right):
                    self.assertTrue(joint.distinguishes(left, right))

    def test_missing_symbol_is_explicit_not_wildcard(self):
        a = FiniteObservation("a", ("x", None, "y", None))
        b = FiniteObservation("b", (0, 1, 0, 2))
        joint = join_observations(a, b)
        self.assertEqual(joint.class_count, 4)

    def test_no_synergy_when_one_observer_already_identifies_states(self):
        a = FiniteObservation("complete", (0, 1, 2, 3))
        b = FiniteObservation("partial", (0, 0, 1, 1))
        self.assertFalse(observation_synergy(a, b))
        self.assertEqual(distinguishability_gain(a, b), 0)

    def test_mismatched_grounds_and_duplicate_ids_refuse(self):
        a = FiniteObservation("a", (0, 1, 0, 1))
        b = FiniteObservation("b", (0, 1))
        with self.assertRaises(ObservationRefused):
            join_observations(a, b)
        with self.assertRaises(ObservationRefused):
            join_observations(a, FiniteObservation("a", (1, 0, 1, 0)))


    def test_minimal_family_search_finds_smallest_joint_observer_set(self):
        a = FiniteObservation("a", ("0", "0", "1", "1"))
        b = FiniteObservation("b", ("0", "1", "0", "1"))
        redundant = FiniteObservation("redundant", ("x", "x", "x", "x"))
        plan = minimal_distinguishing_family(a, b, redundant)
        self.assertIsNotNone(plan)
        self.assertEqual(plan.selected_ids, ("a", "b"))
        self.assertEqual(plan.candidate_ids, ("a", "b", "redundant"))
        self.assertEqual(plan.candidate_digests, (a.digest, b.digest, redundant.digest))
        self.assertEqual(plan.pair_count, 6)
        self.assertGreaterEqual(plan.combinations_examined, 3)

    def test_minimal_family_search_reports_no_cover(self):
        a = FiniteObservation("a", ("x", "x", "y", "y"))
        b = FiniteObservation("b", ("u", "u", "v", "v"))
        self.assertIsNone(minimal_distinguishing_family(a, b))

    def test_minimal_family_search_refuses_budget_exhaustion(self):
        a = FiniteObservation("a", ("0", "0", "1", "1"))
        b = FiniteObservation("b", ("0", "1", "0", "1"))
        with self.assertRaises(ObservationRefused):
            minimal_distinguishing_family(a, b, combination_budget=1)

    def test_invalid_labels_and_indices_refuse(self):
        with self.assertRaises(ObservationRefused):
            FiniteObservation("bad", (0, [], 1))
        with self.assertRaises(ObservationRefused):
            FiniteObservation("surrogate", (chr(0xD800), "x"))
        observer = FiniteObservation("ok", ("x", "y"))
        with self.assertRaises(ObservationRefused):
            observer.distinguishes(True, 1)


if __name__ == "__main__":
    unittest.main()
