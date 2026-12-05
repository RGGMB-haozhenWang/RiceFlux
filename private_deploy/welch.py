"""Exact two-sided Welch 95% interval; SciPy is needed only when computing."""
import math


def welch_interval(variance_mean_a, n_a, variance_mean_b, n_b):
    """Return Welch-Satterthwaite df and 95% radius from variances of means."""
    from scipy.stats import t as student_t

    se2 = variance_mean_a + variance_mean_b
    df = se2**2 / (variance_mean_a**2/(n_a-1) + variance_mean_b**2/(n_b-1))
    return df, math.sqrt(se2) * float(student_t.ppf(0.975, df))
