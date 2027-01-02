"""In-memory 17 vs 14 objective experiment. Use separate processes, never threads."""

import argparse
import json
from contextlib import ExitStack
from dataclasses import replace
from time import monotonic
from unittest.mock import patch

from scheduling import scoring, solver
from scheduling.backfill import apply_month_backfill
from scheduling.bounds import normal_lower_bound
from scheduling.snapshots import verify_protection
from tests.staffing_matrix_helpers import verify_feasible_result
from tests.test_staffing_certification import FUZZ_CASES, _build_fuzz_config


def project(items):
    if len(items) != 17:
        raise ValueError("Expected v3 objectives")
    return (*items[:13], items[-1])


def without_patterns(stack):
    # Change only the search. The independent verifier still sees the complete
    # configuration and measures BC and AB, including during joint backfill.
    build = solver._ObjectiveBuilder.build_objectives

    def reduced(self, **kwargs):
        assert not kwargs["other_rows"]
        groups, denominator = build(self, **kwargs)
        return project(groups), denominator

    def bound(prefix, metrics, *, ac_priority):
        if len(prefix) == 13:
            # L14 is now total monthly involuntary singles.
            return prefix[5] if prefix[4] <= 1 else 0
        return normal_lower_bound(prefix, metrics, ac_priority=ac_priority)

    def patterns(config):
        late, early, ac, _ = scoring.pattern_sets(config)
        return late, early, ac, ()

    def reduced_score(metrics, *, ac_priority):
        return project(scoring.score(metrics, ac_priority=ac_priority))

    for attr, fn in (
        ("_pattern_sets", patterns),
        ("objective_names", lambda flag: project(scoring.objective_names(flag))),
        ("independent_score", reduced_score),
        ("normal_lower_bound", bound),
    ):
        stack.enter_context(patch.object(solver, attr, fn))
    stack.enter_context(
        patch.object(solver._ObjectiveBuilder, "build_objectives", reduced)
    )


def compare_case(cfg, label, count, budget):
    with ExitStack() as stack:
        if count == 14:
            without_patterns(stack)
        start = monotonic()
        result = solver.optimize_normal_month(
            cfg, joint=True, ac_priority=True, seed=0, total_budget_seconds=budget
        )
    info = result.extra_info or {}
    row = {
        "case": label,
        "count": count,
        "budget": budget,
        "status": result.status,
        "prefix": result.proven_prefix,
        "saturday_proven": result.saturday_pair_proven,
        "extra": info.get("status"),
        "times": [round(x.elapsed_seconds, 3) for x in result.layers],
        "by_bound": [x.layer for x in result.layers if x.by_bound],
    }
    if result.metrics is None:
        return row
    m = result.metrics
    scores = scoring.score(m, ac_priority=True)
    audit = result
    if count == 14:
        assert result.score == project(scores)
        # Verify assignments using v3's full metrics without claiming any
        # proof beyond the shared prefix for this temporary audit snapshot.
        audit = replace(
            result,
            score=scores,
            proven_prefix=min(result.proven_prefix, 13),
            saturday_pair_proven=False,
        )
    final = apply_month_backfill(audit, seed=0)
    row["seconds"] = round(monotonic() - start, 3)
    verify_feasible_result(final, label)
    errors = verify_protection(
        result.month_input, final.normal_snapshot, {"backfill": info}
    )
    if errors:
        raise ValueError(errors)
    assert len(result.layers) == count
    assert result.layers[-1].name == "monthly_singles_total"
    assert len(m.other_patterns) == 2
    row.update(
        scores=list(map(str, scores)),
        bc=m.bc,
        ab=m.ab,
        sat=result.saturday_pair_count,
        ac2=sum(a == 2 for values in m.ac for a in values),
        ac3plus=sum(a >= 3 for values in m.ac for a in values),
        normal_hours=sum(m.hours) / 60,
        extras=sorted(
            s.backfill_minutes / 60
            for s in final.final_snapshot.staff_summaries
            if result.month_input.rest_plans[s.staff_id].rest_dates
        ),
        doubles=sum(x.tier == "DOUBLE" for x in final.final_snapshot.backfill_steps),
        extra_layers=info.get("layers"),
    )
    return row


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("count", type=int, choices=(14, 17))
    parser.add_argument("--budget", type=float, default=60)
    parser.add_argument("--samples", type=int, nargs="+", default=[9])
    parser.add_argument("--arch", nargs="+")
    args = parser.parse_args()
    for sample in args.samples:
        for label, arch, n, staff, mode, seed in FUZZ_CASES:
            if not label.endswith("-01") or (args.arch and arch not in args.arch):
                continue
            case = label[:-2] + f"{sample:02d}"
            cfg = _build_fuzz_config(n, staff, mode, seed + sample - 1)
            print(
                json.dumps(compare_case(cfg, case, args.count, args.budget)), flush=True
            )
