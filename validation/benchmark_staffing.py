"""Run from repository root with PYTHONPATH=src:. Output is JSON Lines."""

import argparse
import json
from time import monotonic

from scheduling.backfill import apply_month_backfill
from scheduling.snapshots import verify_protection
from scheduling.solver import optimize_normal_month
from tests.staffing_matrix_helpers import verify_feasible_result
from tests.test_staffing_certification import FUZZ_CASES, _build_fuzz_config


def run(case, budget, joint, ac_only=False, ac_priority=False):
    label, arch, n, staff, mode, seed = case
    cfg = _build_fuzz_config(n, staff, mode, seed)
    start = monotonic()
    result = optimize_normal_month(
        cfg,
        joint=joint,
        ac_priority=ac_priority,
        seed=0,
        total_budget_seconds=budget,
        stop_after_layer=(11 if ac_priority else 10) if ac_only else None,
    )
    final = apply_month_backfill(result, seed=0)
    info = result.extra_info or {}
    row = {
        "case": label,
        "arch": arch,
        "seed": seed,
        "joint": joint,
        "ac_only": ac_only,
        "ac_priority": ac_priority,
        "budget": budget,
        "seconds": round(monotonic() - start, 3),
        "normal": result.status,
        "prefix": result.proven_prefix,
        "extra": info.get("status"),
        "bounds": [x.layer for x in result.layers if x.by_bound],
        "layers": [round(x.elapsed_seconds, 4) for x in result.layers],
        "extra_layers": info.get("layers"),
    }
    if result.metrics:
        verify_feasible_result(final, label)
        errors = verify_protection(
            result.month_input, final.normal_snapshot, {"backfill": info}
        )
        if errors:
            raise ValueError(errors)
        m = result.metrics
        ac = [
            (a, t)
            for values, targets in zip(m.ac, m.ac_targets, strict=True)
            for a, t in zip(values, targets, strict=True)
        ]
        row.update(
            person_weeks=len(ac),
            ac2=sum(a == 2 for a, t in ac),
            ac_over=sum(a > t for a, t in ac),
            ac_under=sum(a < t for a, t in ac),
            ac_max=max((a for a, t in ac), default=0),
            ac2_target1=sum(a == 2 and t == 1 for a, t in ac),
            scores=list(map(str, result.score)),
            extras=sorted(
                s.backfill_minutes
                for s in final.final_snapshot.staff_summaries
                if result.month_input.rest_plans[s.staff_id].rest_dates
            ),
            doubles=sum(
                x.tier == "DOUBLE" for x in final.final_snapshot.backfill_steps
            ),
        )
    return row


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--budget", type=float, default=60)
    models = parser.add_mutually_exclusive_group()
    models.add_argument("--legacy", action="store_true")
    models.add_argument("--ac-priority", action="store_true")
    parser.add_argument(
        "--ac-only",
        action="store_true",
        help="Diagnostic only: stop after AC deviation and squared deviation",
    )
    parser.add_argument("--samples", type=int, default=16)
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--arch", nargs="+")
    args = parser.parse_args()
    for i in range(args.start, args.samples + 1):
        for label, arch, n, staff, mode, seed in FUZZ_CASES:
            if not label.endswith("-01") or (args.arch and arch not in args.arch):
                continue
            case = (label[:-2] + f"{i:02d}", arch, n, staff, mode, seed + i - 1)
            print(
                json.dumps(
                    run(
                        case,
                        args.budget,
                        not args.legacy,
                        args.ac_only,
                        args.ac_priority,
                    )
                ),
                flush=True,
            )
