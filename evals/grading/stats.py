"""Exact Clopper-Pearson binomial confidence intervals using pure Python stdlib."""

from __future__ import annotations

import math


def _binom_cdf_le(k: int, n: int, p: float) -> float:
    """P(X <= k) for X ~ Binomial(n, p)."""
    if p <= 0.0:
        return 1.0
    if p >= 1.0:
        return 1.0 if k >= n else 0.0
    total = 0.0
    log_p = math.log(p)
    log_q = math.log(1.0 - p)
    for i in range(0, k + 1):
        log_pmf = math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * log_p + (n - i) * log_q
        total += math.exp(log_pmf)
    return min(1.0, total)


def _binom_sf_ge(k: int, n: int, p: float) -> float:
    """P(X >= k) for X ~ Binomial(n, p)."""
    if k <= 0:
        return 1.0
    if p <= 0.0:
        return 0.0
    if p >= 1.0:
        return 1.0 if k <= n else 0.0
    total = 0.0
    log_p = math.log(p)
    log_q = math.log(1.0 - p)
    for i in range(k, n + 1):
        log_pmf = math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * log_p + (n - i) * log_q
        total += math.exp(log_pmf)
    return min(1.0, total)


def clopper_pearson_ci(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """Computes exact two-sided (1 - alpha) Clopper-Pearson confidence interval in [0.0, 1.0]."""
    if n < 0 or k < 0 or k > n:
        raise ValueError(f"Invalid binomial counts: k={k}, n={n}")
    if n == 0:
        return (0.0, 1.0)

    half_alpha = alpha / 2.0

    # Lower bound: find p such that P(X >= k | p) = alpha / 2
    if k == 0:
        lower = 0.0
    else:
        lo, hi = 0.0, 1.0
        for _ in range(80):
            mid = 0.5 * (lo + hi)
            if _binom_sf_ge(k, n, mid) < half_alpha:
                lo = mid
            else:
                hi = mid
        lower = 0.5 * (lo + hi)

    # Upper bound: find p such that P(X <= k | p) = alpha / 2
    if k == n:
        upper = 1.0
    else:
        lo, hi = 0.0, 1.0
        for _ in range(80):
            mid = 0.5 * (lo + hi)
            if _binom_cdf_le(k, n, mid) < half_alpha:
                hi = mid
            else:
                lo = mid
        upper = 0.5 * (lo + hi)

    return (round(lower, 6), round(upper, 6))


def format_proportion(k: int, n: int, alpha: float = 0.05) -> str:
    """Formats k/n with exact Clopper-Pearson 95% CI (never bare percentages)."""
    if n == 0:
        return "0/0 [0.0%, 100.0%]"
    lo, hi = clopper_pearson_ci(k, n, alpha=alpha)
    return f"{k}/{n} [{lo * 100:.1f}%, {hi * 100:.1f}%]"
