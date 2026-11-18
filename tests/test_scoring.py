from dataclasses import replace
from fractions import Fraction
from tests.test_solver_oracle import priority_witnesses, oracle

import pytest

from scheduling.domain import Metrics
from scheduling.scoring import score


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
    worse, better = priority_witnesses()[index]
    assert score(worse) == oracle(worse)
    assert score(better) == oracle(better)
    assert score(better) < score(worse)


def test_ratio_is_exact_and_zero_capacity_is_excluded_only_from_ratio():
    m = replace(fixture(), hours=(1, 1), capacities=(3, 7))
    assert score(m)[2:4] == (Fraction(4, 21), Fraction(16, 441))
    zero = replace(fixture(), hours=(0, 480), capacities=(0, 960))
    assert score(zero)[2:4] == (0, 0)
    assert score(zero)[0] == 2
    with pytest.raises(ValueError, match="capacity"):
        score(replace(zero, hours=(1, 480)))
