"""Layer 4 verification: Go/No-Go quantitative gate aggregating Layer 1–3 evidence (CPF-REQ-031-L4).

Prerequisites (all required):
  - 2026-12-02-verify-infeasible-boundary-diagnostics/layer1-report.json
  - 2026-12-02-verify-pairwise-clinic-matrix/layer2-report.json
  - 2026-12-02-verify-random-leave-fuzz/layer3-report.json

Outputs:
  - openspec/changes/2026-12-02-verify-multi-clinic-go-no-go/go-no-go-report.json
  - openspec/changes/2026-12-02-verify-multi-clinic-go-no-go/go-no-go-report.md
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CHANGES_DIR = Path(__file__).resolve().parent.parent / "openspec" / "changes" / "archive"
L1_PATH = CHANGES_DIR / "2026-12-02-verify-infeasible-boundary-diagnostics" / "layer1-report.json"
L2_PATH = CHANGES_DIR / "2026-12-02-verify-pairwise-clinic-matrix" / "layer2-report.json"
L3_PATH = CHANGES_DIR / "2026-12-02-verify-random-leave-fuzz" / "layer3-report.json"
OUT_DIR = CHANGES_DIR / "2026-12-02-verify-multi-clinic-go-no-go"


def _percentile(values: list[float | int], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int((len(ordered) - 1) * pct)))
    return float(ordered[idx])


def _summarize_feasible(rows: list[dict[str, Any]]) -> dict[str, Any]:
    feas = [r for r in rows if r["status"] in ("OPTIMAL", "FEASIBLE")]
    infeas = [r for r in rows if r["status"] not in ("OPTIMAL", "FEASIBLE")]
    p16 = [r for r in feas if r["proven_prefix"] >= 16]
    p15 = [r for r in feas if r["proven_prefix"] >= 15]
    zero_gap = [r for r in feas if (r["late_gap"], r["ac_gap"], r["early_gap"]) == (0, 0, 0)]
    viols = sum(r["independent_violations"] for r in feas)
    infeas_with_diag = [r for r in infeas if r.get("diagnostics")]
    proven_vals = [r["proven_prefix"] for r in feas]
    elapsed_vals = [r["elapsed_s"] for r in feas]
    return {
        "total": len(rows),
        "feasible": len(feas),
        "infeasible": len(infeas),
        "independent_violations": viols,
        "infeasible_with_diag": len(infeas_with_diag),
        "proven_ge_16": len(p16),
        "proven_ge_16_pct": round(len(p16) / len(feas) * 100.0, 1) if feas else 0.0,
        "proven_ge_15": len(p15),
        "proven_ge_15_pct": round(len(p15) / len(feas) * 100.0, 1) if feas else 0.0,
        "zero_weekly_gap": len(zero_gap),
        "zero_weekly_gap_pct": round(len(zero_gap) / len(feas) * 100.0, 1) if feas else 0.0,
        "proven_p50": _percentile(proven_vals, 0.50),
        "proven_p90": _percentile(proven_vals, 0.90),
        "proven_min": min(proven_vals) if proven_vals else 0,
        "elapsed_p50": round(_percentile(elapsed_vals, 0.50), 2),
        "elapsed_p90": round(_percentile(elapsed_vals, 0.90), 2),
        "elapsed_p99": round(_percentile(elapsed_vals, 0.99), 2),
    }


def test_layer4_go_no_go_gate():
    assert L1_PATH.exists(), f"Missing prerequisite Layer 1 report: {L1_PATH}"
    assert L2_PATH.exists(), f"Missing prerequisite Layer 2 report: {L2_PATH}"
    assert L3_PATH.exists(), f"Missing prerequisite Layer 3 report: {L3_PATH}"

    l1 = json.loads(L1_PATH.read_text(encoding="utf-8"))
    l2 = json.loads(L2_PATH.read_text(encoding="utf-8"))
    l3 = json.loads(L3_PATH.read_text(encoding="utf-8"))

    l1_passed = sum(1 for r in l1 if r["passed"])
    l1_rate = round(l1_passed / len(l1) * 100.0, 1) if l1 else 0.0

    l2_sum = _summarize_feasible(l2)
    l2_std_shift = _summarize_feasible([r for r in l2 if r["calendar_shift"] != "UNEVEN_210_240_270"])
    l2_uneven_shift = _summarize_feasible([r for r in l2 if r["calendar_shift"] == "UNEVEN_210_240_270"])

    l3_sum = _summarize_feasible(l3)
    l3_by_arch = {
        arch: _summarize_feasible([r for r in l3 if r["archetype"] == arch])
        for arch in ("SMALL", "MEDIUM_CLINIC", "LARGE")
    }
    combined = _summarize_feasible(l2 + l3)

    hard_gates = {
        "zero_independent_violations": combined["independent_violations"] == 0,
        "layer1_infeasible_diag_100pct": l1_passed == len(l1) and len(l1) >= 7,
        "layer2_3_infeasible_diag_nonempty_100pct": combined["infeasible_with_diag"] == combined["infeasible"],
    }
    convergence_note = (
        "GO"
        if all(hard_gates.values()) and combined["proven_ge_16_pct"] >= 90.0
        else "CONDITIONAL_GO_BUDGET_OR_UNEVEN_SHIFT_TUNING_NEEDED"
        if all(hard_gates.values())
        else "NO_GO"
    )

    summary = {
        "verdict": convergence_note,
        "hard_gates": hard_gates,
        "layer1": {"total": len(l1), "passed": l1_passed, "pass_rate_pct": l1_rate},
        "layer2_all": l2_sum,
        "layer2_std_shift": l2_std_shift,
        "layer2_uneven_shift": l2_uneven_shift,
        "layer3_all": l3_sum,
        "layer3_by_archetype": l3_by_arch,
        "combined_l2_l3": combined,
    }

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "go-no-go-report.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    lines = [
        "# 多診所後端運算就緒 Go/No-Go 驗證總報表",
        "",
        f"- **綜合判定**：`{convergence_note}`",
        f"- **涵蓋總案例數**：Layer 1（{len(l1)}）＋ Layer 2（{len(l2)}）＋ Layer 3（{len(l3)}）＝ **{len(l1) + len(l2) + len(l3)} 組**",
        "",
        "## 一、硬門檻檢核（必須 100%）",
        "",
        "| 項目 | 實測結果 | 狀態 |",
        "|---|---|---|",
        f"| 獨立驗證 0 違規（Layer 2 + Layer 3 全部 {combined['feasible']} 組可行解） | {combined['independent_violations']} 違規 | {'PASS' if hard_gates['zero_independent_violations'] else 'FAIL'} |",
        f"| Layer 1 不可行邊界精準拒絕與診斷命中率 | {l1_passed}/{len(l1)}（{l1_rate}%） | {'PASS' if hard_gates['layer1_infeasible_diag_100pct'] else 'FAIL'} |",
        f"| Layer 2 + Layer 3 偶發無解診斷非空率 | {combined['infeasible_with_diag']}/{combined['infeasible']} | {'PASS' if hard_gates['layer2_3_infeasible_diag_nonempty_100pct'] else 'FAIL'} |",
        "",
        "## 二、收斂層數、週目標達成與耗時統計",
        "",
        "| 分群 | 總數 | 可行 / 無解 | `proven>=16` | `proven>=15` | 週目標 `0/0/0` | `proven` P50 / min | 耗時 P50 / P90 (s) |",
        "|---|---:|---|---|---|---|---|---|",
    ]
    rows_for_md = [
        ("Layer 2 全部（12–22s 預算）", l2_sum),
        ("  ├─ Layer 2 標準均等班長（240分）", l2_std_shift),
        ("  └─ Layer 2 非均等班長（210/240/270分）", l2_uneven_shift),
        ("Layer 3 隨機休假 Fuzz 全部（S/M 10s, L 60s）", l3_sum),
        ("  ├─ SMALL（N=3/4人，10s）", l3_by_arch["SMALL"]),
        ("  ├─ MEDIUM_CLINIC（N=3/5人+小兒固定班，10s）", l3_by_arch["MEDIUM_CLINIC"]),
        ("  └─ LARGE（N=4/6人 & N=5/8人，60s）", l3_by_arch["LARGE"]),
        ("**Layer 2 + Layer 3 合計**", combined),
    ]
    for label, s in rows_for_md:
        lines.append(
            f"| {label} | {s['total']} | {s['feasible']} / {s['infeasible']} | "
            f"{s['proven_ge_16']}/{s['feasible']} ({s['proven_ge_16_pct']}%) | "
            f"{s['proven_ge_15']}/{s['feasible']} ({s['proven_ge_15_pct']}%) | "
            f"{s['zero_weekly_gap']}/{s['feasible']} ({s['zero_weekly_gap_pct']}%) | "
            f"{s['proven_p50']:g} / {s['proven_min']} | {s['elapsed_p50']} / {s['elapsed_p90']} |"
        )

    low_conv = [
        r for r in (l2 + l3)
        if r["status"] in ("OPTIMAL", "FEASIBLE") and r["proven_prefix"] < 15
    ]
    lines += [
        "",
        f"## 三、低收斂案例清單（`proven_prefix < 15`，共 {len(low_conv)} 組）",
        "",
        "| 編號 | 規模 | 預算(s) | 已證層 | 週目標缺口(晚/AC/早) | 備註 |",
        "|---|---|---:|---:|---|---|",
    ]
    for r in low_conv[:20]:
        note = r.get("calendar_shift") or r.get("archetype") or ""
        if r.get("role_structure"):
            note = f"{r['role_structure']} / {r['leave_profile']} / {r['calendar_shift']}"
        lines.append(
            f"| {r['case_id']} | N={r['n']}/{r['staff']} | {r['budget_s']} | {r['proven_prefix']}/19 | "
            f"{r['late_gap']}/{r['ac_gap']}/{r['early_gap']} | {note} |"
        )

    (OUT_DIR / "go-no-go-report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Enforce all hard gates in pytest
    assert hard_gates["zero_independent_violations"], "Hard gate failed: independent violations > 0"
    assert hard_gates["layer1_infeasible_diag_100pct"], "Hard gate failed: Layer 1 diagnostics < 100%"
    assert hard_gates["layer2_3_infeasible_diag_nonempty_100pct"], "Hard gate failed: infeasible without diagnostics"
