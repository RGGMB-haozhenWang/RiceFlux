import unittest

import numpy as np
from scipy.stats import t

from scan_statistics import bh, scan_binary


def scalar_ols(reference, alternate, phenotype, groups):
    """Independent dense design fit, without the kernel's sufficient stats."""
    selected = np.zeros(reference.size, dtype=bool)
    informative = []
    for group in set(groups):
        rows = (groups == group) & np.isfinite(phenotype)
        if np.any(rows & reference) and np.any(rows & alternate):
            informative.append(group)
            selected |= rows & (reference | alternate)
    design = np.column_stack([(groups[selected] == g).astype(float) for g in informative]
                             + [alternate[selected].astype(float)])
    y = phenotype[selected]
    coefficients = np.linalg.lstsq(design, y, rcond=None)[0]
    residual = y - design @ coefficients
    df = y.size - design.shape[1]
    se = np.sqrt(residual @ residual / df * np.linalg.inv(design.T @ design)[-1, -1])
    beta = coefficients[-1]
    width = t.ppf(.975, df) * se
    return [alternate[selected].sum(), reference[selected].sum(), len(informative),
            beta, se, beta - width, beta + width, 2 * t.sf(abs(beta / se), df)]


class ScanTests(unittest.TestCase):
    def test_random_missing_data_matches_independent_dense_ols(self):
        rng = np.random.default_rng(634)
        groups = np.repeat(['source_a', 'source_b', 'source_c'], 100)
        calls = rng.choice([-1, 0, 1], size=(300, 7), p=[.2, .4, .4])
        phenotype = rng.normal(size=(300, 4)) + np.repeat([0, 4, -3], 100)[:, None]
        phenotype[rng.random(phenotype.shape) < .25] = np.nan
        calls[groups == 'source_c', 0] = 1  # This stratum must be excluded.
        phenotype[(groups == 'source_b') & (calls[:, 1] == 0), 1] = np.nan
        output = scan_binary(calls == 0, calls == 1, phenotype, groups)
        fields = ['target_n', 'control_n', 'n_groups', 'effect', 'se',
                  'ci_lower', 'ci_upper', 'p_value']
        for variant in range(calls.shape[1]):
            for endpoint in range(phenotype.shape[1]):
                expected = scalar_ols(calls[:, variant] == 0, calls[:, variant] == 1,
                                      phenotype[:, endpoint], groups)
                actual = [output[key][variant, endpoint] for key in fields]
                np.testing.assert_allclose(actual, expected, rtol=1e-10, atol=1e-12)
                self.assertEqual(output['status'][variant, endpoint], 'tested')

    def test_counts_are_pooled_only_across_endpoint_informative_strata(self):
        groups = np.repeat(['a', 'b', 'c', 'unpaired'], 8)
        alternate = np.tile([False] * 4 + [True] * 4, 4)[:, None]
        reference = ~alternate
        alternate[-8:] = True
        reference[-8:] = False
        y = np.arange(32., dtype=float)[:, None]
        output = scan_binary(reference, alternate, y, groups)
        self.assertEqual(output['status'][0, 0], 'tested')
        self.assertEqual(output['target_n'][0, 0], 12)
        self.assertEqual(output['control_n'][0, 0], 12)
        self.assertEqual(output['n_groups'][0, 0], 3)
        y[:4] = np.nan
        output = scan_binary(reference, alternate, y, groups)
        self.assertEqual(output['status'][0, 0], 'low_count')
        self.assertEqual(output['target_n'][0, 0], 8)
        self.assertTrue(np.isnan(output['effect'][0, 0]))

    def test_no_overlap_and_zero_variance(self):
        alternate = np.repeat([False, True], 10)[:, None]
        reference = ~alternate
        y = alternate.astype(float) * 3
        output = scan_binary(reference, alternate, y, np.repeat('a', 20))
        self.assertEqual(output['status'][0, 0], 'zero_residual_variance')
        self.assertAlmostEqual(output['effect'][0, 0], 3)
        self.assertTrue(np.isnan(output['p_value'][0, 0]))
        output = scan_binary(reference, alternate, y, np.repeat(['a', 'b'], 10))
        self.assertEqual(output['status'][0, 0], 'no_within_group_overlap')
        self.assertEqual(output['target_n'][0, 0], 0)
        output = scan_binary(reference, alternate, np.full((20, 1), np.nan), np.repeat('a', 20))
        self.assertEqual(output['status'][0, 0], 'no_within_group_overlap')

    def test_variant_batches_and_source_offsets_do_not_change_results(self):
        rng = np.random.default_rng(77)
        alternate = rng.random((200, 5)) > .5
        reference = ~alternate
        groups = np.repeat(['a', 'b'], 100)
        y = rng.normal(size=(200, 3))
        full = scan_binary(reference, alternate, y, groups)
        shifted = scan_binary(reference, alternate, y + np.repeat([1e6, -1e6], 100)[:, None], groups)
        for key in full:
            pieces = [scan_binary(reference[:, :2], alternate[:, :2], y, groups)[key],
                      scan_binary(reference[:, 2:], alternate[:, 2:], y, groups)[key]]
            np.testing.assert_array_equal(full[key], np.concatenate(pieces, axis=0))
            if full[key].dtype.kind == 'f':
                np.testing.assert_allclose(full[key], shifted[key], atol=1e-9, rtol=1e-8)

    def test_validation_and_empty_axes(self):
        ref = np.zeros((5, 2), dtype=bool)
        alt = ~ref
        y = np.ones((5, 1))
        groups = np.repeat('a', 5)
        for r, a, p, g, minimum in [(alt, alt, y, groups, 10),
                (ref.astype(int), alt, y, groups, 10),
                (ref, alt, y[:2], groups, 10),
                (ref, alt, y * np.inf, groups, 10),
                (ref, alt, y, np.repeat('', 5), 10),
                (ref, alt, y, groups, 0)]:
            with self.subTest(minimum=minimum), self.assertRaises(ValueError):
                scan_binary(r, a, p, g, minimum)
        self.assertEqual(scan_binary(ref[:, :0], alt[:, :0], y, groups)['effect'].shape, (0, 1))
        self.assertEqual(scan_binary(ref, alt, y[:, :0], groups)['effect'].shape, (2, 0))

    def test_bh_preserves_missing_and_includes_all_finite_tests(self):
        p = np.array([[.04, np.nan, .01], [.03, .002, 1.]])
        np.testing.assert_allclose(bh(p), [[.05, np.nan, .025], [.05, .01, 1.]], equal_nan=True)
        np.testing.assert_array_equal(bh(np.full(2, np.nan)), [np.nan, np.nan])
        with self.assertRaises(ValueError):
            bh([1.1])


if __name__ == '__main__':
    unittest.main()
