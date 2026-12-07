"""Finite, synthetic T03 cases. Expected scores never call the application scorer."""

import json
from dataclasses import replace
from fractions import Fraction
from functools import cache
from itertools import combinations, product
from pathlib import Path

import pytest

from scheduling.domain import Metrics
from scheduling.solver import NumericLimitError, solve_candidates


def oracle(m):
    def spread(row):
        return max(row, default=0) - min(row, default=0)

    def variability(row):
        return sum((a - b) ** 2 for a, b in combinations(row, 2))

    def weekly(rows):
        gaps = [spread(row) for row in rows]
        return max(gaps, default=0), sum(gaps), sum(map(variability, rows))

    def unmet(rows, targets):
        gaps = [
            max(0, target - count)
            for row, goals in zip(rows, targets, strict=True)
            for count, target in zip(row, goals, strict=True)
        ]
        return sum(gaps), sum(x * x for x in gaps)

    def deviation(rows, targets):
        devs = [
            abs(count - target)
            for row, goals in zip(rows, targets, strict=True)
            for count, target in zip(row, goals, strict=True)
        ]
        return sum(devs), sum(x * x for x in devs)

    ratios = [Fraction(h, c) for h, c in zip(m.hours, m.capacities, strict=True) if c]
    weekly_singles = [x for row in m.weekly_singles for x in row]
    return (
        spread(m.singles), variability(m.singles), spread(ratios), variability(ratios),
        max(weekly_singles, default=0), sum(x * x for x in weekly_singles),
        *unmet(m.late, m.late_targets), *deviation(m.ac, m.ac_targets), *weekly(m.ac),
        *unmet(m.early, m.early_targets), *weekly((*m.ab, *m.bc)), sum(m.singles),
    )


def blank_metrics(capacities):
    zeros = (0,) * len(capacities)
    rows = (zeros, zeros)
    goals = ((3,) * len(capacities),) * 2
    return Metrics(
        singles=zeros, hours=zeros, capacities=capacities, weekly_singles=rows,
        late=rows, ac=rows, early=rows, bc=rows, ab=rows,
        late_targets=goals, ac_targets=goals, early_targets=goals,
    )


def assert_optimal(candidates):
    expected = min(map(oracle, candidates))
    result = solve_candidates(candidates)
    assert result["status"] == "OPTIMAL"
    assert result["proven_prefix"] == 19
    assert result["score"] == expected
    assert oracle(candidates[result["selected"]]) == expected


def test_exhaust_two_staff_two_days():
    # Each day covers A, B and C with one of the three pairs per person.
    # Artificial payroll lengths deliberately give each pattern different minutes.
    base = blank_metrics((690, 810))
    candidates = []
    for first0, first1, second0, second1 in product(("AB", "AC", "BC"), repeat=4):
        roster = ((first0, first1), (second0, second1))
        if any(set(a + b) != set("ABC") for a, b in zip(*roster, strict=True)):
            continue

        def counts(match):
            return (tuple(sum(match(p) for p in staff) for staff in roster),)

        pattern_minutes = {"AB": 370, "AC": 415, "BC": 305}
        goals = ((1, 1),)
        candidates.append(replace(
            base, hours=tuple(sum(pattern_minutes[p] for p in staff) for staff in roster),
            weekly_singles=((0, 0),), late=counts(lambda p: "C" in p),
            ac=counts(lambda p: p == "AC"), early=counts(lambda p: p == "AB"),
            ab=counts(lambda p: p == "AB"), bc=counts(lambda p: p == "BC"),
            late_targets=goals, ac_targets=goals, early_targets=goals,
        ))
    assert len(candidates) == 36
    assert_optimal(candidates)


@cache
def priority_witnesses():
    """Construct a pair with identical prefixes for each component from raw counts."""
    base = blank_metrics((3, 3, 3))
    by_field = {
        "singles": (0, 1, 18), "hours": (2, 3), "weekly_singles": (4, 5),
        "late": (6, 7), "ac": (8, 9, 10, 11, 12), "early": (13, 14),
        "bc": (15, 16, 17),
    }
    pairs = {}
    for field, layers in by_field.items():
        width = 3 if field in {"hours", "singles"} else 6
        seen = {layer: {} for layer in layers}
        for values in product(range(4), repeat=width):
            field_value = values if width == 3 else (values[:3], values[3:])
            item = replace(base, **{field: field_value})
            score = oracle(item)
            for layer in layers:
                first, previous = seen[layer].setdefault(score[:layer], (score[layer], item))
                if first != score[layer]:
                    pairs.setdefault(layer, sorted((previous, item), key=oracle, reverse=True))
            if all(layer in pairs for layer in layers):
                break
    assert sorted(pairs) == list(range(19))
    return pairs


@pytest.mark.parametrize("layer", range(19), ids=lambda i: f"priority-{i+1}")
def test_higher_priority_decides_result(layer):
    worse, better = priority_witnesses()[layer]
    assert oracle(worse)[:layer] == oracle(better)[:layer]
    assert oracle(worse)[layer] > oracle(better)[layer]
    assert_optimal((worse, better))


EXPERIMENTS = json.loads(
    (Path(__file__).resolve().parent / "fixtures/tiny_cases.json").read_text()
)["synthetic_bound_experiments"]


@pytest.mark.parametrize("case", EXPERIMENTS, ids=lambda case: case["name"])
def test_recorded_numeric_bounds(case):
    base = blank_metrics(tuple(case["capacity_minutes"]))
    candidates = [replace(base, hours=tuple(h)) for h in case["candidate_hours"]]
    assert_optimal(sorted(candidates, key=oracle, reverse=True))


@pytest.mark.parametrize("case", [c for c in EXPERIMENTS if c["legacy_status"] == "MODEL_NUMERIC_LIMIT"],
                         ids=lambda case: case["name"])
def test_same_ratio_spread_needs_exact_dispersion(case):
    base = blank_metrics(tuple(case["capacity_minutes"]))
    minutes = list(case["candidate_hours"][0])
    ratios = [Fraction(h, c) for h, c in zip(minutes, base.capacities, strict=True)]
    interior = next(i for i, r in enumerate(ratios) if min(ratios) < r < max(ratios))
    original = replace(base, hours=tuple(minutes))
    minutes[interior] += 1
    changed = replace(base, hours=tuple(minutes))
    assert oracle(original)[:3] == oracle(changed)[:3]
    assert oracle(original)[3] != oracle(changed)[3]
    assert_optimal(sorted((original, changed), key=oracle, reverse=True))


def test_numeric_limit_stops_explicitly():
    base = blank_metrics((10_000_001, 10_000_003))
    candidates = [replace(base, hours=(10_000_000, 0)), replace(base, hours=(0, 10_000_000))]
    with pytest.raises(NumericLimitError, match="MODEL_NUMERIC_LIMIT"):
        solve_candidates(candidates)


@pytest.mark.parametrize("staff_count", (4, 5))
def test_three_person_shift_with_four_or_five_available_staff(staff_count):
    """Synthetic single slot, not a clinic roster or a full-month policy test."""
    base = blank_metrics((7440, 8880, 9840, 10320, 11280)[:staff_count])
    candidates = []
    for assigned in combinations(range(staff_count), 3):
        singles = tuple(int(i in assigned) for i in range(staff_count))
        candidates.append(replace(base, singles=singles, hours=tuple(181 * n for n in singles),
                                  weekly_singles=(singles, (0,) * staff_count)))
    assert len(candidates) == (4 if staff_count == 4 else 10)
    assert_optimal(candidates)


def test_two_sided_ac_deviation_prevents_all_two_and_upward_equalization():
    zeros = (0, 0, 0, 0, 0)
    base = Metrics(
        singles=zeros,
        hours=(480,) * 5,
        capacities=(480,) * 5,
        weekly_singles=(zeros,),
        late=((3, 3, 3, 3, 3),),
        ac=((1, 1, 1, 1, 1),),
        early=((2, 2, 2, 2, 2),),
        bc=((2, 2, 2, 2, 2),),
        ab=((2, 2, 2, 2, 2),),
        late_targets=((3, 3, 3, 3, 3),),
        ac_targets=((1, 1, 1, 1, 1),),
        early_targets=((2, 2, 2, 2, 2),),
    )
    all_one = base
    all_two = replace(base, ac=((2, 2, 2, 2, 2),), bc=((1, 1, 1, 1, 1),))
    two_excess = replace(base, ac=((2, 2, 1, 1, 1),))
    three_one = replace(base, ac=((3, 1, 1, 1, 1),))

    # [1,1,1,1,1] strictly beats [2,2,2,2,2] even though both have L11 spread=0.
    assert_optimal((all_two, all_one))
    # When excess is unavoidable, [2,2,1,1,1] beats both [3,1,1,1,1] (L10) and [2,2,2,2,2] (L09).
    assert_optimal((all_two, three_one, two_excess))

