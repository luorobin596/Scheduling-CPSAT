"""Ratio range and dispersion, encoded as most-significant-first CP objectives."""

from itertools import combinations
from math import gcd, lcm

BASE = 1024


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


def ratio_objectives(model, variable, hours, capacities, bounds, checked=None):
    entries = [(h, c, bounds[h.index][1]) for h, c in zip(hours, capacities, strict=True) if c]
    denominator = lcm(*(c for _, c, _ in entries))
    if len(entries) < 2:
        zero = variable(0, 0, "zero_ratio")
        return [zero], [zero], denominator

    extrema = []
    for label in ("min", "max"):
        flags = [model.new_bool_var(label) for _ in entries]
        model.add_exactly_one(flags)
        extrema.append(flags)

    squares = []
    for (i, (h, c, hi)), (j, (g, d, hj)) in combinations(enumerate(entries), 2):
        common = gcd(c, d)
        a, b = d // common, c // common
        diff = variable(-hj * b, hi * a, "pair_difference")
        model.add(diff == a * h - b * g)
        for flag in (extrema[0][i], extrema[1][j]):
            model.add(diff <= 0).only_enforce_if(flag)
        for flag in (extrema[1][i], extrema[0][j]):
            model.add(diff >= 0).only_enforce_if(flag)
        bound = max(hj * b, hi * a) ** 2
        square = variable(0, bound, "pair_square")
        model.add_multiplication_equality(square, [diff, diff])
        squares.append(((denominator // (c * a)) ** 2, square, bound))

    terms = []
    for flags, sign in zip(extrema, (-1, 1)):
        for flag, (h, c, high) in zip(flags, entries):
            value = variable(0, high, "extreme_hours")
            model.add(value == h).only_enforce_if(flag)
            model.add(value == 0).only_enforce_if(~flag)
            terms.append((sign * (denominator // c), value, high))
    spread_bound = max(high * (denominator // c) for _, c, high in entries)
    return (digits(model, variable, terms, spread_bound, checked=checked),
            digits(model, variable, squares, sum(c * h for c, _, h in squares), checked=checked), denominator)
