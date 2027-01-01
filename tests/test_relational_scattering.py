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

    def test_composition_is_associative_while_evidence_remains_path_specific(self):
        a = PathRelation("a", (1, 2, 3, 4, 5, 6, 7, 0))
        b = PathRelation("b", tuple(x ^ 3 for x in range(8)))
        c = PathRelation("c", tuple((x + 2) % 8 for x in range(8)))
        left = compose_path((a, b, c))
        ab = compose_path((a, b))
        ab_stage = PathRelation("ab", ab.composite_table)
        right = compose_path((ab_stage, c))
        self.assertEqual(left.composite_table, right.composite_table)
        self.assertEqual(left.ground_digest, right.ground_digest)
        self.assertNotEqual(left.evidence_digest, right.evidence_digest)

    def test_identity_is_left_and_right_unit_for_path_composition(self):
        identity = PathRelation("identity", tuple(range(8)))
        stage = PathRelation("stage", tuple((x * 3 + 1) % 8 for x in range(8)))
        self.assertEqual(compose_path((identity, stage)).composite_table, stage.table)
        self.assertEqual(compose_path((stage, identity)).composite_table, stage.table)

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

class ExactSpectralDecoderTests(unittest.TestCase):
    def test_identity_spectrum_decodes_fixed_points(self):
        from mailcpu.relational_scattering import functional_spectral_moments, decode_cycle_profile
        identity = PathRelation("identity-spectrum", tuple(range(4)))
        moments = functional_spectral_moments(identity)
        self.assertEqual(moments, (4, 4, 4, 4))
        self.assertEqual(decode_cycle_profile(moments), (4, 0, 0, 0))

    def test_single_four_cycle_decodes_exactly(self):
        from mailcpu.relational_scattering import functional_spectral_moments, decode_cycle_profile
        cycle = PathRelation("four-cycle", (1, 2, 3, 0))
        moments = functional_spectral_moments(cycle)
        self.assertEqual(moments, (0, 0, 0, 4))
        self.assertEqual(decode_cycle_profile(moments), (0, 0, 0, 1))

    def test_cycle_decoder_ignores_transient_trees_as_expected(self):
        from mailcpu.relational_scattering import functional_spectral_moments, decode_cycle_profile
        relation = PathRelation("one-fixed-one-two-cycle", (0, 2, 1, 1))
        moments = functional_spectral_moments(relation)
        self.assertEqual(moments, (1, 3, 1, 3))
        self.assertEqual(decode_cycle_profile(moments), (1, 1, 0, 0))

    def test_spectrum_is_invariant_under_state_relabeling(self):
        from mailcpu.relational_scattering import functional_spectral_moments
        table = (1, 2, 1, 3)
        original = PathRelation("original", table)
        permutation = (2, 0, 3, 1)
        inverse = tuple(permutation.index(i) for i in range(4))
        conjugate = tuple(permutation[table[inverse[x]]] for x in range(4))
        relabeled = PathRelation("relabeled", conjugate)
        self.assertEqual(functional_spectral_moments(original),
                         functional_spectral_moments(relabeled))

    def test_invalid_moment_sequences_refuse(self):
        from mailcpu.relational_scattering import decode_cycle_profile
        for moments in ((0, 1), (-1, 0), (True, 1), ()):
            with self.assertRaises(RelationalRefused):
                decode_cycle_profile(moments)


if __name__ == "__main__":
    unittest.main()
