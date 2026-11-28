#!/usr/bin/env python3
"""Tests for scripts/prereg_enrichment_stats.py.

The reference values in this file are fixed before any analysis data
exist, and none of them comes from running the implementation under
test: the small cases are computed by hand or by exact enumeration, and
the larger ones were cross-checked once at authoring time against
independent, widely-audited implementations -- SciPy 1.16
(scipy.stats.hypergeom, scipy.special.polygamma) and statsmodels 0.14
(GLM Poisson IRLS, discrete NegativeBinomial joint ML, fdrcorrection) --
and then hard-coded here, so the suite stays standard-library-only and
fails if the implementation drifts.

Run them with:

    python3 -m unittest discover -s tests
"""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir, "scripts"))

import prereg_enrichment_stats as pes


def _t5_fixture():
    """A 6-family x 4-taxon count fixture with a real taxon effect.

    Counts are round(base[family] * mult[taxon]); the cross-checked
    reference values below were computed from this exact table.
    """
    fams = ["CaV", "ENaC", "HCN", "K2P", "KCNQ", "Kv"]
    taxa = ["aplysia", "celegans", "drosophila", "human"]
    base = {"CaV": 12, "ENaC": 6, "HCN": 4, "K2P": 9, "KCNQ": 5, "Kv": 22}
    mult = {"aplysia": 1.0, "celegans": 0.6, "drosophila": 0.8, "human": 2.2}
    counts, families, taxon = [], [], []
    for f in fams:
        for t in taxa:
            counts.append(round(base[f] * mult[t]))
            families.append(f)
            taxon.append(t)
    return counts, families, taxon


def _t5_overdispersed_fixture():
    """A fixture whose Pearson phi is far above the section 5.2 threshold.

    Drawn once at authoring time from a gamma-Poisson mixture (seeded);
    the draw is fixed here as literal counts so the test is deterministic
    and standard-library-only.
    """
    counts = [45, 14, 47, 94, 32, 24, 13, 21, 11, 13, 10, 6,
              13, 9, 8, 21, 13, 6, 18, 8, 219, 3, 79, 19]
    fams = ["CaV", "ENaC", "HCN", "K2P", "KCNQ", "Kv"]
    taxa = ["aplysia", "celegans", "drosophila", "human"]
    families = [f for f in fams for _ in taxa]
    taxon = [t for _ in fams for t in taxa]
    return counts, families, taxon


class SpecialFunctionsTest(unittest.TestCase):
    """digamma and trigamma, the machinery of the NB dispersion solve."""

    def test_digamma_known_values(self):
        gamma = 0.5772156649015329  # Euler-Mascheroni constant.
        self.assertAlmostEqual(pes.digamma(1.0), -gamma, places=10)
        self.assertAlmostEqual(pes.digamma(0.5), -gamma - 2 * math.log(2), places=10)

    def test_trigamma_known_values(self):
        self.assertAlmostEqual(pes.trigamma(1.0), math.pi**2 / 6, places=10)
        self.assertAlmostEqual(pes.trigamma(0.5), math.pi**2 / 2, places=10)

    def test_recurrence_identities(self):
        for x in (0.3, 1.7, 6.2):
            self.assertAlmostEqual(pes.digamma(x + 1), pes.digamma(x) + 1 / x, places=10)
            self.assertAlmostEqual(
                pes.trigamma(x + 1), pes.trigamma(x) - 1 / x**2, places=10
            )

    def test_cross_checked_values(self):
        # Cross-checked once against scipy.special.polygamma at authoring.
        self.assertAlmostEqual(pes.digamma(2.7), 0.7967831689940836, places=10)
        self.assertAlmostEqual(pes.trigamma(2.7), 0.44721206891496434, places=10)

    def test_rejects_nonpositive(self):
        for bad in (0.0, -1.0):
            with self.assertRaises(ValueError):
                pes.digamma(bad)
            with self.assertRaises(ValueError):
                pes.trigamma(bad)


class BenjaminiHochbergTest(unittest.TestCase):
    """The section 5.4 within-family adjustment."""

    def test_cross_checked_family(self):
        # Cross-checked once against statsmodels fdrcorrection at authoring.
        p = [0.001, 0.008, 0.039, 0.041, 0.042, 0.06, 0.074, 0.074, 0.205, 0.212]
        q = pes.benjamini_hochberg(p)
        expected = [0.01, 0.04, 0.084, 0.084, 0.084, 0.0925, 0.0925, 0.0925, 0.212, 0.212]
        for got, want in zip(q, expected):
            self.assertAlmostEqual(got, want, places=12)

    def test_q_dominates_p_and_preserves_order(self):
        p = [0.2, 0.001, 0.05, 0.9]
        q = pes.benjamini_hochberg(p)
        for pi, qi in zip(p, q):
            self.assertGreaterEqual(qi, pi)
        self.assertEqual(q[1], min(q))

    def test_edge_cases(self):
        self.assertEqual(pes.benjamini_hochberg([0.05]), [0.05])
        self.assertEqual(pes.benjamini_hochberg([1.0, 1.0, 1.0]), [1.0, 1.0, 1.0])
        self.assertEqual(pes.benjamini_hochberg([]), [])


class PoissonGlmTest(unittest.TestCase):
    """The T5 count model fit."""

    def test_coefficients_deviance_phi(self):
        # Cross-checked once against statsmodels GLM (Poisson) at authoring.
        counts, families, taxon = _t5_fixture()
        fit = pes.fit_poisson_glm(counts, families, taxon)
        self.assertEqual(fit.model, "poisson")
        self.assertAlmostEqual(fit.coefficients["(Intercept)"], 2.4842798869971916, places=9)
        self.assertAlmostEqual(fit.coefficients["taxon:human"], 0.7837440759121712, places=9)
        self.assertAlmostEqual(fit.standard_errors["taxon:human"], 0.15847837410314478, places=6)
        self.assertAlmostEqual(fit.deviance, 0.17746687664477953, places=9)
        self.assertAlmostEqual(fit.pearson_phi, 0.011823027756370959, places=9)
        self.assertEqual(fit.df_resid, 24 - 9)
        self.assertIsNone(fit.theta)

    def test_fitted_marginals_reproduce_observed(self):
        # Score-equation property of the Poisson GLM with factors: the
        # fitted family and taxon margins equal the observed ones.
        counts, families, taxon = _t5_fixture()
        fit = pes.fit_poisson_glm(counts, families, taxon)
        names = list(fit.coefficients)
        beta = [fit.coefficients[n] for n in names]
        x_rows, _, _, _ = pes._design_matrix(families, taxon)
        mu = [math.exp(sum(b * x for b, x in zip(beta, row))) for row in x_rows]
        for levels, idx in ((set(families), families), (set(taxon), taxon)):
            for level in levels:
                observed = sum(y for y, lab in zip(counts, idx) if lab == level)
                fitted = sum(m for m, lab in zip(mu, idx) if lab == level)
                self.assertAlmostEqual(fitted, observed, places=6)

    def test_row_order_does_not_change_the_fit(self):
        counts, families, taxon = _t5_fixture()
        order = sorted(range(len(counts)), key=lambda i: -i)
        shuffled = pes.fit_poisson_glm(
            [counts[i] for i in order],
            [families[i] for i in order],
            [taxon[i] for i in order],
        )
        reference = pes.fit_poisson_glm(counts, families, taxon)
        for name in reference.coefficients:
            self.assertAlmostEqual(
                shuffled.coefficients[name], reference.coefficients[name], places=9
            )

    def test_family_only_reduced_model_has_no_taxon_columns(self):
        counts, families, _ = _t5_fixture()
        fit = pes.fit_poisson_glm(counts, families)
        self.assertFalse(any(n.startswith("taxon:") for n in fit.coefficients))
        self.assertEqual(len(fit.coefficients), 6)

    def test_input_contract(self):
        counts, families, taxon = _t5_fixture()
        with self.assertRaises(ValueError):
            pes.fit_poisson_glm(counts[:-1], families, taxon)  # length mismatch
        with self.assertRaises(ValueError):
            pes.fit_poisson_glm([], [], [])  # empty
        bad_negative = counts[:]
        bad_negative[0] = -1
        with self.assertRaises(ValueError):
            pes.fit_poisson_glm(bad_negative, families, taxon)
        bad_float = [float(y) for y in counts]
        with self.assertRaises(ValueError):
            pes.fit_poisson_glm(bad_float, families, taxon)
        with self.assertRaises(ValueError):
            pes.fit_poisson_glm(counts, ["Kv"] * len(counts), taxon)  # one family

    def test_zero_total_levels_are_refused(self):
        counts, families, taxon = _t5_fixture()
        zeroed_family = [0 if f == "HCN" else y for y, f in zip(counts, families)]
        with self.assertRaises(ValueError):
            pes.fit_poisson_glm(zeroed_family, families, taxon)
        zeroed_taxon = [0 if t == "human" else y for y, t in zip(counts, taxon)]
        with self.assertRaises(ValueError):
            pes.fit_poisson_glm(zeroed_taxon, families, taxon)

    def test_saturated_design_is_refused(self):
        with self.assertRaises(ValueError):
            pes.fit_poisson_glm([3, 5], ["A", "B"])  # n == p, no residual df


class T5Test(unittest.TestCase):
    """T5: the pre-registered taxon-effect test and its phi routing."""

    def test_poisson_route_cross_checked(self):
        # statsmodels GLM deviance difference, cross-checked at authoring.
        counts, families, taxon = _t5_fixture()
        result = pes.t5_family_taxon_test(counts, families, taxon)
        self.assertEqual(result.route, "poisson")
        self.assertEqual(result.df, 3)
        self.assertAlmostEqual(result.statistic, 70.2298632624292, places=7)
        self.assertAlmostEqual(result.p_value, 3.810981711273695e-15, places=20)
        self.assertAlmostEqual(result.pearson_phi, 0.011823027756370959, places=9)
        self.assertIsNone(result.theta)

    def test_rate_ratios_cross_checked(self):
        counts, families, taxon = _t5_fixture()
        result = pes.t5_family_taxon_test(counts, families, taxon)
        rr, lo, hi = result.rate_ratios["human"]
        self.assertAlmostEqual(rr, 2.1896551724137914, places=9)
        self.assertAlmostEqual(lo, 1.6050135002085182, places=6)
        self.assertAlmostEqual(hi, 2.9872582214763765, places=6)
        self.assertNotIn("aplysia", result.rate_ratios)  # reference level

    def test_reference_taxon_override(self):
        counts, families, taxon = _t5_fixture()
        result = pes.t5_family_taxon_test(counts, families, taxon, reference_taxon="human")
        self.assertIn("aplysia", result.rate_ratios)
        self.assertNotIn("human", result.rate_ratios)
        with self.assertRaises(ValueError):
            pes.t5_family_taxon_test(counts, families, taxon, reference_taxon="octopus")

    def test_needs_two_taxa(self):
        counts, families, taxon = _t5_fixture()
        with self.assertRaises(ValueError):
            pes.t5_family_taxon_test(counts, families, ["aplysia"] * len(counts))

    def test_no_taxon_effect_gives_no_signal(self):
        # Counts depend on the family alone, so the family-only model
        # already fits exactly and adding the taxon term buys nothing:
        # the statistic must be ~0 and p ~1.
        fams = ["A", "B", "C"]
        taxa = ["x", "y", "z"]
        fam_size = {"A": 4, "B": 8, "C": 2}
        counts, families, taxon = [], [], []
        for f in fams:
            for t in taxa:
                counts.append(fam_size[f])
                families.append(f)
                taxon.append(t)
        result = pes.t5_family_taxon_test(counts, families, taxon)
        self.assertEqual(result.route, "poisson")
        self.assertAlmostEqual(result.statistic, 0.0, places=9)
        self.assertAlmostEqual(result.p_value, 1.0, places=9)

    def test_negative_binomial_route_cross_checked(self):
        # statsmodels discrete NegativeBinomial joint ML, cross-checked at
        # authoring: theta 3.127605, LRT 5.267205, p 0.153245. The
        # alternating glm.nb construction agrees to ~1e-5 relative on
        # theta and ~1e-9 absolute on the maximized log-likelihood.
        counts, families, taxon = _t5_overdispersed_fixture()
        result = pes.t5_family_taxon_test(counts, families, taxon)
        self.assertEqual(result.route, "negative_binomial")
        self.assertAlmostEqual(result.pearson_phi, 17.807787905881522, places=7)
        self.assertAlmostEqual(result.theta, 3.1275826704590495, places=5)
        self.assertAlmostEqual(result.statistic, 5.267204945687496, places=7)
        self.assertAlmostEqual(result.p_value, 0.1532446237669535, places=9)
        self.assertAlmostEqual(result.full.log_likelihood, -92.92523763050241, places=7)

    def test_phi_reported_from_poisson_fit_on_both_routes(self):
        counts, families, taxon = _t5_overdispersed_fixture()
        result = pes.t5_family_taxon_test(counts, families, taxon)
        poisson_phi = pes.fit_poisson_glm(counts, families, taxon).pearson_phi
        self.assertAlmostEqual(result.pearson_phi, poisson_phi, places=12)
        self.assertGreater(result.pearson_phi, pes.OVERDISPERSION_PHI_THRESHOLD)


class HypergeometricSfTest(unittest.TestCase):
    """The T6 per-term upper tail."""

    def test_hand_computed(self):
        # N=20, K=5, n=4, k=3: P[X>=3] = (C(5,3)C(15,1) + C(5,4)C(15,0))
        # / C(20,4) = (150 + 5) / 4845, computed by hand.
        self.assertAlmostEqual(pes.hypergeometric_sf(3, 5, 4, 20), 155 / 4845, places=15)

    def test_k_at_or_below_minimum_is_one(self):
        # With n=30 drawn from N=500 with K=50, at least max(0, n-(N-K))
        # = 0 hits are guaranteed, and k <= 0 must give p = 1.
        self.assertEqual(pes.hypergeometric_sf(0, 50, 30, 500), 1.0)

    def test_top_cell_is_a_single_term(self):
        # P[X = 8] alone for N=250, K=25, n=25: C(25,8)C(225,17)/C(250,25).
        got = pes.hypergeometric_sf(8, 25, 25, 250)
        self.assertAlmostEqual(got, 0.0011269978159009829, places=15)
        self.assertLess(got, 0.002)

    def test_cross_checked_values(self):
        # scipy.stats.hypergeom.sf at authoring.
        self.assertAlmostEqual(
            pes.hypergeometric_sf(12, 200, 400, 20000), 0.0007284113209637134, places=15
        )

    def test_genome_scale_does_not_overflow(self):
        p = pes.hypergeometric_sf(60, 2000, 500, 30000)
        self.assertGreaterEqual(p, 0.0)
        self.assertLessEqual(p, 1.0)


class T6Test(unittest.TestCase):
    """T6: the enrichment family against the tested universe."""

    def test_end_to_end_cross_checked(self):
        result = pes.t6_enrichment(
            30, 500, [("GO:0001", 5, 50), ("GO:0002", 8, 25), ("GO:0003", 0, 10)]
        )
        self.assertEqual(result.n_terms_tested, 3)
        self.assertEqual(result.n_terms_dropped, 0)
        self.assertEqual(result.background_size, 500)
        self.assertEqual(result.query_size, 30)
        go1, go2, go3 = result.terms
        self.assertAlmostEqual(go1.p_value, 0.16958010295929463, places=15)
        self.assertAlmostEqual(go1.q_value, 0.25437015443894195, places=12)
        self.assertAlmostEqual(go1.enrichment_ratio, (5 / 30) / (50 / 500), places=12)
        self.assertAlmostEqual(go2.p_value, 3.443690455476921e-05, places=15)
        self.assertAlmostEqual(go2.q_value, 0.00010331071366430762, places=12)
        self.assertEqual(go3.p_value, 1.0)
        self.assertEqual(go3.enrichment_ratio, 0.0)
        for row in result.terms:
            self.assertEqual(row.N, 500)  # the background travels with the row

    def test_terms_absent_from_background_are_dropped_and_counted(self):
        result = pes.t6_enrichment(10, 100, [("present", 3, 20), ("absent", 0, 0)])
        self.assertEqual(result.n_terms_tested, 1)
        self.assertEqual(result.n_terms_dropped, 1)
        self.assertEqual([r.term for r in result.terms], ["present"])

    def test_input_contract(self):
        with self.assertRaises(ValueError):
            pes.t6_enrichment(0, 100, [("t", 0, 5)])  # empty query
        with self.assertRaises(ValueError):
            pes.t6_enrichment(200, 100, [("t", 0, 5)])  # query > universe
        with self.assertRaises(ValueError):
            pes.t6_enrichment(10, 100, [("t", 0, 5), ("t", 1, 6)])  # duplicate
        with self.assertRaises(ValueError):
            pes.t6_enrichment(10, 100, [("t", 11, 50)])  # k > n
        with self.assertRaises(ValueError):
            pes.t6_enrichment(10, 100, [("t", 5, 101)])  # K > N
        with self.assertRaises(ValueError):
            pes.t6_enrichment(10, 100, [("t", 6, 5)])  # k > K
        with self.assertRaises(ValueError):
            pes.t6_enrichment(10, 100, [("t", -1, 5)])  # negative


class T7Test(unittest.TestCase):
    """T7: Fisher retention tables with the descriptive fallback."""

    def test_end_to_end_cross_checked(self):
        # scipy.stats.fisher_exact at authoring; BH across the family.
        result = pes.t7_ortholog_retention(
            [("Biomphalaria", 40, 10, 8, 42), ("Lottia", 30, 20, 5, 45)]
        )
        biom, lottia = result
        self.assertFalse(biom.descriptive_only)
        self.assertAlmostEqual(biom.p_value, 1.2389615833823627e-10, places=20)
        self.assertAlmostEqual(biom.q_value, 2.4779231667647254e-10, places=20)
        self.assertAlmostEqual(biom.odds_ratio, 21.0, places=12)
        self.assertAlmostEqual(lottia.p_value, 1.9583116674480816e-07, places=20)
        self.assertAlmostEqual(lottia.q_value, 1.9583116674480816e-07, places=20)

    def test_expected_counts_are_reported(self):
        result = pes.t7_ortholog_retention([("ref", 40, 10, 8, 42)])
        self.assertEqual(result[0].expected, [[24.0, 26.0], [24.0, 26.0]])

    def test_zero_margin_takes_the_descriptive_fallback(self):
        result = pes.t7_ortholog_retention([("empty-row", 0, 0, 5, 95)])
        row = result[0]
        self.assertTrue(row.descriptive_only)
        self.assertIsNone(row.p_value)
        self.assertIsNone(row.q_value)
        self.assertIsNone(row.odds_ratio)

    def test_descriptive_tables_are_excluded_from_the_bh_family(self):
        result = pes.t7_ortholog_retention(
            [("tested-a", 40, 10, 8, 42), ("empty", 0, 0, 5, 95), ("tested-b", 30, 20, 5, 45)]
        )
        self.assertEqual(result[1].descriptive_only, True)
        # The family has two tested members: the smaller p gets q = 2p.
        self.assertAlmostEqual(result[0].q_value, 2 * result[0].p_value, places=20)
        self.assertAlmostEqual(result[2].q_value, result[2].p_value, places=20)

    def test_all_descriptive_family_is_reported_not_crash(self):
        result = pes.t7_ortholog_retention([("a", 0, 0, 0, 10), ("b", 3, 0, 0, 0)])
        self.assertTrue(all(r.descriptive_only for r in result))

    def test_input_contract(self):
        with self.assertRaises(ValueError):
            pes.t7_ortholog_retention([])  # empty family
        with self.assertRaises(ValueError):
            pes.t7_ortholog_retention([("r", -1, 0, 0, 10)])  # negative cell
        with self.assertRaises(ValueError):
            pes.t7_ortholog_retention([("r", 1, 0, 0, 10), ("r", 2, 0, 0, 8)])  # duplicate


if __name__ == "__main__":
    unittest.main()
