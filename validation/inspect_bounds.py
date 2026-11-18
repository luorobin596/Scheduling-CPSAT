"""Record host versions and synthetic objective-bound experiments."""

import importlib.metadata
import json
import platform
import sqlite3
from dataclasses import replace
from pathlib import Path

from fairness_probe import Metrics, NumericLimitError, solve_candidates


def inspect():
    cases = [
        ("five_staff_four_hour_units", [32, 34, 36, 38, 40], 240, 10),
        ("five_staff_half_day_capacities", [31, 37, 41, 43, 47], 240, 10),
        ("five_staff_half_hour_units", [31, 37, 41, 43, 47], 30, 250),
        ("five_staff_one_minute_units", [31, 37, 41, 43, 47], 1, 8000),
        ("eight_staff_half_day_capacities", [29, 31, 37, 41, 43, 47, 49, 53], 240, 10),
    ]
    outcomes = []
    for name, units, quantum, work_units in cases:
        n = len(units)
        zeros = ((0,) * n,)
        base = Metrics(
            singles=(0,) * n, capacities=tuple(u * 240 for u in units),
            hours=(0,) * n, weekly_singles=zeros, late=zeros, ac=zeros,
            early=zeros, bc=zeros, ab=zeros,
            late_targets=zeros, ac_targets=zeros, early_targets=zeros,
        )
        # Both states have hours aligned to the proposed payroll quantum.
        first = replace(base, hours=tuple(quantum * (work_units + i) for i in range(n)))
        second = replace(base, hours=tuple(quantum * (work_units + 1 + i) for i in range(n)))
        result = {"name": name, "capacity_minutes": list(base.capacities),
                  "payroll_quantum": quantum, "candidate_hours": [list(first.hours), list(second.hours)]}
        try:
            solved = solve_candidates((first, second))
            result.update({"status": solved["status"], "proven_prefix": solved["proven_prefix"],
                           "time_quantum": solved["time_quantum"], "ratio_denominator": solved["ratio_denominator"]})
        except NumericLimitError as error:
            result.update({"status": "MODEL_NUMERIC_LIMIT", "reason": str(error)})
        outcomes.append(result)
    return {
        "platform": platform.platform(), "architecture": platform.machine(),
        "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
        "packages": {name: importlib.metadata.version(name) for name in
                     ("ortools", "fastapi", "pydantic", "httpx", "pytest", "playwright", "pytest-playwright", "jinja2")},
        "synthetic_bound_experiments": outcomes,
        "limitations": ["No real clinic inputs", "No real-month hard-constraint model",
                        "No frontend or browser/PDF execution", "No authentication or deployment tests"],
    }


if __name__ == "__main__":
    data = inspect()
    destination = Path(__file__).with_name("environment.json")
    destination.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(data, indent=2, ensure_ascii=False))
