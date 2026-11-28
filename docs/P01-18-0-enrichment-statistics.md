# P01-18.0 · the enrichment and cross-species statistics, implemented before the data

**Date:** 2026-11-28. **Subtask:** P01-18 (infrastructure, ahead of the
registered window 2026-12-07 → 2026-12-10). **Affects:** nothing measured;
this note records an implementation, not a result.

## What was built

`scripts/prereg_enrichment_stats.py` implements, in the Python standard
library only, the tests pre-registered in `materials-and-methods.md` §5.2
for P01-18 (issue #22), complementing `scripts/prereg_stats.py` (P01-19):

- **T5** — the ion-channel family counts across the four taxa: a Poisson
  GLM with log link, family and taxon as reference-coded fixed factors,
  fit by iteratively reweighted least squares. The inferential target is
  the taxon main effect: a likelihood-ratio test of the full model
  against the family-only model (chi-square, df = n_taxa − 1). This is
  the question the T5 row asks — whether, within families, counts differ
  systematically by taxon — and it is the comparison §7 limitation 6 says
  must be read as annotation depth, not gene-family evolution. The
  pre-registered assumption check is wired in as the routing rule: the
  Pearson dispersion phi of the full Poisson fit, and when phi > 2 the
  model is refit as a negative-binomial (NB2) GLM with the dispersion
  estimated by alternating maximum likelihood (the glm.nb construction),
  and the taxon LRT is repeated on the NB fits. Effect size: the
  per-taxon rate ratio against the reference taxon with a Wald interval.
- **T6** — GO / KEGG enrichment on the recovered loci: the upper-tail
  hypergeometric test per term (Fisher's "greater" tail) with
  Benjamini-Hochberg across terms at q = 0.05 (§5.4). The tested-universe
  rule is enforced structurally: `background_size` is a required argument
  with no default, it travels with every result row so the reported
  number of background genes cannot be lost, and a query larger than the
  background is refused. Terms absent from the background (K = 0) carry
  no evidence; they are dropped from the family and the drop count is
  reported, because §5.4 requires the number of tests actually run to be
  reported.
- **T7** — ortholog retention against each gastropod reference: Fisher's
  exact test (two-sided, probability ordering) per 2×2 retention table,
  reusing `prereg_stats.fisher_exact_2x2`, with Benjamini-Hochberg across
  the per-reference family (§5.4: all pairwise taxon comparisons). The
  expected counts of every table are computed and reported — the T7
  assumption check. A table with a zero margin carries no information
  (every assignment of its free cell is the same table), and takes the
  pre-registered fallback: counts reported descriptively, no p-value, and
  exclusion from the BH family.

## Design decisions, fixed before any data are seen

- **Reference coding with the sorted first level as the default
  reference**, so the parametrization is deterministic and a re-run is
  byte-identical; the rate-ratio reference taxon is a declared argument,
  not a data-driven choice.
- **Convergence is a criterion, not a hope.** IRLS stops on a deviance
  change below 1e-10 within 100 iterations; non-convergence raises
  (`NotConvergedError`) rather than returning a half-fitted model.
- **The NB2 dispersion is solved, not approximated.** Theta (Var = μ +
  μ²/θ) maximizes the profile log-likelihood by a bracketed Newton solve
  of the score equation, using stdlib digamma/trigamma (recurrence plus
  asymptotic expansion, ~1e-11 absolute); full and reduced NB models each
  get their own joint estimate, and the LRT compares the maximized
  log-likelihoods.
- **An all-zero family or taxon is refused.** Its coefficient is not
  finite and its presence is a data error in this design (the family list
  is fixed by the P01-13 sweep), so the input contract raises rather than
  fitting around it.
- **The minimum detectable effect (§5.1, second override rule) is not
  computed here.** It depends on the actual n of each analysis, which
  does not exist yet; computing it now would require inventing counts.
  Same decision as P01-19.5.

## Validation

`tests/test_prereg_enrichment_stats.py`, 36 tests. Reference values are
fixed before any analysis data exist: the small cases are computed by
hand or by exact enumeration (the 155/4845 hypergeometric tail, the
digamma/trigamma special values and recurrence identities, an
independence-true T5 fixture whose statistic must be zero), and the
larger ones were cross-checked once at authoring time against independent,
widely-audited implementations — SciPy 1.16 (`hypergeom.sf`, `polygamma`)
and statsmodels 0.14 (Poisson GLM IRLS: coefficients, deviance and LRT to
~1e-9; discrete NegativeBinomial joint ML: theta to ~1e-5 relative, the
maximized log-likelihood to ~1e-9; `fdrcorrection` for the BH family) —
and then hard-coded, so the suite stays standard-library-only and fails
on drift. Two mutation checks (an off-by-one in the BH rank walk; the
wrong hypergeometric tail) each fail the suite, so the tests can fail.
The full repository suite passes under both pytest and the CI runner
(`python3 -m unittest discover -s tests`).

## What is deliberately not done

- **No test has been run on data.** P01-18's runs stay *Todo* in the
  subtask register: T5 waits on the P01-13 sweep, T6 on the recovered
  loci (P01-11 → P01-16), T7 on the orthogroup table (P01-12).
  `results.md` stays *Pending*.
- **The pre-registered T6 fallback — pre-ranked GSEA on a ranked
  statistic — is not implemented.** The ranked statistic does not exist
  until the recovered-loci pipeline has run, and fixing its definition
  now would mean guessing the pipeline's output schema. The fallback
  lands with the analysis driver, not before.
- **T8 is descriptive-only by pre-registration** (n far too small for
  inference), so there is no test machinery to build for it.
