"""Certificates from a proven prefix and fixed dimensions only."""

from fractions import Fraction
from math import gcd


def _balanced(total, count, cost):
    # For a discrete convex cost, moving one unit from a larger to a
    # smaller entry cannot increase cost while their difference exceeds one.
    if not count:
        return 0
    q, r = divmod(total, count)
    return (count - r) * cost(q) + r * cost(q + 1)


def _dispersion(width, n):
    # Sum over unordered pairs of squared distances. Keep the two endpoints,
    # relax every interior value to its nearest integer midpoint.
    return width**2 + max(0, n - 2) * ((width**2 + 1) // 2)


def normal_lower_bound(prefix, metrics, *, ac_priority=False):
    """No distribution, opportunity or target from the incumbent is assumed fixed."""
    layer = len(prefix) + 1
    if ac_priority:
        if layer == 10:
            return 0  # No excess is always a lower bound, even with fixed AC days.
        if layer == 11:
            return _balanced(prefix[8], sum(map(len, metrics.ac)), lambda x: x * x)
        if layer >= 12:
            layer += 2  # L12..17 use the original L14..19 bounds.
    n = len(metrics.singles)
    if layer == 2:
        return _dispersion(prefix[0], n)
    if layer == 4:
        # Continuous midpoint relaxation on nonzero-capacity ratios.
        return Fraction(sum(c > 0 for c in metrics.capacities), 2) * prefix[2] ** 2
    if layer == 6:
        return prefix[4] ** 2
    if layer in (8, 10, 15):
        rows = {8: metrics.late, 10: metrics.ac, 15: metrics.early}[layer]
        return _balanced(prefix[-1], sum(map(len, rows)), lambda x: x * x)
    if layer in (12, 17):
        return prefix[-1]
    if layer in (13, 18):
        rows = len(metrics.ac)
        if layer == 18:
            rows = (
                sum(map(len, metrics.other_patterns))
                if metrics.other_patterns is not None
                else len(metrics.bc) + len(metrics.ab)
            )
        maximum, total = prefix[-2:]
        # At least one row has the proven maximum. The remaining widths
        # have fixed sum. _dispersion is discrete convex in width.
        return _dispersion(maximum, n) + _balanced(
            total - maximum, max(0, rows - 1), lambda w: _dispersion(w, n)
        )
    if layer == 19 and prefix[4] <= 1:
        # The monthly and weekly counters count exactly the same singles.
        return prefix[5]
    return 0


def leximin_upper_bound(rank, index, paid_minutes, sorted_caps=None):
    """v3 uses order statistics of personal ceilings, v2 a proven total."""
    if sorted_caps is not None:
        # Componentwise upper bounds remain upper bounds after sorting.
        return sorted_caps[index]
    unit = gcd(*paid_minutes)
    remaining = rank[0] - sum(rank[1:index])
    return remaining // ((len(rank) - index) * unit) * unit
