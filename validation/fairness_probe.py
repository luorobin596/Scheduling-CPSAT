"""Objective-only experiment, not the production scheduling engine."""

from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations
from math import gcd, lcm
from time import monotonic

from ortools.sat.python import cp_model


@dataclass(frozen=True)
class Metrics:
    singles: tuple[int, ...]
    hours: tuple[int, ...]
    capacities: tuple[int, ...]
    weekly_singles: tuple[tuple[int, ...], ...]
    late: tuple[tuple[int, ...], ...]
    ac: tuple[tuple[int, ...], ...]
    early: tuple[tuple[int, ...], ...]
    bc: tuple[tuple[int, ...], ...]
    ab: tuple[tuple[int, ...], ...]
    late_targets: tuple[tuple[int, ...], ...]
    ac_targets: tuple[tuple[int, ...], ...]
    early_targets: tuple[tuple[int, ...], ...]


class NumericLimitError(ValueError):
    pass


def score(metrics):
    """Pure Python oracle: no calls to the CP-SAT objective builder."""
    def spread(values):
        return max(values, default=0) - min(values, default=0)

    def dispersion(values):
        return len(values) * sum(v * v for v in values) - sum(values) ** 2

    def deficit_summary(actual, targets):
        deficits = [max(0, target - value) for row, goals in zip(actual, targets, strict=True)
                    for value, target in zip(row, goals, strict=True)]
        return sum(deficits), sum(v * v for v in deficits)

    ratios = []
    for hours, capacity in zip(metrics.hours, metrics.capacities, strict=True):
        if capacity < 0 or hours < 0 or (capacity == 0 and hours != 0):
            raise ValueError("Invalid capacity or normal hours")
        if capacity:
            ratios.append(Fraction(hours, capacity))
    singles = [v for row in metrics.weekly_singles for v in row]
    ac_spreads = [spread(row) for row in metrics.ac]
    other_spreads = [spread(row) for row in (*metrics.bc, *metrics.ab)]
    return (
        spread(metrics.singles), dispersion(metrics.singles),
        spread(ratios), dispersion(ratios), max(singles, default=0),
        sum(v * v for v in singles),
        *deficit_summary(metrics.late, metrics.late_targets),
        *deficit_summary(metrics.ac, metrics.ac_targets),
        max(ac_spreads, default=0), sum(ac_spreads),
        sum(dispersion(row) for row in metrics.ac),
        *deficit_summary(metrics.early, metrics.early_targets),
        max(other_spreads, default=0), sum(other_spreads),
        sum(dispersion(row) for row in (*metrics.bc, *metrics.ab)),
        sum(metrics.singles),
    )


def solve_candidates(candidates):
    """Select a candidate by independently encoded CP-SAT objectives.

    The table contains only raw per-person metrics, never oracle scores.
    This proves the objective encoding on finite sets; it does not construct
    legal real-month schedules, targets, capacities or pre-rest selections.
    """
    if not candidates:
        raise ValueError("No candidates")
    reference = candidates[0]
    for candidate in candidates:
        for hours, capacity in zip(candidate.hours, candidate.capacities, strict=True):
            if capacity < 0 or hours < 0 or (capacity == 0 and hours != 0):
                raise ValueError("Invalid capacity or normal hours")
        for field in ("capacities", "late_targets", "ac_targets", "early_targets"):
            if getattr(candidate, field) != getattr(reference, field):
                raise ValueError("Capacities and targets must be fixed before optimization")
    model = cp_model.CpModel()
    bounds = {}
    safe_limit = (1 << 62) - 1
    counter = 0

    def checked(value):
        if value < 0 or value > safe_limit:
            raise NumericLimitError("MODEL_NUMERIC_LIMIT: exact integer bound exceeds safe range")
        return value

    def variable(low, high, label):
        nonlocal counter
        checked(abs(low))
        checked(abs(high))
        counter += 1
        var = model.new_int_var(low, high, f"{label}_{counter}")
        bounds[var.index] = (low, high)
        return var

    def add_sum(values, label):
        values = list(values)
        low = sum(bounds[v.index][0] for v in values)
        high = checked(sum(bounds[v.index][1] for v in values))
        total = variable(low, high, label)
        model.add(total == sum(values))
        return total

    def maximum(values, label):
        values = list(values)
        if not values:
            return variable(0, 0, label)
        result = variable(max(bounds[v.index][0] for v in values),
                          max(bounds[v.index][1] for v in values), label)
        model.add_max_equality(result, values)
        return result

    def spread(values):
        if len(values) < 2:
            return variable(0, 0, "zero_spread")
        high = maximum(values, "maximum")
        low = variable(min(bounds[v.index][0] for v in values),
                       min(bounds[v.index][1] for v in values), "minimum")
        model.add_min_equality(low, values)
        result = variable(0, bounds[high.index][1] - bounds[low.index][0], "spread")
        model.add(result == high - low)
        return result

    def squared(value):
        low, high = bounds[value.index]
        result = variable(0, checked(max(abs(low), abs(high)) ** 2), "square")
        model.add_multiplication_equality(result, [value, value])
        return result

    def dispersion(values):
        # Q = sum over unordered pairs (x_i-x_j)^2, exactly equivalent
        # to N*sum(x_i^2)-sum(x_i)^2, with smaller intermediate bounds.
        squares = []
        for first, second in combinations(values, 2):
            low = bounds[first.index][0] - bounds[second.index][1]
            high = bounds[first.index][1] - bounds[second.index][0]
            difference = variable(low, high, "difference")
            model.add(difference == first - second)
            squares.append(squared(difference))
        return add_sum(squares, "dispersion")

    # Exact unit reduction cancels a shared time quantum before LCM scaling.
    quantum = 0
    for capacity in reference.capacities:
        quantum = gcd(quantum, capacity)
    for candidate in candidates:
        for hours in candidate.hours:
            quantum = gcd(quantum, hours)
    quantum = quantum or 1
    scaled_capacities = [c // quantum for c in reference.capacities if c]
    denominator = lcm(*scaled_capacities)
    columns = []

    def raw_vector(field, row=None, transform=lambda v: v):
        raw = [getattr(c, field) if row is None else getattr(c, field)[row] for c in candidates]
        if len({len(values) for values in raw}) != 1:
            raise ValueError("Metric dimensions differ")
        result = []
        for index in range(len(raw[0])):
            values = [transform(values[index]) for values in raw]
            if any(not isinstance(v, int) or v < 0 for v in values):
                raise ValueError("Metrics must be nonnegative integers")
            var = variable(min(values), max(values), field)
            columns.append((var, values))
            result.append(var)
        return result

    def raw_matrix(field):
        if any(len(getattr(c, field)) != len(getattr(reference, field)) for c in candidates):
            raise ValueError("Week dimensions differ")
        return [raw_vector(field, row) for row in range(len(getattr(reference, field)))]

    monthly = raw_vector("singles")
    hours = raw_vector("hours", transform=lambda value: value // quantum)
    ratios = []
    for hour, capacity in zip(hours, reference.capacities, strict=True):
        if capacity:
            coefficient = checked(denominator // (capacity // quantum))
            low, high = bounds[hour.index]
            ratio = variable(low * coefficient, checked(high * coefficient), "ratio")
            model.add(ratio == hour * coefficient)
            ratios.append(ratio)
    weekly_singles = raw_matrix("weekly_singles")
    late, ac, early, bc, ab = (raw_matrix(field) for field in ("late", "ac", "early", "bc", "ab"))
    selected = variable(0, len(candidates) - 1, "selected")
    model.add_allowed_assignments([selected, *(v for v, _ in columns)],
                                 [[i, *(values[i] for _, values in columns)] for i in range(len(candidates))])

    def deficits(rows, targets):
        result = []
        for row, goals in zip(rows, targets, strict=True):
            for value, target in zip(row, goals, strict=True):
                gap = variable(0, target, "deficit")
                model.add_max_equality(gap, [0, target - value])
                result.append(gap)
        return [add_sum(result, "total_deficits"), add_sum((squared(v) for v in result), "deficit_squares")]

    all_weekly_singles = [v for row in weekly_singles for v in row]
    ac_ranges = [spread(row) for row in ac]
    other_ranges = [spread(row) for row in (*bc, *ab)]
    objectives = [
        spread(monthly), dispersion(monthly), spread(ratios), dispersion(ratios),
        maximum(all_weekly_singles, "maximum_singles"),
        add_sum((squared(v) for v in all_weekly_singles), "weekly_single_squares"),
        *deficits(late, reference.late_targets), *deficits(ac, reference.ac_targets),
        maximum(ac_ranges, "maximum_ac_spread"), add_sum(ac_ranges, "ac_spreads"),
        add_sum((dispersion(row) for row in ac), "ac_dispersions"),
        *deficits(early, reference.early_targets),
        maximum(other_ranges, "maximum_other_spread"), add_sum(other_ranges, "other_spreads"),
        add_sum((dispersion(row) for row in (*bc, *ab)), "other_dispersions"),
        add_sum(monthly, "total_singles"),
    ]
    validation_error = model.validate()
    if validation_error:
        raise NumericLimitError(f"MODEL_NUMERIC_LIMIT: model validation: {validation_error}")
    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = 20261118
    deadline = monotonic() + 10
    prefix = 0
    status = cp_model.UNKNOWN
    for objective in objectives:
        remaining = deadline - monotonic()
        if remaining <= 0:
            break
        solver.parameters.max_time_in_seconds = remaining
        model.minimize(objective)
        status = solver.solve(model)
        if status != cp_model.OPTIMAL:
            break
        model.add(objective == solver.value(objective))
        prefix += 1
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return {"status": solver.status_name(status), "proven_prefix": prefix, "selected": None, "score": None}
    # Decode the CP-SAT objective values, not the Python oracle's result.
    encoded = [Fraction(solver.value(v)) for v in objectives]
    encoded[2] /= denominator
    encoded[3] /= denominator**2
    return {"status": "OPTIMAL" if prefix == 19 else "FEASIBLE", "proven_prefix": prefix,
            "selected": solver.value(selected), "score": tuple(encoded),
            "time_quantum": quantum, "ratio_denominator": denominator}
