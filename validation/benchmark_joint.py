"""Run one anonymized worker benchmark per process, with a saved input JSON on stdin."""

import argparse
import json
import resource
import sys
from time import monotonic

from scheduling.snapshots import (
    MODEL_VERSION,
    deserialize_final_snapshot,
    deserialize_normal_snapshot,
    reconstruct_month_input,
    verify_final_snapshot,
    verify_protection,
)
from scheduling.worker import solve_run_worker


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--legacy", action="store_true")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--budget-ms", type=int, default=60000)
    args = parser.parse_args()
    snapshot = json.load(sys.stdin)
    snapshot["modelVersion"] = "comfort-cpsat-v1" if args.legacy else MODEL_VERSION
    snapshot["solverConfig"].update(seed=args.seed, budgetMs=args.budget_ms)
    events = []

    class Collector:
        def put(self, event):
            events.append(event)

    start = monotonic()
    solve_run_worker(
        dict(inputSnapshot=snapshot, seed=args.seed, budgetMs=args.budget_ms),
        Collector(),
    )
    elapsed = monotonic() - start
    usage = resource.getrusage(resource.RUSAGE_SELF)
    event = events[-1]
    info = event.get("solverInfo", {})
    result = dict(
        version=snapshot["modelVersion"],
        seed=args.seed,
        elapsed=elapsed,
        cpu=usage.ru_utime + usage.ru_stime,
        peakKiB=usage.ru_maxrss,
        status=event["type"],
        prefix=info.get("provenPrefix"),
        layers=info.get("layers"),
        extra=(info.get("backfill") or {}).get("status"),
    )
    if event["type"] == "final_result":
        mi = reconstruct_month_input(snapshot, event["normalPayload"])
        normal = deserialize_normal_snapshot(event["normalPayload"])
        final = deserialize_final_snapshot(event["finalPayload"])
        errors = verify_final_snapshot(mi, normal, final) + verify_protection(
            mi, normal, info
        )
        if errors:
            raise ValueError(errors)
        numbers = {s.staff_id: s.employee_number or i for i, s in enumerate(mi.config.staff, 1)}
        result.update(
            hours=sorted(
                (numbers[x.staff_id], x.normal_minutes / 60, x.backfill_minutes / 60)
                for x in final.staff_summaries
            ),
            doubles=sum(x.tier == "DOUBLE" for x in final.backfill_steps),
            scores=list(map(str, normal.score)),
        )
    print(json.dumps(result))
    if event["type"] != "final_result":
        sys.exit(1)


if __name__ == "__main__":
    main()
