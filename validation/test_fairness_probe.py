from dataclasses import replace
from fractions import Fraction
from functools import lru_cache
from itertools import product

import pytest

from fairness_probe import Metrics, NumericLimitError, score, solve_candidates


def fixture():
    return Metrics(
        singles=(1, 3), hours=(240, 480), capacities=(480, 960),
        weekly_singles=((1, 2), (0, 1)),
        late=((1, 3), (2, 2)), ac=((1, 0), (0, 1)),
        early=((1, 1), (0, 2)), bc=((0, 2), (2, 0)), ab=((1, 0), (0, 2)),
        late_targets=((3, 3), (3, 3)), ac_targets=((1, 1), (1, 1)),
        early_targets=((2, 2), (2, 2)),
    )


def test_all_nineteen_components_against_hand_calculation():
    # Weekly singles: 1²+2²+0²+1²=6; BC/AB ranges: 2+2+1+2=7.
    assert score(fixture()) == (2, 4, 0, 0, 2, 6, 4, 6, 2, 2, 1, 2, 2, 4, 6, 2, 7, 13, 4)


@pytest.mark.parametrize("index", range(19))
def test_lexicographic_order_does_not_trade_higher_for_lower(index):
    first, second = priority_witnesses()[index]
    first_score, second_score = score(first), score(second)
    assert first_score[:index] == second_score[:index]
    assert first_score[index] != second_score[index]
    # Put the worse candidate first to prevent a trivial "always first" pass.
    better, worse = sorted((first, second), key=score)
    result = solve_candidates((worse, better))
    assert result["selected"] == 1
    assert result["score"] == score(better)


@lru_cache(maxsize=1)
def priority_witnesses():
    """Synthetic metric states isolate each objective, not real schedules."""
    zeros, targets = ((0, 0, 0),) * 2, ((3, 3, 3),) * 2
    base = Metrics(
        singles=(0, 0, 0), hours=(0, 0, 0), capacities=(3, 3, 3),
        weekly_singles=zeros, late=zeros, ac=zeros, early=zeros, bc=zeros, ab=zeros,
        late_targets=targets, ac_targets=targets, early_targets=targets,
    )
    groups = {"singles": (0, 1, 18), "hours": (2, 3), "weekly_singles": (4, 5),
              "late": (6, 7), "ac": (8, 9, 10, 11, 12), "early": (13, 14), "bc": (15, 16, 17)}
    found = {}
    for field, indices in groups.items():
        seen = {index: {} for index in indices}
        size = 3 if field in ("singles", "hours") else 6
        for values in product(range(4), repeat=size):
            value = values if size == 3 else (values[:3], values[3:])
            candidate = replace(base, **{field: value})
            vector = score(candidate)
            for index in indices:
                key = vector[:index]
                earlier = seen[index].get(key)
                if earlier is not None and earlier[0] != vector[index]:
                    found.setdefault(index, (earlier[1], candidate))
                else:
                    seen[index][key] = (vector[index], candidate)
            if all(index in found for index in indices):
                break
    assert set(found) == set(range(19)), f"Missing isolated priorities: {set(range(19)) - set(found)}"
    return found


def test_ratio_is_exact_and_zero_capacity_is_excluded_only_from_ratio():
    m = replace(fixture(), hours=(1, 1), capacities=(3, 7))
    assert score(m)[2:4] == (Fraction(4, 21), Fraction(16, 441))
    zero = replace(fixture(), hours=(0, 480), capacities=(0, 960))
    assert score(zero)[2:4] == (0, 0)
    assert score(zero)[0] == 2
    with pytest.raises(ValueError, match="capacity"):
        score(replace(zero, hours=(1, 480)))


def tiny_schedules():
    """Exhaust all 3**4 two-staff/two-day AB/AC/BC schedules.

    Each shift must have at least one full-time worker. Weekly targets fixed
    at one AC plus one other late; these experiments check objectives, not
    the production calendar/leave/hard-constraint implementation.
    """
    patterns = ("AB", "AC", "BC")
    for flat in product(patterns, repeat=4):
        rows = (flat[:2], flat[2:])
        if any(any(not any(shift in rows[e][d] for e in range(2)) for shift in "ABC") for d in range(2)):
            continue
        def counts(predicate):
            return (tuple(sum(predicate(p) for p in row) for row in rows),)
        yield Metrics(
            singles=(0, 0), hours=(960, 960), capacities=(960, 1200),
            weekly_singles=((0, 0),), late=counts(lambda p: "C" in p),
            ac=counts(lambda p: p == "AC"), early=counts(lambda p: p == "AB"),
            bc=counts(lambda p: p == "BC"), ab=counts(lambda p: p == "AB"),
            late_targets=((2, 2),), ac_targets=((1, 1),), early_targets=((0, 0),),
        )


@pytest.mark.parametrize("candidates", [tuple(tiny_schedules()), (fixture(), replace(fixture(), singles=(2, 2)))])
def test_cp_sat_matches_exhaustive_exact_reference(candidates):
    expected = min(score(candidate) for candidate in candidates)
    result = solve_candidates(candidates)
    assert result["status"] == "OPTIMAL"
    assert result["proven_prefix"] == 19
    assert result["score"] == expected
    assert score(candidates[result["selected"]]) == expected


def test_solver_prioritizes_monthly_singles_over_hours_and_total_singles():
    worse = replace(fixture(), singles=(0, 1), weekly_singles=((0, 1), (0, 0)), hours=(480, 480))
    better = replace(fixture(), singles=(2, 2), weekly_singles=((1, 1), (1, 1)), hours=(0, 960))
    result = solve_candidates((worse, better))
    assert result["selected"] == 1
    assert result["score"][18] == 4


def test_rounding_percentages_cannot_hide_ratio_fairness():
    base = replace(fixture(), singles=(0, 0), weekly_singles=((0, 0), (0, 0)), capacities=(10001, 10001))
    worse = replace(base, hours=(5000, 5001))
    better = replace(base, hours=(5000, 5000))
    assert solve_candidates((worse, better))["selected"] == 1


def test_realistic_five_staff_units_do_not_need_raw_minute_lcm_squares():
    m = Metrics(
        singles=(0,) * 5, hours=(7680, 8160, 8640, 9120, 9600),
        capacities=(7680, 8160, 8640, 9120, 9600),
        weekly_singles=((0,) * 5,), late=((3,) * 5,), ac=((1,) * 5,),
        early=((2,) * 5,), bc=((2,) * 5,), ab=((2,) * 5,),
        late_targets=((3,) * 5,), ac_targets=((1,) * 5,), early_targets=((2,) * 5,),
    )
    assert solve_candidates((m,))["score"][2:4] == (0, 0)


def test_numeric_limit_is_a_model_limit_not_infeasibility_or_rounding():
    base = replace(fixture(), capacities=(2**61 - 1, 2**61 - 3), hours=(1, 2))
    with pytest.raises(NumericLimitError, match="MODEL_NUMERIC_LIMIT"):
        solve_candidates((base, replace(base, hours=(2, 1))))


def test_monthly_numeric_limits_are_explicit_and_not_reported_as_infeasible():
    from inspect_bounds import inspect

    outcomes = {case["name"]: case["status"] for case in inspect()["synthetic_bound_experiments"]}
    assert outcomes == {
        "five_staff_four_hour_units": "OPTIMAL",
        "five_staff_half_day_capacities": "OPTIMAL",
        "five_staff_half_hour_units": "OPTIMAL",
        "five_staff_one_minute_units": "MODEL_NUMERIC_LIMIT",
        "eight_staff_half_day_capacities": "MODEL_NUMERIC_LIMIT",
    }
