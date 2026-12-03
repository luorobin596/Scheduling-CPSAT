"""Ratio range and dispersion, encoded as most-significant-first CP objectives."""

from dataclasses import dataclass
from itertools import combinations
from math import gcd, lcm
from typing import Any

BASE = 1024
SINGLE_TERM_OBJ_LIMIT = 10**14
TABLE_SQUARE_LIMIT = 64


@dataclass(frozen=True)
class RatioPairTerm:
    diff_var: Any
    unit_scale: int
    orig_max_abs: int


@dataclass(frozen=True)
class RatioDispersionHandle:
    denominator: int
    pairs: tuple[RatioPairTerm, ...]

    def build_dispersion_objective(
        self,
        model,
        variable,
        *,
        spread_raw: int,
        checked=None,
    ) -> list[Any]:
        """Build exact L04 dispersion objective tightened by proven L03 spread_raw."""
        if not self.pairs or spread_raw <= 0:
            for pair in self.pairs:
                model.add(pair.diff_var == 0)
            return [variable(0, 0, "zero_ratio_dispersion")]

        squares: list[tuple[int, Any, int]] = []
        total_upper = 0
        for pair in self.pairs:
            # Since |r_i - r_j| <= max(r) - min(r) = spread_raw / denominator,
            # |diff_ij| * unit_scale <= spread_raw is a 100% mathematically equivalent implied bound.
            max_abs = min(pair.orig_max_abs, spread_raw // pair.unit_scale)
            if max_abs == 0:
                model.add(pair.diff_var == 0)
                continue
            model.add_linear_constraint(pair.diff_var, -max_abs, max_abs)
            sq_bound = max_abs * max_abs
            square = variable(0, sq_bound, "pair_square")
            if max_abs <= TABLE_SQUARE_LIMIT:
                model.add_allowed_assignments(
                    [pair.diff_var, square],
                    [(d, d * d) for d in range(-max_abs, max_abs + 1)],
                )
            else:
                model.add_multiplication_equality(square, [pair.diff_var, pair.diff_var])
            weight = pair.unit_scale * pair.unit_scale
            squares.append((weight, square, sq_bound))
            total_upper += weight * sq_bound

        if not squares:
            return [variable(0, 0, "zero_ratio_dispersion")]

        if total_upper <= SINGLE_TERM_OBJ_LIMIT:
            if checked is not None:
                checked(total_upper)
            disp_var = variable(0, total_upper, "ratio_dispersion")
            model.add(disp_var == sum(w * sq for w, sq, _ in squares))
            return [disp_var]

        return digits(model, variable, squares, total_upper, checked=checked)


def digits(model, variable, terms, upper, checked=None):
    """Represent sum(coefficient * nonnegative variable) using signed carries.

    Each column is normalized modulo BASE. The zero boundary carries and
    digit domains make the representation unique, even for negative terms.
    terms are (signed coefficient, variable, variable upper bound).
    """
    width = max(1, (upper.bit_length() + 9) // 10,
                max(((abs(c).bit_length() + 9) // 10 for c, _, _ in terms), default=0))
    carry = carry_bound = 0
    result = []
    for k in range(width):
        coefficients = [((abs(c) >> (10 * k)) % BASE) * (1 if c >= 0 else -1)
                        for c, _, _ in terms]
        total_bound = carry_bound + sum(abs(a) * high for a, (_, _, high)
                                        in zip(coefficients, terms))
        if checked is not None:
            checked(total_bound)
        digit = variable(0, BASE - 1, "digit")
        carry_bound = (total_bound + BASE - 1) // BASE
        following = variable(-carry_bound, carry_bound, "carry") if k + 1 < width else 0
        model.add(carry + sum(a * v for a, (_, v, _) in zip(coefficients, terms))
                  == digit + BASE * following)
        carry = following
        result.append(digit)
    return result[::-1]


def ratio_objectives(model, variable, hours, capacities, bounds, checked=None, *, lazy_dispersion: bool = False):
    entries = [(h, c, bounds[h.index][1]) for h, c in zip(hours, capacities, strict=True) if c]
    denominator = lcm(*(c for _, c, _ in entries))
    if len(entries) < 2:
        zero = variable(0, 0, "zero_ratio")
        handle = RatioDispersionHandle(denominator=denominator, pairs=())
        if lazy_dispersion:
            return [zero], [zero], denominator, handle
        return [zero], [zero], denominator

    extrema = []
    for label in ("min", "max"):
        flags = [model.new_bool_var(label) for _ in entries]
        model.add_exactly_one(flags)
        extrema.append(flags)

    squares = []
    pair_terms: list[RatioPairTerm] = []
    for (i, (h, c, hi)), (j, (g, d, hj)) in combinations(enumerate(entries), 2):
        common = gcd(c, d)
        a, b = d // common, c // common
        orig_max_abs = max(hj * b, hi * a)
        diff = variable(-hj * b, hi * a, "pair_difference")
        model.add(diff == a * h - b * g)
        for flag in (extrema[0][i], extrema[1][j]):
            model.add(diff <= 0).only_enforce_if(flag)
        for flag in (extrema[1][i], extrema[0][j]):
            model.add(diff >= 0).only_enforce_if(flag)
        unit_scale = denominator // (c * a)
        pair_terms.append(RatioPairTerm(diff_var=diff, unit_scale=unit_scale, orig_max_abs=orig_max_abs))
        if not lazy_dispersion:
            bound = orig_max_abs ** 2
            square = variable(0, bound, "pair_square")
            model.add_multiplication_equality(square, [diff, diff])
            squares.append((unit_scale ** 2, square, bound))

    terms = []
    for flags, sign in zip(extrema, (-1, 1)):
        for flag, (h, c, high) in zip(flags, entries):
            value = variable(0, high, "extreme_hours")
            model.add(value == h).only_enforce_if(flag)
            model.add(value == 0).only_enforce_if(~flag)
            terms.append((sign * (denominator // c), value, high))
    spread_bound = max(high * (denominator // c) for _, c, high in entries)
    spread_digits = digits(model, variable, terms, spread_bound, checked=checked)

    if lazy_dispersion:
        handle = RatioDispersionHandle(denominator=denominator, pairs=tuple(pair_terms))
        return spread_digits, [], denominator, handle

    return (
        spread_digits,
        digits(model, variable, squares, sum(c * h for c, _, h in squares), checked=checked),
        denominator,
    )
