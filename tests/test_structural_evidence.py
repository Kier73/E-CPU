import unittest

from mailcpu.recurrence_observer import infer_recurrence_window
from mailcpu.structural_evidence import qualify_recurrence_with_constraints


class StructuralEvidenceTests(unittest.TestCase):
    def test_verified_recurrence_and_consistent_constraints_stay_window_scoped(self):
        window = infer_recurrence_window([0, 1, 1, 2, 3, 5, 8, 13, 21, 34])
        self.assertEqual(window.verdict, "WINDOW_VERIFIED")
        report = qualify_recurrence_with_constraints(window, [[1, 0], [0, 1]], [2, 3])
        self.assertEqual(report["admission_status"], "WINDOW_VERIFIED_ONLY")
        self.assertTrue(report["constraint_consistent"])
        self.assertIn("no future-state", report["scope"])

    def test_global_constraint_conflict_blocks_composition(self):
        window = infer_recurrence_window([0, 1, 1, 2, 3, 5, 8, 13, 21, 34])
        report = qualify_recurrence_with_constraints(
            window, [[1, 0], [0, 1], [1, 1]], [0, 0, 1]
        )
        self.assertEqual(report["admission_status"], "BLOCKED_INCONSISTENT")
        self.assertFalse(report["constraint_consistent"])

    def test_unresolved_recurrence_is_not_promoted_by_consistency(self):
        window = infer_recurrence_window([1, 2, 4])
        report = qualify_recurrence_with_constraints(window, [[1]], [1])
        self.assertEqual(report["admission_status"], "UNRESOLVED")

    def test_invalid_recurrence_contract_rejected(self):
        with self.assertRaises(ValueError):
            qualify_recurrence_with_constraints(object(), [[1]], [1])


if __name__ == "__main__":
    unittest.main()
