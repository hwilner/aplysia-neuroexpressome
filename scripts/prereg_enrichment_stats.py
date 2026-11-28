#!/usr/bin/env python3
"""Pre-registered statistical tests T5-T7 for P01 (AplyNeuroExpress).

This module implements, in the Python standard library only, the tests named
in `materials-and-methods.md` section 5.2 for issue P01-18 (issue #22):

- T5  Ion-channel family counts across four taxa (Aplysia, Drosophila,
      C. elegans, human): Poisson GLM with log link, family and taxon as
      fixed factors (reference coding). The inferential target, fixed here
      before any data exist, is the taxon main effect: a likelihood-ratio
      test of the fitted model against the same model with the taxon term
      dropped (chi-square, df = n_taxa - 1). This is the question the T5
      row asks -- whether, within families, counts differ systematically by
      taxon -- and it is the comparison that must be read as annotation
      depth, not gene-family evolution (section 7, limitation 6). The
      pre-registered assumption check is the Pearson dispersion statistic
      phi of the full model; if phi > 2 the model is refit as a negative
      binomial (NB2) GLM with the dispersion parameter estimated by
      alternating maximum likelihood, and the taxon likelihood-ratio test
      is repeated on the NB fits. Effect size: the per-taxon rate ratio
      against the reference taxon, with a Wald interval.
- T6  GO / KEGG enrichment on recovered loci: upper-tail hypergeometric
      test per term (the Fisher exact "greater" tail), with the tested
      universe as the background -- the background size is a required
      argument with no default, because the pre-registration makes the
      tested-universe background the difference between a valid and an
      invalid enrichment analysis. Benjamini-Hochberg FDR across terms
      (section 5.4, q = 0.05). Reported per term: enrichment ratio,
      adjusted q, and the number of background genes. Terms absent from
      the background carry no evidence and are dropped from the family,
      with the drop count reported (section 5.4: the number of tests
      actually run is reported).
- T7  Ortholog retention, Aplysia vs each gastropod reference: Fisher's
      exact test (two-sided, probability ordering) on the 2x2 retention
      table per reference, reusing `prereg_stats.fisher_exact_2x2`.
      Assumption check: the expected counts are computed and reported;
      if any margin of a table is zero the table carries no information
      and the pre-registered fallback -- report the counts descriptively
      -- is taken for that reference instead of a p-value. The family of
      per-reference comparisons is Benjamini-Hochberg adjusted at
      q = 0.05 (section 5.4: all pairwise taxon comparisons).

Every rule above is fixed here, before any analysis data exist; the module
has never seen a measured value. Nothing in this module estimates,
simulates, or imputes a result: it only computes statistics from counts
supplied by the caller. T5-T7 involve no resampling, so no seed is used.

Design decisions, made here rather than at analysis time:

- Reference coding with the sorted first level as the reference level,
  for both factors, so the parametrization is deterministic.
- Poisson GLM fit by iteratively reweighted least squares; convergence is
  a deviance change below 1e-10 within 100 iterations, and non-convergence
  raises rather than returning an approximate fit.
- The NB2 dispersion (theta, with Var = mu + mu^2 / theta) is estimated by
  alternating between IRLS given theta and a bracketed Newton solve of the
  theta score equation given the fitted means (the glm.nb construction).
  The taxon LRT under NB compares the maximized log-likelihoods of the
  full and reduced fits, each with its own joint estimate of theta.
- The minimum detectable effect (section 5.1, second override rule) is NOT
  computed here: it depends on the actual n of each analysis, which does
  not exist yet, and computing it now would require inventing counts. This
  matches the P01-19.5 decision recorded in docs/P01-19-0-statistical-tests.md.
- The pre-registered T6 fallback (pre-ranked GSEA on a ranked statistic)
  is not implemented: the ranked statistic does not exist until the
  recovered-loci pipeline (P01-11 -> P01-16) has run, and fixing its
  definition now would mean guessing the pipeline's output schema. The
  fallback lands with the analysis driver, not before.

The module is a library. The driver scripts that load the family-count,
term-membership, and retention tables land with their analyses; this
module lands first so the tests can pin every decision rule before
results exist.
"""

import math
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

from prereg_stats import chi2_sf, expected_counts, fisher_exact_2x2

__all__ = [
    "OVERDISPERSION_PHI_THRESHOLD",
    "BH_Q",
    "MAX_IRLS_ITER",
    "IRLS_DEVIANCE_TOL",
    "NotConvergedError",
    "digamma",
    "trigamma",
    "benjamini_hochberg",
    "fit_poisson_glm",
    "t5_family_taxon_test",
    "hypergeometric_sf",
    "t6_enrichment",
    "t7_ortholog_retention",
    "PoissonGlmResult",
    "T5Result",
    "EnrichmentTermResult",
    "T6Result",
    "RetentionTableResult",
]

# Fixed analysis constants. Each value is either dictated by the
# pre-registration (section noted) or, where the plan leaves the value
# open, chosen here once and documented, before any data exist.
OVERDISPERSION_PHI_THRESHOLD = 2.0  # section 5.2, T5: phi > 2 -> NB.
BH_Q = 0.05  # section 5.4: Benjamini-Hochberg families at q = 0.05.
MAX_IRLS_ITER = 100  # declared iteration cap; non-convergence raises.
IRLS_DEVIANCE_TOL = 1e-10  # deviance-change convergence criterion.
_THETA_LO = 1e-10  # Bracket for the NB theta score solve.
_THETA_HI = 1e10


class NotConvergedError(RuntimeError):
    """Raised when a GLM fit does not converge within MAX_IRLS_ITER.

    A non-converged fit is a failed computation, not an approximate one;
    raising makes the failure explicit instead of letting a half-fitted
    model flow into a results table.
    """


# --------------------------------------------------------------------------
# Special functions (standard-library only).
# --------------------------------------------------------------------------


def digamma(x: float) -> float:
    """Digamma function psi(x), for positive x.

    Recurrence up to x >= 8, then the asymptotic expansion through the
    1/x^8 term. Accurate to about 1e-13 absolute in that range.

    Args:
        x: positive argument.

    Returns:
        psi(x).

    Raises:
        ValueError: if x <= 0.
    """
    if x <= 0.0:
        raise ValueError("digamma requires x > 0")
    result = 0.0
    while x < 8.0:
        result -= 1.0 / x
        x += 1.0
    inv = 1.0 / x
    inv2 = inv * inv
    return (
        result
        + math.log(x)
        - 0.5 * inv
        - inv2 * (1.0 / 12.0 - inv2 * (1.0 / 120.0 - inv2 * (1.0 / 252.0 - inv2 / 240.0)))
    )


def trigamma(x: float) -> float:
    """Trigamma function psi'(x), for positive x.

    Recurrence up to x >= 8, then the asymptotic expansion through the
    1/x^8 term.

    Args:
        x: positive argument.

    Returns:
        psi'(x).

    Raises:
        ValueError: if x <= 0.
    """
    if x <= 0.0:
        raise ValueError("trigamma requires x > 0")
    result = 0.0
    while x < 8.0:
        result += 1.0 / (x * x)
        x += 1.0
    inv = 1.0 / x
    inv2 = inv * inv
    return (
        result
        + inv
        + 0.5 * inv2
        + inv2 * inv * (1.0 / 6.0 - inv2 * (1.0 / 30.0 - inv2 * (1.0 / 42.0 - inv2 / 30.0)))
    )


def benjamini_hochberg(p_values: Sequence[float]) -> List[float]:
    """Benjamini-Hochberg adjusted q-values (section 5.4, q = 0.05).

    Args:
        p_values: the raw p-values of one family of tests.

    Returns:
        The adjusted q-values in the original order; q_i is the smallest
        FDR level at which test i would be rejected.
    """
    m = len(p_values)
    order = sorted(range(m), key=lambda i: p_values[i])
    adjusted = [1.0] * m
    running = 1.0
    for rank_from_top, i in enumerate(reversed(order)):
        rank = m - rank_from_top
        running = min(running, p_values[i] * m / rank)
        adjusted[i] = min(1.0, running)
    return adjusted


# --------------------------------------------------------------------------
# Small dense linear algebra for the GLM normal equations.
# --------------------------------------------------------------------------


def _solve(matrix: List[List[float]], rhs: List[float]) -> List[float]:
    """Solve a square linear system by Gaussian elimination.

    Partial pivoting; raises on a (numerically) singular system, which for
    the weighted normal equations means a rank-deficient design.

    Args:
        matrix: n x n coefficient matrix (not modified).
        rhs: right-hand side, length n.

    Returns:
        The solution vector.

    Raises:
        ValueError: if the system is singular.
    """
    n = len(matrix)
    aug = [row[:] + [rhs[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot][col]) < 1e-14:
            raise ValueError("singular design matrix")
        aug[col], aug[pivot] = aug[pivot], aug[col]
        pivot_value = aug[col][col]
        for row in range(col + 1, n):
            factor = aug[row][col] / pivot_value
            if factor == 0.0:
                continue
            for k in range(col, n + 1):
                aug[row][k] -= factor * aug[col][k]
    out = [0.0] * n
    for col in range(n - 1, -1, -1):
        residual = aug[col][n] - sum(aug[col][k] * out[k] for k in range(col + 1, n))
        out[col] = residual / aug[col][col]
    return out


def _invert(matrix: List[List[float]]) -> List[List[float]]:
    """Invert a square matrix by Gauss-Jordan elimination.

    Args:
        matrix: n x n matrix (not modified).

    Returns:
        The inverse.

    Raises:
        ValueError: if the matrix is singular.
    """
    n = len(matrix)
    aug = [row[:] + [1.0 if k == i else 0.0 for k in range(n)] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot][col]) < 1e-14:
            raise ValueError("singular matrix")
        aug[col], aug[pivot] = aug[pivot], aug[col]
        pivot_value = aug[col][col]
        aug[col] = [v / pivot_value for v in aug[col]]
        for row in range(n):
            if row == col:
                continue
            factor = aug[row][col]
            if factor == 0.0:
                continue
            aug[row] = [v - factor * w for v, w in zip(aug[row], aug[col])]
    return [row[n:] for row in aug]


def _design_matrix(
    families: Sequence[str],
    taxa: Optional[Sequence[str]] = None,
    taxon_reference: Optional[str] = None,
) -> Tuple[List[List[float]], List[str], List[str], List[str]]:
    """Build the reference-coded design matrix for family + taxon.

    The family reference level is the sorted first level; the taxon
    reference level is taxon_reference when given, else the sorted first
    level -- so the default parametrization is deterministic. With taxa
    None the design is the family-only (reduced) model.

    Args:
        families: family label per observation.
        taxa: taxon label per observation, or None for the family-only
            reduced model.
        taxon_reference: the taxon level to leave out of the dummies.

    Returns:
        (X, column_names, family_levels, taxon_levels); column 0 is the
        intercept, then the non-reference family dummies, then the
        non-reference taxon dummies.
    """
    family_levels = sorted(set(families))
    taxon_levels = sorted(set(taxa)) if taxa is not None else []
    taxon_dummies = taxon_levels[1:]
    if taxon_reference is not None:
        if taxon_reference not in taxon_levels:
            raise ValueError(f"reference taxon {taxon_reference!r} is not observed")
        taxon_dummies = [t for t in taxon_levels if t != taxon_reference]
    names = ["(Intercept)"]
    names += [f"family:{f}" for f in family_levels[1:]]
    names += [f"taxon:{t}" for t in taxon_dummies]
    x_rows = []
    for i, family in enumerate(families):
        row = [1.0]
        row += [1.0 if family == f else 0.0 for f in family_levels[1:]]
        if taxa is not None:
            row += [1.0 if taxa[i] == t else 0.0 for t in taxon_dummies]
        x_rows.append(row)
    return x_rows, names, family_levels, taxon_levels


# --------------------------------------------------------------------------
# Poisson and negative-binomial GLM fitting (T5).
# --------------------------------------------------------------------------


class PoissonGlmResult(NamedTuple):
    """A fitted count GLM (Poisson or NB2)."""

    model: str  # "poisson" or "negative_binomial"
    coefficients: Dict[str, float]
    standard_errors: Dict[str, float]
    deviance: float
    pearson_phi: float
    df_resid: int
    log_likelihood: float
    theta: Optional[float]  # NB2 dispersion; None for Poisson
    iterations: int


def _poisson_deviance(counts: Sequence[int], mu: Sequence[float]) -> float:
    """Poisson deviance of observed counts against fitted means."""
    total = 0.0
    for y, m in zip(counts, mu):
        if y == 0:
            total += 2.0 * m
        else:
            total += 2.0 * (y * math.log(y / m) - (y - m))
    return total


def _poisson_loglik(counts: Sequence[int], mu: Sequence[float]) -> float:
    """Poisson log-likelihood, saturated constant included."""
    return sum(
        y * math.log(m) - m - math.lgamma(y + 1) for y, m in zip(counts, mu)
    )


def _nb_loglik(counts: Sequence[int], mu: Sequence[float], theta: float) -> float:
    """NB2 log-likelihood with Var = mu + mu^2 / theta."""
    total = 0.0
    for y, m in zip(counts, mu):
        total += (
            math.lgamma(y + theta)
            - math.lgamma(theta)
            - math.lgamma(y + 1)
            + theta * math.log(theta / (theta + m))
            + y * math.log(m / (theta + m))
        )
    return total


def _irls(
    counts: Sequence[int],
    x_rows: Sequence[Sequence[float]],
    theta: Optional[float],
) -> Tuple[List[float], List[float], int]:
    """Fit the GLM by IRLS; theta None gives Poisson, else NB2.

    Args:
        counts: observed counts.
        x_rows: design matrix rows.
        theta: NB2 dispersion, or None for Poisson.

    Returns:
        (coefficients, fitted means, iterations used).

    Raises:
        NotConvergedError: if the iteration cap is hit.
    """
    n = len(counts)
    p = len(x_rows[0])
    mean_y = sum(counts) / n
    beta = [0.0] * p
    beta[0] = math.log(mean_y)
    dev_old = math.inf
    iterations = 0
    for iterations in range(1, MAX_IRLS_ITER + 1):
        eta = [sum(b * x for b, x in zip(beta, row)) for row in x_rows]
        mu = [math.exp(min(e, 700.0)) for e in eta]
        if theta is None:
            weights = mu[:]
        else:
            weights = [m / (1.0 + m / theta) for m in mu]
        z = [e + (y - m) / m for e, y, m in zip(eta, counts, mu)]
        xtw = [[x_rows[i][a] * weights[i] for i in range(n)] for a in range(p)]
        x_twx = [[sum(xtw[a][i] * x_rows[i][b] for i in range(n)) for b in range(p)] for a in range(p)]
        x_twz = [sum(xtw[a][i] * z[i] for i in range(n)) for a in range(p)]
        try:
            beta_new = _solve(x_twx, x_twz)
        except ValueError as exc:
            raise NotConvergedError(f"singular weighted design: {exc}") from exc
        if any(math.isnan(b) or math.isinf(b) for b in beta_new):
            raise NotConvergedError("coefficients diverged")
        eta_new = [sum(b * x for b, x in zip(beta_new, row)) for row in x_rows]
        mu_new = [math.exp(min(e, 700.0)) for e in eta_new]
        dev_new = _poisson_deviance(counts, mu_new)
        beta = beta_new
        if abs(dev_new - dev_old) < IRLS_DEVIANCE_TOL:
            mu = mu_new
            dev_old = dev_new
            break
        dev_old = dev_new
    else:
        raise NotConvergedError(f"IRLS did not converge in {MAX_IRLS_ITER} iterations")
    return beta, mu, iterations


def _theta_score(theta: float, counts: Sequence[int], mu: Sequence[float]) -> float:
    """Derivative of the NB2 log-likelihood with respect to theta."""
    total = 0.0
    for y, m in zip(counts, mu):
        total += (
            digamma(y + theta)
            - digamma(theta)
            + math.log(theta / (theta + m))
            + 1.0
            - (theta + y) / (theta + m)
        )
    return total


def _theta_score_prime(theta: float, counts: Sequence[int], mu: Sequence[float]) -> float:
    """Second derivative of the NB2 log-likelihood with respect to theta."""
    total = 0.0
    for y, m in zip(counts, mu):
        total += (
            trigamma(y + theta)
            - trigamma(theta)
            + 1.0 / theta
            - 2.0 / (theta + m)
            + (theta + y) / (theta + m) ** 2
        )
    return total


def _estimate_theta(counts: Sequence[int], mu: Sequence[float]) -> float:
    """Maximize the NB2 profile log-likelihood over theta.

    Bracketed Newton: the score is evaluated at the ends of a wide fixed
    bracket to establish the sign change, then Newton steps are taken
    while they stay inside the bracket, bisection otherwise.

    Args:
        counts: observed counts.
        mu: fitted means from the current IRLS fit.

    Returns:
        The maximizing theta in [_THETA_LO, _THETA_HI]. A return at the
        top of the bracket is the Poisson limit.

    Raises:
        NotConvergedError: if no sign change exists inside the bracket
            at the bottom end (theta -> 0), which indicates degenerate
            data (e.g. all counts zero within a level).
    """
    f_lo = _theta_score(_THETA_LO, counts, mu)
    f_hi = _theta_score(_THETA_HI, counts, mu)
    if f_lo <= 0.0:
        raise NotConvergedError("theta score has no root: dispersion unbounded below")
    if f_hi >= 0.0:
        return _THETA_HI  # No detectable overdispersion; Poisson limit.
    lo, hi = _THETA_LO, _THETA_HI
    theta = 1.0
    for _ in range(200):
        score = _theta_score(theta, counts, mu)
        if score > 0.0:
            lo = theta
        else:
            hi = theta
        step = score / _theta_score_prime(theta, counts, mu)
        candidate = theta - step
        if not lo < candidate < hi:
            candidate = math.sqrt(lo * hi)
        if abs(candidate - theta) < 1e-12 * max(1.0, theta):
            theta = candidate
            break
        theta = candidate
    return theta


def fit_poisson_glm(
    counts: Sequence[int],
    families: Sequence[str],
    taxa: Optional[Sequence[str]] = None,
    theta: Optional[float] = None,
    taxon_reference: Optional[str] = None,
) -> PoissonGlmResult:
    """Fit the T5 count model: log mu = family + taxon (reference coded).

    Args:
        counts: observed family-per-taxon counts (non-negative integers).
        families: family label per observation.
        taxa: taxon label per observation, or None for the family-only
            reduced model (the LRT comparison partner of the full fit).
        theta: fixed NB2 dispersion, or None for a Poisson fit.
        taxon_reference: the taxon level the taxon coefficients are
            measured against; defaults to the sorted first level.

    Returns:
        The fitted model.

    Raises:
        ValueError: on a malformed input contract (mismatched lengths,
            negative or non-integer counts, fewer than two levels of
            either factor, or a level whose counts sum to zero -- an
            all-zero family or taxon carries no information and its
            coefficient is not finite).
        NotConvergedError: if the fit does not converge.
    """
    _check_t5_inputs(counts, families, taxa)
    x_rows, names, _, _ = _design_matrix(families, taxa, taxon_reference)
    beta, mu, iterations = _irls(counts, x_rows, theta)
    n, p = len(counts), len(names)
    if theta is None:
        weights = mu[:]
        loglik = _poisson_loglik(counts, mu)
    else:
        weights = [m / (1.0 + m / theta) for m in mu]
        loglik = _nb_loglik(counts, mu, theta)
    x_twx = [
        [sum(x_rows[i][a] * weights[i] * x_rows[i][b] for i in range(n)) for b in range(p)]
        for a in range(p)
    ]
    covariance = _invert(x_twx)
    coefficients = dict(zip(names, beta))
    standard_errors = {name: math.sqrt(max(covariance[k][k], 0.0)) for k, name in enumerate(names)}
    df_resid = n - p
    if df_resid <= 0:
        raise ValueError("saturated design: no residual degrees of freedom")
    pearson = sum((y - m) ** 2 / (m if theta is None else m + m * m / theta) for y, m in zip(counts, mu))
    return PoissonGlmResult(
        model="poisson" if theta is None else "negative_binomial",
        coefficients=coefficients,
        standard_errors=standard_errors,
        deviance=_poisson_deviance(counts, mu),
        pearson_phi=pearson / df_resid,
        df_resid=df_resid,
        log_likelihood=loglik,
        theta=theta,
        iterations=iterations,
    )


def _check_t5_inputs(
    counts: Sequence[int], families: Sequence[str], taxa: Optional[Sequence[str]]
) -> None:
    """Enforce the T5 input contract; see fit_poisson_glm."""
    if taxa is None:
        taxa = [""] * len(counts)
    if not (len(counts) == len(families) == len(taxa)):
        raise ValueError("counts, families and taxa must have equal length")
    if len(counts) == 0:
        raise ValueError("no observations")
    for y in counts:
        if not isinstance(y, int) or isinstance(y, bool):
            raise ValueError("counts must be integers")
        if y < 0:
            raise ValueError("counts must be non-negative")
    if len(set(families)) < 2:
        raise ValueError("need at least two families")
    family_totals: Dict[str, int] = {}
    taxon_totals: Dict[str, int] = {}
    for y, f, t in zip(counts, families, taxa):
        family_totals[f] = family_totals.get(f, 0) + y
        taxon_totals[t] = taxon_totals.get(t, 0) + y
    for label, total in family_totals.items():
        if total == 0:
            raise ValueError(f"family {label!r} has no counts in any taxon")
    for label, total in taxon_totals.items():
        if label and total == 0:
            raise ValueError(f"taxon {label!r} has no counts in any family")


class T5Result(NamedTuple):
    """The T5 taxon-effect test and its pre-registered routing."""

    route: str  # "poisson" or "negative_binomial"
    statistic: float  # likelihood-ratio statistic for the taxon term
    df: int
    p_value: float
    pearson_phi: float  # Poisson full-model dispersion (the routing rule)
    theta: Optional[float]  # NB dispersion when the NB route was taken
    rate_ratios: Dict[str, Tuple[float, float, float]]  # taxon -> (RR, lo, hi)
    full: PoissonGlmResult


def t5_family_taxon_test(
    counts: Sequence[int],
    families: Sequence[str],
    taxa: Sequence[str],
    reference_taxon: Optional[str] = None,
) -> T5Result:
    """Run the pre-registered T5 test: the taxon main effect on counts.

    The Poisson model is fit first. The Pearson dispersion phi of that
    fit decides the route, per section 5.2: phi <= 2 keeps the Poisson
    likelihood-ratio test; phi > 2 refits as NB2 with joint estimation
    of the dispersion, and the taxon LRT is taken from the NB fits. In
    both cases the statistic compares the full model (family + taxon)
    against the family-only model, df = n_taxa - 1.

    Args:
        counts, families, taxa: the family-per-taxon count table in long
            form (one row per family-by-taxon cell).
        reference_taxon: the taxon the rate ratios are taken against;
            defaults to the sorted first taxon, so the default is
            deterministic.

    Returns:
        The routed test result with per-taxon rate ratios and Wald 95%
        intervals against the reference taxon.

    Raises:
        ValueError: on an input-contract violation, or if the reference
            taxon is not observed.
        NotConvergedError: if any fit fails to converge.
    """
    taxon_levels = sorted(set(taxa))
    if len(taxon_levels) < 2:
        raise ValueError("need at least two taxa")
    if reference_taxon is None:
        reference_taxon = taxon_levels[0]
    if reference_taxon not in taxon_levels:
        raise ValueError(f"reference taxon {reference_taxon!r} is not observed")

    full = fit_poisson_glm(counts, families, taxa, taxon_reference=reference_taxon)
    reduced = fit_poisson_glm(counts, families)
    df = len(taxon_levels) - 1

    if full.pearson_phi <= OVERDISPERSION_PHI_THRESHOLD:
        statistic = max(0.0, reduced.deviance - full.deviance)
        route, final_full, theta = "poisson", full, None
        p_value = chi2_sf(statistic, df)
    else:
        theta_full = _joint_nb_fit(counts, families, taxa, taxon_reference=reference_taxon)
        theta_reduced = _joint_nb_fit(counts, families)
        statistic = max(0.0, 2.0 * (theta_full.log_likelihood - theta_reduced.log_likelihood))
        route, final_full, theta = "negative_binomial", theta_full, theta_full.theta
        p_value = chi2_sf(statistic, df)

    rate_ratios: Dict[str, Tuple[float, float, float]] = {}
    for taxon in taxon_levels:
        if taxon == reference_taxon:
            continue
        name = f"taxon:{taxon}"
        coef = final_full.coefficients[name]
        se = final_full.standard_errors[name]
        rate_ratios[taxon] = (
            math.exp(coef),
            math.exp(coef - 1.959964 * se),
            math.exp(coef + 1.959964 * se),
        )
    return T5Result(
        route=route,
        statistic=statistic,
        df=df,
        p_value=p_value,
        pearson_phi=full.pearson_phi,
        theta=theta,
        rate_ratios=rate_ratios,
        full=final_full,
    )


def _joint_nb_fit(
    counts: Sequence[int],
    families: Sequence[str],
    taxa: Optional[Sequence[str]] = None,
    taxon_reference: Optional[str] = None,
) -> PoissonGlmResult:
    """Fit the NB2 model with theta estimated by alternating ML (glm.nb).

    Starts from the Poisson fit's means, then alternates between the
    theta solve and the IRLS refit until theta is stable.
    """
    fit = fit_poisson_glm(counts, families, taxa, taxon_reference=taxon_reference)
    x_rows, _, _, _ = _design_matrix(families, taxa, taxon_reference)
    eta = [sum(b * x for b, x in zip(fit.coefficients.values(), row)) for row in x_rows]
    mu = [math.exp(min(e, 700.0)) for e in eta]
    theta = _estimate_theta(counts, mu)
    for _ in range(50):
        fit = fit_poisson_glm(counts, families, taxa, theta=theta, taxon_reference=taxon_reference)
        eta = [sum(b * x for b, x in zip(fit.coefficients.values(), row)) for row in x_rows]
        mu = [math.exp(min(e, 700.0)) for e in eta]
        theta_new = _estimate_theta(counts, mu)
        if abs(theta_new - theta) < 1e-8 * max(1.0, theta):
            theta = theta_new
            break
        theta = theta_new
    return fit_poisson_glm(counts, families, taxa, theta=theta, taxon_reference=taxon_reference)


# --------------------------------------------------------------------------
# T6 -- hypergeometric enrichment against the tested universe.
# --------------------------------------------------------------------------


def hypergeometric_sf(k: int, K: int, n: int, N: int) -> float:
    """Upper-tail hypergeometric P[X >= k] (Fisher's "greater" tail).

    The enrichment p-value: drawing n genes without replacement from a
    background of N of which K carry the term, the probability of k or
    more hits.

    Args:
        k: query genes carrying the term.
        K: background genes carrying the term.
        n: query size.
        N: background size (the tested universe -- see t6_enrichment).

    Returns:
        P[X >= k] for X ~ Hypergeometric(N, K, n).
    """
    lo = max(0, n - (N - K))
    hi = min(n, K)
    if k <= lo:
        return 1.0
    log_denom = math.lgamma(N + 1) - math.lgamma(n + 1) - math.lgamma(N - n + 1)
    total = 0.0
    for i in range(max(k, lo), hi + 1):
        total += math.exp(
            math.lgamma(K + 1)
            - math.lgamma(i + 1)
            - math.lgamma(K - i + 1)
            + math.lgamma(N - K + 1)
            - math.lgamma(n - i + 1)
            - math.lgamma(N - K - n + i + 1)
            - log_denom
        )
    return min(1.0, total)


class EnrichmentTermResult(NamedTuple):
    """One tested term of the T6 enrichment family."""

    term: str
    k: int  # query genes carrying the term
    K: int  # background genes carrying the term
    n: int  # query size
    N: int  # background size (the tested universe)
    enrichment_ratio: float  # (k / n) / (K / N)
    p_value: float
    q_value: float  # Benjamini-Hochberg adjusted, across tested terms


class T6Result(NamedTuple):
    """The T6 enrichment family."""

    terms: List[EnrichmentTermResult]
    n_terms_tested: int
    n_terms_dropped: int  # terms absent from the background (K == 0)
    background_size: int
    query_size: int


def t6_enrichment(
    query_size: int,
    background_size: int,
    terms: Sequence[Tuple[str, int, int]],
) -> T6Result:
    """Run the pre-registered T6 enrichment family.

    One upper-tail hypergeometric test per term, Benjamini-Hochberg
    across the tested terms at q = 0.05 (section 5.4). The background
    is the tested universe, not the whole genome: background_size is a
    required argument with no default, and it travels with every result
    row so the reported number of background genes (the T6 assumption
    check) cannot be lost.

    Args:
        query_size: number of recovered loci tested (n).
        background_size: the tested-universe size (N). Required, no
            default: stating the background is the difference between a
            valid and an invalid enrichment analysis (section 5.2).
        terms: (term_id, k, K) per term -- query hits and background
            hits. Terms with K == 0 carry no evidence and are dropped
            from the family; the drop count is reported (section 5.4).

    Returns:
        The tested family with per-term ratios, p-values and q-values.

    Raises:
        ValueError: on an input-contract violation (non-positive sizes,
            query larger than background, a term count outside its
            margins, or a duplicate term id).
    """
    if not isinstance(query_size, int) or not isinstance(background_size, int):
        raise ValueError("sizes must be integers")
    if query_size <= 0 or background_size <= 0:
        raise ValueError("sizes must be positive")
    if query_size > background_size:
        raise ValueError("the query cannot exceed the tested universe")
    seen: set = set()
    kept: List[Tuple[str, int, int]] = []
    dropped = 0
    for term, k, K in terms:
        if term in seen:
            raise ValueError(f"duplicate term {term!r}")
        seen.add(term)
        if not (isinstance(k, int) and isinstance(K, int)) or k < 0 or K < 0:
            raise ValueError(f"term {term!r}: counts must be non-negative integers")
        if k > query_size:
            raise ValueError(f"term {term!r}: k exceeds the query size")
        if K > background_size:
            raise ValueError(f"term {term!r}: K exceeds the background size")
        if k > K:
            raise ValueError(f"term {term!r}: query hits exceed background hits")
        if K == 0:
            dropped += 1
            continue
        kept.append((term, k, K))
    p_values = [hypergeometric_sf(k, K, query_size, background_size) for _, k, K in kept]
    q_values = benjamini_hochberg(p_values)
    rows = [
        EnrichmentTermResult(
            term=term,
            k=k,
            K=K,
            n=query_size,
            N=background_size,
            enrichment_ratio=(k / query_size) / (K / background_size),
            p_value=p,
            q_value=q,
        )
        for (term, k, K), p, q in zip(kept, p_values, q_values)
    ]
    return T6Result(
        terms=rows,
        n_terms_tested=len(rows),
        n_terms_dropped=dropped,
        background_size=background_size,
        query_size=query_size,
    )


# --------------------------------------------------------------------------
# T7 -- ortholog retention against each gastropod reference.
# --------------------------------------------------------------------------


class RetentionTableResult(NamedTuple):
    """One reference of the T7 retention family."""

    reference: str
    a: int  # retained in both
    b: int  # in Aplysia only
    c: int  # in the reference only
    d: int  # in neither
    expected: List[List[float]]  # the assumption-check expected counts
    odds_ratio: Optional[float]  # None when the descriptive route is taken
    p_value: Optional[float]  # None when the descriptive route is taken
    q_value: Optional[float]  # BH across tested references; None if descriptive
    descriptive_only: bool


def t7_ortholog_retention(
    tables: Sequence[Tuple[str, int, int, int, int]],
) -> List[RetentionTableResult]:
    """Run the pre-registered T7 retention comparisons.

    Fisher's exact test (two-sided, probability ordering) on each 2x2
    retention table, with the Benjamini-Hochberg adjustment across the
    per-reference family at q = 0.05 (section 5.4: all pairwise taxon
    comparisons). The expected counts of every table are computed and
    reported (the T7 assumption check). A table with a zero margin
    carries no information -- every assignment of its free cell gives
    the same table -- and takes the pre-registered fallback: the counts
    are reported descriptively and no p-value is computed.

    Args:
        tables: (reference, a, b, c, d) per gastropod reference, with
            a = orthogroups retained in both, b = in Aplysia only,
            c = in the reference only, d = in neither.

    Returns:
        One result per reference, in the input order.

    Raises:
        ValueError: on an input-contract violation (negative or
            non-integer cells, a duplicate reference, or an empty
            family).
    """
    if not tables:
        raise ValueError("no tables")
    seen: set = set()
    tested: List[Tuple[int, float]] = []  # (result index, p) for BH
    results: List[RetentionTableResult] = []
    for reference, a, b, c, d in tables:
        if reference in seen:
            raise ValueError(f"duplicate reference {reference!r}")
        seen.add(reference)
        for cell in (a, b, c, d):
            if not isinstance(cell, int) or isinstance(cell, bool) or cell < 0:
                raise ValueError(f"{reference!r}: cells must be non-negative integers")
        expected = expected_counts([[a, b], [c, d]])
        margins_zero = (a + b == 0) or (c + d == 0) or (a + c == 0) or (b + d == 0)
        if margins_zero:
            results.append(
                RetentionTableResult(
                    reference=reference,
                    a=a, b=b, c=c, d=d,
                    expected=expected,
                    odds_ratio=None,
                    p_value=None,
                    q_value=None,
                    descriptive_only=True,
                )
            )
            continue
        outcome = fisher_exact_2x2(a, b, c, d)
        tested.append((len(results), outcome.p_value))
        results.append(
            RetentionTableResult(
                reference=reference,
                a=a, b=b, c=c, d=d,
                expected=expected,
                odds_ratio=outcome.odds_ratio,
                p_value=outcome.p_value,
                q_value=None,  # filled in below
                descriptive_only=False,
            )
        )
    q_values = benjamini_hochberg([p for _, p in tested])
    for (index, _), q in zip(tested, q_values):
        row = results[index]
        results[index] = row._replace(q_value=q)
    return results
