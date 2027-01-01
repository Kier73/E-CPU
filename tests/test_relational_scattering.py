"""Tests for exact finite relational-path composition."""
import unittest
from mailcpu.relational_scattering import (
    PathRelation, RelationalRefused, compare_realizers, compose_path,
)

class RelationalScatteringTests(unittest.TestCase):
    def test_composition_matches_direct_stage_execution(self):
        rotate = PathRelation("rotate", tuple(((x << 1) & 7) | (x >> 2) for x in range(8)))
        flip = PathRelation("flip-low-bit", tuple(x ^ 1 for x in range(8)))
        cert = compose_path((rotate, flip))
        self.assertEqual(cert.coverage, "exhaustive_finite_domain")
        for x in range(8):
            self.assertEqual(cert.apply(x), flip.apply(rotate.apply(x)))

    def test_reversible_composition_has_exact_inverse(self):
        a = PathRelation("xor-1", tuple(x ^ 1 for x in range(8)))
        b = PathRelation("xor-6", tuple(x ^ 6 for x in range(8)))
        cert = compose_path((a, b))
        self.assertTrue(cert.reversible)
        for x in range(8):
            self.assertEqual(cert.inverse(cert.apply(x)), x)

    def test_non_bijective_path_refuses_inverse(self):
        collapse = PathRelation("collapse", (0, 0, 1, 1))
        cert = compose_path((collapse,))
        self.assertFalse(cert.reversible)
        with self.assertRaises(RelationalRefused):
            cert.inverse(0)

    def test_different_paths_same_ground_distinct_evidence(self):
        first = PathRelation("first", tuple(x ^ 1 for x in range(8)))
        second = PathRelation("second", tuple(x ^ 2 for x in range(8)))
        direct = PathRelation("direct", tuple(x ^ 3 for x in range(8)))
        a = compose_path((first, second))
        b = compose_path((direct,))
        self.assertTrue(compare_realizers(a, b))
        self.assertEqual(a.ground_digest, b.ground_digest)
        self.assertNotEqual(a.evidence_digest, b.evidence_digest)

    def test_order_of_path_composition_matters(self):
        rotate = PathRelation("rotate", tuple(((x << 1) & 7) | (x >> 2) for x in range(8)))
        flip = PathRelation("flip", tuple(x ^ 1 for x in range(8)))
        self.assertNotEqual(compose_path((rotate, flip)).composite_table,
                            compose_path((flip, rotate)).composite_table)

    def test_mismatched_grounds_refuse(self):
        with self.assertRaises(RelationalRefused):
            compose_path((PathRelation("a", (0, 1, 2, 0)),
                          PathRelation("b", (0, 1, 0))))

    def test_invalid_state_and_table_refuse(self):
        with self.assertRaises(RelationalRefused):
            PathRelation("bad", (0, 4, 1, 2))
        cert = compose_path((PathRelation("id", tuple(range(4))),))
        with self.assertRaises(RelationalRefused):
            cert.apply(4)
        with self.assertRaises(RelationalRefused):
            cert.apply(True)

    def test_duplicate_relation_ids_preserve_stage_order(self):
        identity = PathRelation("identity", tuple(range(4)))
        cert = compose_path((identity, identity))
        self.assertEqual(cert.composite_table, tuple(range(4)))
        self.assertEqual(len(cert.path_ids), 2)

if __name__ == "__main__":
    unittest.main()
