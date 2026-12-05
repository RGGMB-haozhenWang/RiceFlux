"""Exploratory public-panel contrasts with source-group fixed intercepts.

Each endpoint fits y = group intercept + beta * ALT on observed homozygotes.
Only strata with both REF and ALT at that endpoint contribute. Classical OLS
inference assumes independent, homoscedastic residuals; source intercepts do
not adjust kinship or other within-source population structure. These are
associations, not causal effects. Callers control variant batch size.
"""
import numpy as np
from scipy.stats import t


def scan_binary(reference, alternate, phenotypes, groups, minimum=10):
    """Return variant x endpoint statistics for ALT/ALT minus REF/REF.

    Boolean masks must mark only observed homozygous calls, never imputed or
    missing calls. NaN phenotypes are omitted separately at each endpoint.
    Counts and group counts include only informative strata. At least
    ``minimum`` subjects of each genotype are required across those strata.
    Inference uses pooled residual variance and N - groups - 1 degrees of
    freedom, with two-sided Student-t p values and 95% confidence intervals.
    Untested statistics are NaN; a zero residual variance retains its effect
    but has no SE/CI/p. This status also covers unavailable residual degrees
    of freedom when a caller lowers the minimum to one.
    """
    reference = np.asarray(reference)
    alternate = np.asarray(alternate)
    phenotypes = np.asarray(phenotypes, dtype=np.float64)
    groups = np.asarray(groups)
    if (reference.ndim != 2 or alternate.shape != reference.shape
            or reference.dtype != np.bool_ or alternate.dtype != np.bool_):
        raise ValueError('reference and alternate must be matching 2D boolean masks')
    if np.any(reference & alternate):
        raise ValueError('reference and alternate masks must be disjoint')
    if phenotypes.ndim != 2 or phenotypes.shape[0] != reference.shape[0]:
        raise ValueError('phenotypes must be subjects x endpoints on the same subject axis')
    if np.any(np.isinf(phenotypes)):
        raise ValueError('phenotypes may contain NaN missing values, but not infinity')
    if (groups.ndim != 1 or groups.size != reference.shape[0]
            or any(not isinstance(g, (str, np.str_)) or not g for g in groups)):
        raise ValueError('groups must contain one nonempty source-group string per subject')
    if isinstance(minimum, (bool, np.bool_)) or not isinstance(minimum, (int, np.integer)) or minimum < 1:
        raise ValueError('minimum must be a positive integer')

    shape = (reference.shape[1], phenotypes.shape[1])
    result = {name: np.zeros(shape, dtype=np.int64)
              for name in ('target_n', 'control_n', 'n_groups')}
    result.update({name: np.full(shape, np.nan) for name in
                   ('effect', 'se', 'ci_lower', 'ci_upper', 'p_value')})
    result['status'] = np.full(shape, 'no_within_group_overlap', dtype='<U26')
    sxx, sxy, syy = (np.zeros(shape) for _ in range(3))

    for group in np.unique(groups):
        rows = groups == group
        y = phenotypes[rows]
        observed = ~np.isnan(y)
        observed_n = observed.sum(axis=0)
        # Center before squaring to preserve precision for large source offsets.
        center = np.divide(np.nansum(y, axis=0), observed_n,
                           out=np.zeros(y.shape[1]), where=observed_n > 0)
        y = np.where(observed, y - center, 0.)
        a = alternate[rows].astype(np.float64).T
        r = reference[rows].astype(np.float64).T
        valid = observed.astype(np.float64)
        na, nr = a @ valid, r @ valid
        informative = (na > 0) & (nr > 0)
        n = na + nr
        inv_n = np.divide(1., n, out=np.zeros(shape), where=informative)
        ya, yr = a @ y, r @ y
        y2 = y * y
        group_syy = a @ y2 + r @ y2 - (ya + yr) ** 2 * inv_n
        sxx += np.where(informative, na * nr * inv_n, 0.)
        sxy += np.where(informative, (ya * nr - yr * na) * inv_n, 0.)
        syy += np.where(informative, group_syy, 0.)
        result['target_n'] += np.where(informative, na, 0).astype(np.int64)
        result['control_n'] += np.where(informative, nr, 0).astype(np.int64)
        result['n_groups'] += informative

    overlap = result['n_groups'] > 0
    enough = overlap & (result['target_n'] >= minimum) & (result['control_n'] >= minimum)
    result['status'][overlap] = 'low_count'
    result['status'][enough] = 'zero_residual_variance'
    beta = np.divide(sxy, sxx, out=np.zeros(shape), where=overlap)
    result['effect'][enough] = beta[enough]
    explained = sxy * beta
    residual = syy - explained
    # Exact fits can leave small cancellation error in sufficient statistics.
    tolerance = 64 * np.finfo(float).eps * np.maximum(np.abs(syy), np.abs(explained))
    if np.any(enough & (residual < -tolerance)):
        raise FloatingPointError('negative residual sum of squares beyond rounding tolerance')
    df = result['target_n'] + result['control_n'] - result['n_groups'] - 1
    tested = enough & (df > 0) & (residual > tolerance)
    se = np.sqrt(residual[tested] / df[tested] / sxx[tested])
    result['se'][tested] = se
    width = t.ppf(.975, df[tested]) * se
    result['ci_lower'][tested] = beta[tested] - width
    result['ci_upper'][tested] = beta[tested] + width
    result['p_value'][tested] = 2 * t.sf(np.abs(beta[tested] / se), df[tested])
    result['status'][tested] = 'tested'
    return result


def bh(p):
    """Benjamini-Hochberg adjustment over all finite entries, preserving NaNs."""
    p = np.asarray(p, dtype=np.float64)
    if np.any(np.isinf(p)) or np.any((p < 0) | (p > 1)):
        raise ValueError('p values must be in [0, 1] or NaN')
    adjusted = np.full(p.shape, np.nan)
    finite = np.flatnonzero(np.isfinite(p))
    order = np.argsort(p.flat[finite], kind='stable')
    ranked = finite[order]
    q = p.flat[ranked] * finite.size / np.arange(1, finite.size + 1)
    adjusted.flat[ranked] = np.minimum(1., np.minimum.accumulate(q[::-1])[::-1])
    return adjusted
