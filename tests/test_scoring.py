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


def test_ac_two_sided_deviation_penalizes_over_target_and_blocks_upward_equalization():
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
    two_excess_spread = replace(base, ac=((2, 2, 1, 1, 1),))
    concentrated_excess = replace(base, ac=((3, 1, 1, 1, 1),))

    # L09-L10: [1,1,1,1,1] has deviation (0, 0), strictly beating [2,2,2,2,2] (5, 5).
    assert score(all_one)[8:10] == (0, 0)
    assert score(all_two)[8:10] == (5, 5)
    assert score(all_one) < score(all_two)

    # Forced excess >= 7: [2,2,1,1,1] has L09=2, L10=2, beating both [3,1,1,1,1] (2, 4) and [2,2,2,2,2] (5, 5).
    assert score(two_excess_spread)[8:10] == (2, 2)
    assert score(concentrated_excess)[8:10] == (2, 4)
    assert score(two_excess_spread) < score(concentrated_excess) < score(all_two)

    # Late (L07-L08) and early (L14-L15) remain one-sided deficits (over-target stays 0).
    over_late_early = replace(base, late=((4, 4, 3, 3, 3),), early=((3, 2, 2, 2, 2),))
    assert score(over_late_early)[6:8] == (0, 0)
    assert score(over_late_early)[13:15] == (0, 0)

