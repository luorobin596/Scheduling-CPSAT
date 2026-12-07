"""Pure versioned report data builder, Jinja2 HTML renderer, and Chromium PDF renderer (D-API-01 / D-API-10).

Strictly free of OR-Tools, SQLite, and FastAPI imports.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from fractions import Fraction
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Literal

from jinja2 import Environment, StrictUndefined

ReportTemplateVersion = Literal["report-1", "report-2", "report-3"]
DEFAULT_REPORT_TEMPLATE_VERSION: ReportTemplateVersion = "report-3"
WEEKDAY_LABELS: tuple[str, ...] = ("日", "一", "二", "三", "四", "五", "六")
DEFAULT_PASTEL_TINTS: dict[str, str] = {
    "personal": "#cfe2f3",
    "systemRest": "#d9ead3",
    "extra": "#d9ead3",
    "roleClosure": "#f4cccc",
    "clinicClosure": "#d9d9d9",
}
_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_SHIFT_LETTER_RE = re.compile(r"^([A-Z])(?:班|\b|$)|\(([A-Z])\)|（([A-Z])）")
_SOURCE_LABELS: dict[str, str] = {
    "FIXED": "固定班",
    "PERSONAL_REQUIRED": "個人指定班",
    "SUBSTITUTE": "代班",
    "NORMAL_SYSTEM": "正常班",
    "EXTRA_BACKFILL": "系統預排休回補",
}


class ReportRenderError(RuntimeError):
    """Raised when HTML or PDF report rendering fails."""


def _parse_safe_hex(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    trimmed = value.strip()
    return trimmed if _HEX_COLOR_RE.match(trimmed) else None


def _srgb_to_linear(channel: float) -> float:
    return channel / 12.92 if channel <= 0.03928 else ((channel + 0.055) / 1.055) ** 2.4


def _relative_luminance(hex_color: str) -> float:
    raw = hex_color[1:]
    full = "".join(ch * 2 for ch in raw) if len(raw) == 3 else raw
    r = _srgb_to_linear(int(full[0:2], 16) / 255.0)
    g = _srgb_to_linear(int(full[2:4], 16) / 255.0)
    b = _srgb_to_linear(int(full[4:6], 16) / 255.0)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def resolve_pastel_tint(source_colors: Mapping[str, Any] | None, key: str) -> str:
    candidate = _parse_safe_hex((source_colors or {}).get(key))
    if candidate is not None and _relative_luminance(candidate) >= 0.55:
        return candidate
    return DEFAULT_PASTEL_TINTS[key]


def resolve_role_text_color(role_id: str, role_text_colors: Mapping[str, Any] | None) -> str | None:
    """Default shift text color is black (None -> inherits #111827); only explicitly configured roles get a color."""
    return _parse_safe_hex((role_text_colors or {}).get(role_id))


def _infer_shift_slot_roles(
    pattern_mapping: Mapping[str, Any] | None,
    shifts: Sequence[Mapping[str, Any]],
) -> dict[str, str]:
    if not pattern_mapping:
        return {}
    valid = {str(s["shiftId"]) for s in shifts}
    roles: dict[str, str] = {}
    late = [list(map(str, p)) for p in pattern_mapping.get("late", ()) if isinstance(p, (list, tuple))]
    early = [list(map(str, p)) for p in pattern_mapping.get("early", ()) if isinstance(p, (list, tuple))]
    comb = [str(x) for x in pattern_mapping.get("combination", ()) if isinstance(x, str)]
    other = [list(map(str, p)) for p in pattern_mapping.get("other", ()) if isinstance(p, (list, tuple))]

    late_singles = [p[0] for p in late if len(p) == 1 and p[0] in valid]
    early_singles = [p[0] for p in early if len(p) == 1 and p[0] in valid]
    if late_singles:
        roles["C"] = late_singles[0]
    if len(comb) == 2 and all(sid in valid for sid in comb):
        if "C" in roles and roles["C"] in comb:
            other_id = next((sid for sid in comb if sid != roles["C"]), None)
            if other_id:
                roles["A"] = other_id
        else:
            roles["A"] = comb[0]
            roles.setdefault("C", comb[1])

    if len(early_singles) >= 2:
        roles.setdefault("A", early_singles[0])
        b_id = next((sid for sid in early_singles if sid != roles["A"]), None)
        if b_id:
            roles["B"] = b_id
    elif len(early_singles) == 1:
        only = early_singles[0]
        if only != roles.get("A"):
            paired_with_c = "C" in roles and any(
                len(p) == 2 and only in p and roles["C"] in p for p in other
            )
            shift_name = next((s.get("name") for s in shifts if str(s["shiftId"]) == only), None)
            if "A" in roles or paired_with_c or shift_name == "午":
                roles["B"] = only
            else:
                roles["A"] = only

    two_pairs = [p for p in (*early, *late, *other) if len(p) == 2 and all(sid in valid for sid in p)]
    if "B" not in roles:
        for pair in two_pairs:
            if "A" in roles and roles["A"] in pair:
                cand = next((sid for sid in pair if sid not in (roles.get("A"), roles.get("C"))), None)
                if cand:
                    roles["B"] = cand
                    break
            if "C" in roles and roles["C"] in pair:
                cand = next((sid for sid in pair if sid not in (roles.get("C"), roles.get("A"))), None)
                if cand:
                    roles["B"] = cand
                    break
    if "A" not in roles:
        for pair in [p for p in early if len(p) == 2 and all(sid in valid for sid in p)]:
            if "B" in roles and roles["B"] in pair:
                cand = next((sid for sid in pair if sid not in (roles.get("B"), roles.get("C"))), None)
                if cand:
                    roles["A"] = cand
                    break
    return roles


def build_shift_code_map(
    shifts: Sequence[Mapping[str, Any]],
    pattern_mapping: Mapping[str, Any] | None = None,
) -> tuple[list[Mapping[str, Any]], dict[str, str], dict[str, int]]:
    ordered = sorted(shifts, key=lambda s: (str(s.get("startTime", "")), str(s["shiftId"])))
    explicit: dict[str, str] = {}
    used: set[str] = set()

    for shift in ordered:
        sid = str(shift["shiftId"])
        match = _SHIFT_LETTER_RE.search(str(shift.get("name", "")).strip())
        letter = (match.group(1) or match.group(2) or match.group(3)) if match else None
        if letter and letter not in used:
            explicit[sid] = letter
            used.add(letter)

    inferred = _infer_shift_slot_roles(pattern_mapping, ordered)
    for slot in ("A", "B", "C"):
        sid = inferred.get(slot)
        if sid and sid not in explicit and slot not in used:
            explicit[sid] = slot
            used.add(slot)

    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    code_by_id: dict[str, str] = {}
    order_idx_by_id: dict[str, int] = {}
    next_idx = 0
    for idx, shift in enumerate(ordered):
        sid = str(shift["shiftId"])
        order_idx_by_id[sid] = idx
        if sid in explicit:
            code_by_id[sid] = explicit[sid]
        else:
            while next_idx < len(alphabet) and alphabet[next_idx] in used:
                next_idx += 1
            code = alphabet[next_idx] if next_idx < len(alphabet) else str(idx + 1)
            used.add(code)
            code_by_id[sid] = code
    return ordered, code_by_id, order_idx_by_id


def _sort_staff(members: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return sorted(
        members,
        key=lambda p: (
            p.get("employeeNumber") if isinstance(p.get("employeeNumber"), int) else sys.maxsize,
            str(p.get("name", "")),
            str(p["staffId"]),
        ),
    )


def _staff_label(person: Mapping[str, Any] | None, fallback_id: str) -> str:
    if person is None:
        return fallback_id
    num = person.get("employeeNumber")
    name = str(person.get("name", fallback_id))
    return f"#{num} {name}" if isinstance(num, int) else name


def format_hours_value(minutes: int) -> str:
    if minutes == 0:
        return "0"
    if minutes % 60 == 0:
        return str(minutes // 60)
    return f"{minutes / 60:.2f}".rstrip("0").rstrip(".")


def format_hours_breakdown(normal_minutes: int, backfill_minutes: int) -> str:
    normal_str = format_hours_value(normal_minutes)
    if backfill_minutes > 0:
        return f"{normal_str} + {format_hours_value(backfill_minutes)}"
    return normal_str


def format_attainment(normal_minutes: int, capacity_minutes: int) -> dict[str, Any]:
    if capacity_minutes <= 0:
        return {
            "hoursFraction": None,
            "exactRatio": None,
            "minutesRatio": None,
            "percentText": "不適用",
            "displayText": "不適用",
        }
    frac = Fraction(normal_minutes, capacity_minutes)
    hours_frac = f"{format_hours_value(normal_minutes)}/{format_hours_value(capacity_minutes)}"
    pct_text = f"{(normal_minutes * 100.0 / capacity_minutes):.1f}%"
    return {
        "hoursFraction": hours_frac,
        "exactRatio": {"numerator": str(frac.numerator), "denominator": str(frac.denominator)},
        "minutesRatio": {"numerator": str(normal_minutes), "denominator": str(capacity_minutes)},
        "percentText": pct_text,
        "displayText": f"{hours_frac}（{pct_text}）",
    }


def _solver_status_label(outcome: str | None, solver_status: str | None) -> str:
    if outcome == "SOLVED":
        if solver_status == "OPTIMAL":
            return "已證明最優（OPTIMAL）"
        if solver_status == "FEASIBLE":
            return "合法可行解（FEASIBLE，未完全證明最優）"
        return "已求得合法班表（SOLVED）"
    return str(outcome or "—")


def _count_voluntary_singles(
    traced_assignments: Sequence[Mapping[str, Any]],
    counting_days_by_date: Mapping[str, Mapping[str, Any]],
    requests_by_key: Mapping[tuple[str, str], Mapping[str, Any]],
    ft_ids: Sequence[str],
) -> dict[str, int]:
    worked_by_key: dict[tuple[str, str], set[str]] = defaultdict(set)
    for row in traced_assignments:
        sid = str(row["staffId"])
        d_str = str(row["date"])
        if d_str in counting_days_by_date:
            worked_by_key[(sid, d_str)].add(str(row["shiftId"]))

    counts = {sid: 0 for sid in ft_ids}
    for sid in ft_ids:
        for d_str, day in counting_days_by_date.items():
            worked = worked_by_key.get((sid, d_str))
            if not worked or len(worked) != 1:
                continue
            req_day = requests_by_key.get((sid, d_str))
            if req_day is None or req_day.get("kind") != "PARTIAL_OFF":
                continue
            open_shifts = {str(x) for x in day.get("openShifts", ())}
            off_shifts = {str(x) for x in req_day.get("offShiftIds", ())}
            derived_required = open_shifts - off_shifts
            if len(derived_required) == 1 and worked == derived_required:
                counts[sid] += 1
    return counts


def build_report_data(
    run: Mapping[str, Any],
    *,
    template_version: str = DEFAULT_REPORT_TEMPLATE_VERSION,
) -> dict[str, Any]:
    """Freeze all versioned report metrics, schedule cells, weekly gaps, Saturday stats, and shortfalls."""
    if not run.get("resultId") or not run.get("normalSnapshot") or not run.get("finalSnapshot"):
        raise ValueError("Report data requires a finalized run with resultId, normalSnapshot, and finalSnapshot")
    input_snapshot = run.get("inputSnapshot")
    if not isinstance(input_snapshot, Mapping) or not isinstance(input_snapshot.get("configuration"), Mapping):
        raise ValueError("Report data requires run.inputSnapshot.configuration")

    config = input_snapshot["configuration"]
    effective_policy = input_snapshot.get("effectivePolicy") or {}
    normal = run["normalSnapshot"]
    final_snap = run["finalSnapshot"]

    presentation = config.get("presentation") or {}
    source_colors = presentation.get("sourceColors") or {}
    role_text_colors = presentation.get("roleTextColors") or {}
    source_tints = {
        key: resolve_pastel_tint(source_colors, key)
        for key in ("personal", "systemRest", "extra", "roleClosure", "clinicClosure")
    }

    shifts = list(config.get("shifts", ()))
    roles = list(config.get("roles", ()))
    pattern_mapping = (config.get("comfortPolicy") or {}).get("patternMapping")
    _, code_by_id, order_idx_by_id = build_shift_code_map(shifts, pattern_mapping)
    shift_by_id = {str(s["shiftId"]): s for s in shifts}
    role_by_id = {str(r["roleId"]): r for r in roles}

    ft_staff = _sort_staff([p for p in config.get("staff", ()) if p.get("employmentType") == "FT"])
    pt_staff = _sort_staff([p for p in config.get("staff", ()) if p.get("employmentType") == "PT"])
    all_staff = [*ft_staff, *pt_staff]
    staff_by_id = {str(p["staffId"]): p for p in all_staff}
    ft_ids = [str(p["staffId"]) for p in ft_staff]

    # Index assignments, role closures, pre-rest traces, and submitted requests.
    assignments_by_key: dict[tuple[str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for row in final_snap.get("tracedAssignments", ()):
        assignments_by_key[(str(row["staffId"]), str(row["date"]))].append(row)
    for rows_list in assignments_by_key.values():
        rows_list.sort(key=lambda r: order_idx_by_id.get(str(r["shiftId"]), 99))

    closures_by_key: dict[tuple[str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for closure in normal.get("roleClosures", ()):
        closures_by_key[(str(closure["originalStaffId"]), str(closure["date"]))].append(closure)
    for cl_list in closures_by_key.values():
        cl_list.sort(key=lambda c: order_idx_by_id.get(str(c["shiftId"]), 99))

    pre_rest_by_key = {
        (str(t["staffId"]), str(t["date"])): t for t in final_snap.get("preRestTraces", ())
    }

    requests_by_key: dict[tuple[str, str], Mapping[str, Any]] = {}
    for req in config.get("requests", ()):
        if req.get("submissionState") != "SUBMITTED":
            continue
        sid = str(req["staffId"])
        for req_day in req.get("days", ()):
            requests_by_key[(sid, str(req_day["date"]))] = req_day

    all_days = list((normal.get("normalization") or {}).get("days", ()))
    in_month_days = [d for d in all_days if d.get("inMonth")]
    virtual_boundary_count = len(all_days) - len(in_month_days)
    counting_days_by_date = {str(d["date"]): d for d in all_days if d.get("countsForMonthMetrics")}

    def _make_shift_token(row: Mapping[str, Any]) -> dict[str, Any]:
        sid = str(row["shiftId"])
        rid = str(row["roleId"])
        code = code_by_id.get(sid, "?")
        shift_name = str(shift_by_id.get(sid, {}).get("name", code))
        role_name = str(role_by_id.get(rid, {}).get("name", rid))
        src_label = _SOURCE_LABELS.get(str(row.get("source", "")), str(row.get("source", "")))
        return {
            "text": code,
            "color": resolve_role_text_color(rid, role_text_colors),
            "kind": "shift",
            "detail": f"{shift_name}（{role_name}，{src_label}）",
        }

    # 1. Schedule table rows (strictly in-month dates, matching ScheduleView / UI-REQ-017)
    schedule_rows: list[dict[str, Any]] = []
    for day in in_month_days:
        d_str = str(day["date"])
        wd = int(day["weekday"])
        is_sunday = wd == 0
        open_shifts = list(day.get("openShifts", ()))
        is_closed = bool(day.get("regularClosed") or day.get("specialClosed") or not open_shifts)
        weekday_label = WEEKDAY_LABELS[wd] if 0 <= wd < 7 else str(wd)
        short_date = d_str[5:].replace("-", "/")

        cells: list[dict[str, Any]] = []
        for person in all_staff:
            pid = str(person["staffId"])
            emp_type = person.get("employmentType")
            if is_closed:
                reason = "特別休診（額外給假）" if day.get("specialClosed") else "固定休診"
                cells.append(
                    {
                        "staffId": pid,
                        "date": d_str,
                        "tokens": [{"text": "休診", "color": None, "kind": "off", "detail": reason}]
                        if emp_type == "FT"
                        else [],
                        "sourceKind": "clinic-closed",
                        "backgroundColor": source_tints["clinicClosure"],
                        "title": reason,
                    }
                )
                continue

            if emp_type == "PT":
                cells.append(
                    {
                        "staffId": pid,
                        "date": d_str,
                        "tokens": [],
                        "sourceKind": "pt-readonly",
                        "backgroundColor": None,
                        "title": "兼職欄（第一版唯讀，不自動指派）",
                    }
                )
                continue

            assigned = assignments_by_key.get((pid, d_str), [])
            closures = closures_by_key.get((pid, d_str), [])
            pre_rest = pre_rest_by_key.get((pid, d_str))
            personal_req = requests_by_key.get((pid, d_str))

            if closures:
                full_day_closed = not assigned and (
                    (personal_req is not None and personal_req.get("kind") == "FULL_OFF")
                    or (pre_rest is not None)
                    or len(closures) >= len(open_shifts)
                )
                if full_day_closed:
                    detail_text = "、".join(
                        f"{shift_by_id.get(str(c['shiftId']), {}).get('name', code_by_id.get(str(c['shiftId']), ''))}"
                        f"（{role_by_id.get(str(c['roleId']), {}).get('name', '')}）停開"
                        for c in closures
                    )
                    cause_note = "系統預排休致職務停開（全天）" if pre_rest else "職務停開（全天）"
                    cells.append(
                        {
                            "staffId": pid,
                            "date": d_str,
                            "tokens": [{"text": "OFF", "color": None, "kind": "off", "detail": f"{cause_note}：{detail_text}"}],
                            "sourceKind": "role-closure",
                            "backgroundColor": source_tints["roleClosure"],
                            "title": f"{cause_note}：{detail_text}",
                        }
                    )
                    continue

                combined: list[tuple[int, dict[str, Any]]] = [
                    (order_idx_by_id.get(str(a["shiftId"]), 99), _make_shift_token(a)) for a in assigned
                ]
                for c in closures:
                    csid = str(c["shiftId"])
                    crid = str(c["roleId"])
                    shift_name = str(shift_by_id.get(csid, {}).get("name", code_by_id.get(csid, "")))
                    role_name = str(role_by_id.get(crid, {}).get("name", ""))
                    combined.append(
                        (
                            order_idx_by_id.get(csid, 99),
                            {
                                "text": "-",
                                "color": resolve_role_text_color(crid, role_text_colors),
                                "kind": "closed",
                                "detail": f"{shift_name}（{role_name}）停開",
                            },
                        )
                    )
                combined.sort(key=lambda item: item[0])
                tokens = [item[1] for item in combined]
                cells.append(
                    {
                        "staffId": pid,
                        "date": d_str,
                        "tokens": tokens,
                        "sourceKind": "role-closure",
                        "backgroundColor": source_tints["roleClosure"],
                        "title": "；".join(t["detail"] for t in tokens),
                    }
                )
                continue

            if pre_rest is not None:
                if not assigned:
                    cells.append(
                        {
                            "staffId": pid,
                            "date": d_str,
                            "tokens": [{"text": "OFF", "color": None, "kind": "off", "detail": "系統預排休（未回補）"}],
                            "sourceKind": "system-rest",
                            "backgroundColor": source_tints["systemRest"],
                            "title": "系統預排休（未回補）",
                        }
                    )
                else:
                    tokens = [_make_shift_token(a) for a in assigned]
                    status_lbl = "部分回補" if pre_rest.get("status") == "PARTIALLY_FILLED" else "完整回補"
                    cells.append(
                        {
                            "staffId": pid,
                            "date": d_str,
                            "tokens": tokens,
                            "sourceKind": "extra-backfill",
                            "backgroundColor": source_tints["extra"],
                            "title": f"系統預排休回補（{status_lbl}）：{'、'.join(t['detail'] for t in tokens)}",
                        }
                    )
                continue

            has_personal_req = any(a.get("source") == "PERSONAL_REQUIRED" for a in assigned)
            if personal_req is not None or has_personal_req:
                if not assigned:
                    title = (
                        "個人全天排休"
                        if (personal_req and personal_req.get("kind") == "FULL_OFF")
                        else "個人部分排休（當日無出勤）"
                    )
                    cells.append(
                        {
                            "staffId": pid,
                            "date": d_str,
                            "tokens": [{"text": "OFF", "color": None, "kind": "off", "detail": "個人排休"}],
                            "sourceKind": "personal-rest",
                            "backgroundColor": source_tints["personal"],
                            "title": title,
                        }
                    )
                else:
                    tokens = [_make_shift_token(a) for a in assigned]
                    cells.append(
                        {
                            "staffId": pid,
                            "date": d_str,
                            "tokens": tokens,
                            "sourceKind": "personal-required",
                            "backgroundColor": source_tints["personal"],
                            "title": f"個人意願：{'、'.join(t['detail'] for t in tokens)}",
                        }
                    )
                continue

            if assigned:
                tokens = [_make_shift_token(a) for a in assigned]
                cells.append(
                    {
                        "staffId": pid,
                        "date": d_str,
                        "tokens": tokens,
                        "sourceKind": "normal",
                        "backgroundColor": None,
                        "title": "、".join(t["detail"] for t in tokens),
                    }
                )
            else:
                cells.append(
                    {
                        "staffId": pid,
                        "date": d_str,
                        "tokens": [],
                        "sourceKind": "unscheduled",
                        "backgroundColor": None,
                        "title": "當日無排班",
                    }
                )

        schedule_rows.append(
            {
                "date": d_str,
                "shortDate": short_date,
                "weekday": wd,
                "weekdayLabel": weekday_label,
                "isSunday": is_sunday,
                "isClosed": is_closed,
                "specialClosed": bool(day.get("specialClosed")),
                "cells": cells,
            }
        )

    # 2. Per-FT hours, attainment, voluntary & involuntary singles, and Saturday metrics
    summary_by_staff = {str(s["staffId"]): s for s in final_snap.get("staffSummaries", ())}
    normal_voluntary = _count_voluntary_singles(
        normal.get("tracedAssignments", ()), counting_days_by_date, requests_by_key, ft_ids
    )
    final_voluntary = _count_voluntary_singles(
        final_snap.get("tracedAssignments", ()), counting_days_by_date, requests_by_key, ft_ids
    )

    hours_summary: list[dict[str, Any]] = []
    saturday_rows: list[dict[str, Any]] = []
    for person in ft_staff:
        pid = str(person["staffId"])
        st = summary_by_staff.get(pid)
        if st is None:
            continue
        cap_min = int(st["capacityMinutes"])
        norm_min = int(st["normalMinutes"])
        bf_min = int(st["backfillMinutes"])
        fin_min = int(st["finalMinutes"])
        norm_invol = int(st["normalSingles"])
        norm_vol = int(normal_voluntary.get(pid, 0))
        fin_invol = int(st["finalSingles"])
        fin_vol = int(final_voluntary.get(pid, 0))
        norm_sat = int(st["normalSaturdayShifts"])
        fin_sat = int(st["finalSaturdayShifts"])
        norm_sat_pairs = int(st["normalSaturdayPairs"])
        fin_sat_pairs = int(st["finalSaturdayPairs"])
        label = _staff_label(person, pid)

        hours_summary.append(
            {
                "staffId": pid,
                "employeeNumber": person.get("employeeNumber"),
                "name": str(person.get("name", pid)),
                "staffLabel": label,
                "normalMinutes": norm_min,
                "backfillMinutes": bf_min,
                "finalMinutes": fin_min,
                "capacityMinutes": cap_min,
                "normalHours": format_hours_value(norm_min),
                "backfillHours": format_hours_value(bf_min),
                "finalHours": format_hours_value(fin_min),
                "capacityHours": format_hours_value(cap_min),
                "hoursBreakdown": format_hours_breakdown(norm_min, bf_min),
                "attainment": format_attainment(norm_min, cap_min),
                "normalInvoluntarySingles": norm_invol,
                "normalVoluntarySingles": norm_vol,
                "normalTotalSingles": norm_invol + norm_vol,
                "finalInvoluntarySingles": fin_invol,
                "finalVoluntarySingles": fin_vol,
                "finalTotalSingles": fin_invol + fin_vol,
                "normalSaturdayShifts": norm_sat,
                "finalSaturdayShifts": fin_sat,
                "normalSaturdayPairs": norm_sat_pairs,
                "finalSaturdayPairs": fin_sat_pairs,
            }
        )
        saturday_rows.append(
            {
                "staffId": pid,
                "staffLabel": label,
                "normalSaturdayShifts": norm_sat,
                "finalSaturdayShifts": fin_sat,
                "backfillSaturdayShifts": fin_sat - norm_sat,
                "normalSaturdayPairs": norm_sat_pairs,
                "finalSaturdayPairs": fin_sat_pairs,
            }
        )

    # 3. Complete-week pattern targets & soft-target deficits (strictly Normal snapshot)
    wt = normal.get("weeklyTargets") or {}
    metrics = normal.get("metrics") or {}
    wt_staff_ids = [str(sid) for sid in wt.get("staffIds", ())]
    staff_idx_by_id = {sid: idx for idx, sid in enumerate(wt_staff_ids)}
    raw_weeks = list(wt.get("weeks", ()))
    week_numbers = [int(w) + 1 if isinstance(w, int) else idx + 1 for idx, w in enumerate(raw_weeks)]
    week_columns = []
    if template_version in ("report-2", "report-3"):
        days_by_week: dict[int, list[Mapping[str, Any]]] = defaultdict(list)
        for day in all_days:
            days_by_week[day["weekIndex"]].append(day)
        for week_number in week_numbers:
            days = days_by_week[week_number - 1]
            first = date.fromisoformat(min(day["date"] for day in days))
            last = date.fromisoformat(max(day["date"] for day in days))
            week_columns.append({
                "weekNumber": week_number,
                "dateRange": f"{first.month}/{first.day}～{last.month}/{last.day}",
                "includesBoundaryDays": any(not day["inMonth"] for day in days),
            })
    ordered_stat_ids = [
        *[pid for pid in ft_ids if pid in staff_idx_by_id],
        *[sid for sid in wt_staff_ids if sid not in set(ft_ids)],
    ]

    weekly_rows: list[dict[str, Any]] = []
    soft_target_gaps: list[dict[str, Any]] = []
    include_over_target = template_version == "report-3"

    for sid in ordered_stat_ids:
        s_idx = staff_idx_by_id[sid]
        label = _staff_label(staff_by_id.get(sid), sid)
        weeks_list: list[dict[str, Any]] = []
        for w_idx, w_num in enumerate(week_numbers):
            late_act = int((metrics.get("late") or [[]])[w_idx][s_idx])
            late_tgt = int((metrics.get("lateTargets") or [[]])[w_idx][s_idx])
            ac_act = int((metrics.get("ac") or [[]])[w_idx][s_idx])
            ac_tgt = int((metrics.get("acTargets") or [[]])[w_idx][s_idx])
            early_act = int((metrics.get("early") or [[]])[w_idx][s_idx])
            early_tgt = int((metrics.get("earlyTargets") or [[]])[w_idx][s_idx])
            wk_singles = int((metrics.get("weeklySingles") or [[]])[w_idx][s_idx])

            week_entry: dict[str, Any] = {
                "weekNumber": w_num,
                "lateActual": late_act,
                "lateTarget": late_tgt,
                "lateDeficit": max(0, late_tgt - late_act),
                "acActual": ac_act,
                "acTarget": ac_tgt,
                "acDeficit": max(0, ac_tgt - ac_act),
                "earlyActual": early_act,
                "earlyTarget": early_tgt,
                "earlyDeficit": max(0, early_tgt - early_act),
                "weeklySingles": wk_singles,
            }
            if include_over_target:
                week_entry["lateExcess"] = max(0, late_act - late_tgt)
                week_entry["acExcess"] = max(0, ac_act - ac_tgt)
                week_entry["earlyExcess"] = max(0, early_act - early_tgt)
            weeks_list.append(week_entry)
            for key, key_label, act_val, tgt_val in (
                ("late", "晚班", late_act, late_tgt),
                ("ac", "AC 組合", ac_act, ac_tgt),
                ("early", "早班", early_act, early_tgt),
            ):
                if (include_over_target and act_val != tgt_val) or (not include_over_target and act_val < tgt_val):
                    gap_entry: dict[str, Any] = {
                        "staffId": sid,
                        "staffLabel": label,
                        "weekNumber": w_num,
                        "metricKey": key,
                        "metricLabel": key_label,
                        "target": tgt_val,
                        "actual": act_val,
                        "deficit": max(0, tgt_val - act_val),
                    }
                    if include_over_target:
                        gap_entry["excess"] = max(0, act_val - tgt_val)
                        gap_entry["delta"] = act_val - tgt_val
                    soft_target_gaps.append(gap_entry)

        weekly_rows.append({"staffId": sid, "staffLabel": label, "weeks": weeks_list})

    # 4. Remaining shortfalls (Final snapshot)
    shortfall_items: list[dict[str, Any]] = []
    for sf in final_snap.get("remainingShortfalls", ()):
        sf_sid = str(sf["shiftId"])
        sf_rid = str(sf["roleId"]) if sf.get("roleId") is not None else None
        code = code_by_id.get(sf_sid, "")
        shift_name = str(shift_by_id.get(sf_sid, {}).get("name", sf_sid))
        role_label = (
            "共用需求"
            if sf.get("countingMode") == "SHARED" or sf_rid is None
            else str(role_by_id.get(sf_rid, {}).get("name", sf_rid))
        )
        wd = int(sf["weekday"])
        shortfall_items.append(
            {
                "date": str(sf["date"]),
                "weekday": wd,
                "weekdayLabel": WEEKDAY_LABELS[wd] if 0 <= wd < 7 else str(wd),
                "shiftLabel": f"{code}（{shift_name}）" if code else shift_name,
                "roleLabel": role_label,
                "countingMode": str(sf["countingMode"]),
                "targetCount": int(sf["targetCount"]),
                "assignedCount": int(sf["assignedCount"]),
                "shortfall": int(sf["shortfall"]),
                "closedRoleNames": [
                    str(role_by_id.get(str(crid), {}).get("name", crid))
                    for crid in sf.get("closedRoles", ())
                ],
            }
        )

    # 5. Legend roles (default black; only explicitly configured roles get colored text)
    colored_roles: list[dict[str, str]] = []
    for role in roles:
        rid = str(role["roleId"])
        color = resolve_role_text_color(rid, role_text_colors)
        if color is not None:
            colored_roles.append({"roleId": rid, "name": str(role.get("name", rid)), "color": color})

    special_policy = effective_policy.get("specialDayPolicy") or {}
    special_role_id = special_policy.get("roleId")
    special_role_name = (
        str(role_by_id.get(str(special_role_id), {}).get("name", special_role_id))
        if special_role_id is not None
        else None
    )

    progress = run.get("progress") or {}
    solver_info = (
        final_snap.get("solverInfo")
        or normal.get("solverInfo")
        or progress.get("solverInfo")
        or {}
    )
    solver_status = solver_info.get("status")
    stop_reason = solver_info.get("stopReason") or progress.get("stopReason")
    proven_prefix = int(normal.get("provenPrefix", progress.get("provenPrefix", 0)) or 0)

    return {
        "reportSchemaVersion": 1,
        "templateVersion": template_version,
        "identity": {
            "runId": str(run["runId"]),
            "resultId": str(run["resultId"]),
            "configurationId": str(run["configurationId"]),
            "month": str(run["month"]),
            "mode": str(run.get("mode", "COMFORT")),
            "seed": int(run.get("seed", 0)),
            "budgetMs": int(run.get("budgetMs", 0)),
            "outcome": run.get("outcome"),
            "solverStatus": solver_status,
            "solverStatusLabel": _solver_status_label(run.get("outcome"), solver_status),
            "stopReason": stop_reason,
            "provenPrefix": proven_prefix,
            "totalObjectives": len(normal.get("objectives", ())) or 19,
            "finalizedAt": run.get("finalizedAt"),
            "inputHash": run.get("inputHash"),
            "normalHash": run.get("normalHash"),
            "finalHash": run.get("finalHash"),
        },
        "legend": {
            "sourceTints": source_tints,
            "coloredRoles": colored_roles,
        },
        "scheduleTable": {
            "firstDate": str(in_month_days[0]["date"]) if in_month_days else "",
            "lastDate": str(in_month_days[-1]["date"]) if in_month_days else "",
            "inMonthDayCount": len(in_month_days),
            "virtualBoundaryDayCount": virtual_boundary_count,
            "ftStaff": [
                {
                    "staffId": str(p["staffId"]),
                    "employeeNumber": p.get("employeeNumber"),
                    "name": str(p.get("name", p["staffId"])),
                    "staffLabel": _staff_label(p, str(p["staffId"])),
                }
                for p in ft_staff
            ],
            "ptStaff": [
                {
                    "staffId": str(p["staffId"]),
                    "employeeNumber": p.get("employeeNumber"),
                    "name": str(p.get("name", p["staffId"])),
                    "staffLabel": _staff_label(p, str(p["staffId"])),
                }
                for p in pt_staff
            ],
            "rows": schedule_rows,
        },
        "hoursSummary": hours_summary,
        "weeklyTargets": {
            "snapshotScope": "NORMAL",
            "weekNumbers": week_numbers,
            **({"weekColumns": week_columns} if template_version in ("report-2", "report-3") else {}),
            "rows": weekly_rows,
            "softTargetGaps": soft_target_gaps,
        },
        "saturdayFinalSummary": {
            "snapshotScope": "FINAL",
            "specialRoleName": special_role_name,
            "normalSaturdayPairCount": int(normal.get("saturdayPairCount", 0)),
            "finalSaturdayPairCount": int(final_snap.get("finalSaturdayPairCount", 0)),
            "rows": saturday_rows,
        },
        "remainingShortfalls": {
            "snapshotScope": "FINAL",
            "items": shortfall_items,
        },
        "objectives": list(normal.get("objectives", ())),
    }


_REPORT_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="utf-8">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';">
  <title>{{ identity.month }} 月排班報告（{{ identity.runId[:8] }}）</title>
  <style>
    @page {
      size: A4 landscape;
      margin: 10mm;
    }
    * {
      box-sizing: border-box;
      -webkit-print-color-adjust: exact;
      print-color-adjust: exact;
    }
    body {
      margin: 0;
      padding: 16px 20px;
      font-family: "Noto Sans CJK TC", "Noto Sans TC", "PingFang TC", "Microsoft JhengHei", sans-serif;
      font-size: 12px;
      line-height: 1.45;
      color: #111827;
      background: #ffffff;
    }
    @media print {
      body {
        padding: 0;
        font-size: 10px;
      }
    }
    h1 {
      margin: 0 0 6px;
      font-size: 18px;
      color: #0f2942;
    }
    h2 {
      margin: 14px 0 6px;
      font-size: 14px;
      color: #0f2942;
      border-bottom: 2px solid #1e3a5f;
      padding-bottom: 3px;
      break-after: avoid;
      page-break-after: avoid;
    }
    .meta-box {
      border: 1px solid #cbd5e1;
      border-radius: 6px;
      padding: 8px 12px;
      margin-bottom: 10px;
      background: #f8fafc;
    }
    .meta-grid {
      display: flex;
      flex-wrap: wrap;
      gap: 4px 16px;
      font-size: 11px;
      color: #334155;
    }
    .meta-grid code {
      font-family: "Noto Sans Mono CJK TC", ui-monospace, monospace;
      color: #0f172a;
    }
    .scope-note {
      margin: 6px 0 0;
      font-size: 11px;
      color: #1e3a5f;
    }
    .legend {
      display: flex;
      flex-wrap: wrap;
      gap: 6px 14px;
      align-items: center;
      margin: 8px 0 10px;
      font-size: 11px;
    }
    .legend-item {
      display: inline-flex;
      align-items: center;
      gap: 4px;
    }
    .swatch {
      display: inline-block;
      width: 12px;
      height: 12px;
      border: 1px solid #94a3b8;
      border-radius: 2px;
    }
    table {
      width: 100%;
      border-collapse: collapse;
      margin: 6px 0 12px;
      background: #ffffff;
    }
    thead {
      display: table-header-group;
    }
    tr {
      break-inside: avoid;
      page-break-inside: avoid;
    }
    th, td {
      border: 1px solid #cbd5e1;
      padding: 4px 6px;
      text-align: center;
      vertical-align: middle;
    }
    th {
      background: #e8f1fd;
      color: #0f2942;
      font-weight: 700;
    }
    .group-header {
      background: #dbeafe;
    }
    .group-divider {
      border-left: 2px solid #1e3a5f;
    }
    .schedule-cell {
      color: #111827;
      font-weight: 700;
      white-space: nowrap;
    }
    .pt-cell {
      background: #f8fafc;
    }
    {% if templateVersion in ('report-2', 'report-3') %}
    .boundary-week {
      background-color: #f1f3f5;
    }
    {% endif %}
    .row-sunday td, .row-sunday th {
      background-color: #e5e7eb;
    }
    .row-closed td, .row-closed th {
      background-color: {{ legend.sourceTints.clinicClosure | safe_hex('#d9d9d9') }};
    }
    .text-left {
      text-align: left;
    }
    .num {
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
    }
    .page-break {
      break-before: page;
      page-break-before: always;
    }
    .gap-highlight {
      color: #9b1c1c;
      font-weight: 700;
    }
    .ok-banner {
      padding: 6px 10px;
      border: 1px solid #a9c7bc;
      background: #eef6f3;
      border-radius: 4px;
      color: #164b41;
      font-size: 11px;
    }
  </style>
</head>
<body>
  <header class="meta-box">
    <h1>{{ identity.month }} 月診所排班報告</h1>
    <div class="meta-grid">
      <span>工作版本：<code>{{ identity.runId }}</code></span>
      <span>結果識別：<code>{{ identity.resultId }}</code></span>
      <span>設定版本：<code>{{ identity.configurationId }}</code></span>
      <span>報告範本：<code>{{ templateVersion }}</code></span>
      <span>求解狀態：<strong>{{ identity.solverStatusLabel }}</strong>（已證明前綴 {{ identity.provenPrefix }} / {{ identity.totalObjectives }}）</span>
      {% if identity.stopReason %}
      <span>停止原因：<code>{{ identity.stopReason }}</code></span>
      {% endif %}
      <span>涵蓋日期：{{ scheduleTable.firstDate }} 至 {{ scheduleTable.lastDate }}（共 {{ scheduleTable.inMonthDayCount }} 天）</span>
    </div>
    <p class="scope-note">
      口徑說明：月工時中的正常工時與達成率、自願／非自願單節及完整週班型目標採「正常快照（第一輪）」；回補工時、總工時、週六最終分配及剩餘待兼職補足名額採「最終出勤（回補後）」。
    </p>
  </header>

  <section>
    <h2>一、{{ identity.month }} 月班表（唯讀）</h2>
    <div class="legend">
      <span class="legend-item"><span class="swatch" style="background-color: {{ legend.sourceTints.personal | safe_hex('#cfe2f3') }}"></span>個人意願</span>
      {% if legend.sourceTints.extra == legend.sourceTints.systemRest %}
      <span class="legend-item"><span class="swatch" style="background-color: {{ legend.sourceTints.systemRest | safe_hex('#d9ead3') }}"></span>系統預排休／回補</span>
      {% else %}
      <span class="legend-item"><span class="swatch" style="background-color: {{ legend.sourceTints.systemRest | safe_hex('#d9ead3') }}"></span>系統預排休</span>
      <span class="legend-item"><span class="swatch" style="background-color: {{ legend.sourceTints.extra | safe_hex('#d9ead3') }}"></span>系統回補</span>
      {% endif %}
      <span class="legend-item"><span class="swatch" style="background-color: {{ legend.sourceTints.roleClosure | safe_hex('#f4cccc') }}"></span>職務停開</span>
      <span class="legend-item"><span class="swatch" style="background-color: {{ legend.sourceTints.clinicClosure | safe_hex('#d9d9d9') }}"></span>週日／休診</span>
      <span class="legend-item">
        <strong>班別字色：預設黑色</strong>{% if legend.coloredRoles %}（區分職務：{% for role in legend.coloredRoles %}{% set safe_role_color = role.color | safe_hex %}{% if not loop.first %}、{% endif %}<strong{% if safe_role_color %} style="color: {{ safe_role_color }}"{% endif %}>{{ role.name }}</strong>{% endfor %}）{% endif %}
      </span>
    </div>

    <table>
      <thead>
        <tr>
          <th colspan="2" class="group-header">{{ identity.month }}</th>
          {% if scheduleTable.ftStaff %}
          <th colspan="{{ scheduleTable.ftStaff | length }}" class="group-header">正職（FT）</th>
          {% endif %}
          {% if scheduleTable.ptStaff %}
          <th colspan="{{ scheduleTable.ptStaff | length }}" class="group-header group-divider">兼職（PT，唯讀）</th>
          {% endif %}
        </tr>
        <tr>
          <th>日期</th>
          <th>星期</th>
          {% for person in scheduleTable.ftStaff %}
          <th>{{ person.staffLabel }}</th>
          {% endfor %}
          {% for person in scheduleTable.ptStaff %}
          <th class="{% if loop.first %}group-divider{% endif %}">{{ person.staffLabel }}</th>
          {% endfor %}
        </tr>
      </thead>
      <tbody>
        {% for row in scheduleTable.rows %}
        <tr class="{% if row.isSunday %}row-sunday{% endif %}{% if row.isClosed %} row-closed{% endif %}">
          <th scope="row">{{ row.shortDate }}</th>
          <td>{{ row.weekdayLabel }}</td>
          {% for cell in row.cells %}
          {% set is_first_pt = scheduleTable.ptStaff and loop.index0 == (scheduleTable.ftStaff | length) %}
          {% set safe_bg = cell.backgroundColor | safe_hex %}
          <td class="schedule-cell{% if is_first_pt %} group-divider{% endif %}{% if cell.sourceKind == 'pt-readonly' %} pt-cell{% endif %}"{% if safe_bg %} style="background-color: {{ safe_bg }}"{% endif %}>
            {% for tok in cell.tokens %}{% set safe_fg = tok.color | safe_hex %}<span{% if safe_fg %} style="color: {{ safe_fg }}"{% endif %}>{{ tok.text }}</span>{% endfor %}
          </td>
          {% endfor %}
        </tr>
        {% endfor %}
      </tbody>
    </table>
  </section>

  <section class="page-break">
    <h2>二、個人工時、正常達成率與單節統計</h2>
    <table>
      <thead>
        <tr>
          <th>正職員工</th>
          <th>正常＋回補（小時）</th>
          <th>正常工時</th>
          <th>回補工時</th>
          <th>最終總工時</th>
          <th>個人容量</th>
          <th>正常達成率（正常快照）</th>
          <th>非自願單節（正常快照）</th>
          <th>自願單節（正常快照）</th>
          <th>最終非自願單節</th>
        </tr>
      </thead>
      <tbody>
        {% for row in hoursSummary %}
        <tr>
          <th scope="row" class="text-left">{{ row.staffLabel }}</th>
          <td class="num"><strong>{{ row.hoursBreakdown }}</strong></td>
          <td class="num">{{ row.normalHours }}</td>
          <td class="num">{{ row.backfillHours }}</td>
          <td class="num"><strong>{{ row.finalHours }}</strong></td>
          <td class="num">{{ row.capacityHours }}</td>
          <td class="num">{{ row.attainment.displayText }}</td>
          <td class="num">{{ row.normalInvoluntarySingles }}</td>
          <td class="num">{{ row.normalVoluntarySingles }}</td>
          <td class="num">{{ row.finalInvoluntarySingles }}</td>
        </tr>
        {% endfor %}
      </tbody>
    </table>

    <h2>{% if templateVersion == 'report-3' %}三、完整週班型目標與軟目標偏差明細（正常快照口徑）{% else %}三、完整週班型目標與未達軟目標明細（正常快照口徑）{% endif %}</h2>
    {% if scheduleTable.virtualBoundaryDayCount > 0 %}
    {% if templateVersion in ('report-2', 'report-3') %}
    <p class="scope-note">淺灰色欄位包含月外補齊日，共 {{ scheduleTable.virtualBoundaryDayCount }} 天。月外日期僅供週班型計算，當月實際出勤以月班表為準。</p>
    {% else %}
    <p class="scope-note">完整週計算包含 {{ scheduleTable.virtualBoundaryDayCount }} 天月外邊界補齊日（不列入當月出勤列）。</p>
    {% endif %}
    {% endif %}
    {% if weeklyTargets.rows %}
    {% if templateVersion in ('report-2', 'report-3') %}
    <p class="scope-note">晚班、AC、早班以「實際天數／目標天數」顯示，單為非自願單節次數{% if templateVersion == 'report-3' %}；紅字標示實際不等於目標（少排或超標）{% endif %}。</p>
    {% endif %}
    <table>
      <thead>
        <tr>
          <th>正職員工</th>
          {% if templateVersion in ('report-2', 'report-3') %}
          {% for week in weeklyTargets.weekColumns %}
          <th scope="col"{% if week.includesBoundaryDays %} class="boundary-week"{% endif %}>第 {{ week.weekNumber }} 週（{{ week.dateRange }}）</th>
          {% endfor %}
          {% else %}
          {% for wn in weeklyTargets.weekNumbers %}
          <th>第 {{ wn }} 週（晚／AC／早／非自願單）</th>
          {% endfor %}
          {% endif %}
        </tr>
      </thead>
      <tbody>
        {% for row in weeklyTargets.rows %}
        <tr>
          <th scope="row" class="text-left">{{ row.staffLabel }}</th>
          {% for w in row.weeks %}
          {% set late_hl = (w.lateActual != w.lateTarget) if templateVersion == 'report-3' else (w.lateDeficit > 0) %}
          {% set ac_hl = (w.acActual != w.acTarget) if templateVersion == 'report-3' else (w.acDeficit > 0) %}
          {% set early_hl = (w.earlyActual != w.earlyTarget) if templateVersion == 'report-3' else (w.earlyDeficit > 0) %}
          <td class="num{% if templateVersion in ('report-2', 'report-3') and weeklyTargets.weekColumns[loop.index0].includesBoundaryDays %} boundary-week{% endif %}">
            晚 <span class="{% if late_hl %}gap-highlight{% endif %}">{{ w.lateActual }}/{{ w.lateTarget }}</span> ·
            AC <span class="{% if ac_hl %}gap-highlight{% endif %}">{{ w.acActual }}/{{ w.acTarget }}</span> ·
            早 <span class="{% if early_hl %}gap-highlight{% endif %}">{{ w.earlyActual }}/{{ w.earlyTarget }}</span> ·
            單 {{ w.weeklySingles }}
          </td>
          {% endfor %}
        </tr>
        {% endfor %}
      </tbody>
    </table>
    {% endif %}

    <h3>{% if templateVersion == 'report-3' %}軟目標偏差明細（未達軟目標／超標，共 {{ weeklyTargets.softTargetGaps | length }} 筆）{% else %}未達軟目標缺口明細（共 {{ weeklyTargets.softTargetGaps | length }} 筆）{% endif %}</h3>
    {% if weeklyTargets.softTargetGaps %}
    <table>
      <thead>
        <tr>
          <th>正職員工</th>
          <th>週次</th>
          <th>班型項目</th>
          <th>調整後目標</th>
          <th>實際達成</th>
          <th>差額</th>
        </tr>
      </thead>
      <tbody>
        {% for gap in weeklyTargets.softTargetGaps %}
        {% set diff = gap.actual - gap.target %}
        <tr>
          <td class="text-left">{{ gap.staffLabel }}</td>
          <td>第 {{ gap.weekNumber }} 週</td>
          <td>{{ gap.metricLabel }}</td>
          <td class="num">{{ gap.target }}</td>
          <td class="num">{{ gap.actual }}</td>
          <td class="num gap-highlight">{% if diff > 0 %}+{{ diff }}{% else %}{{ diff }}{% endif %}</td>
        </tr>
        {% endfor %}
      </tbody>
    </table>
    {% else %}
    <p class="ok-banner">{% if templateVersion == 'report-3' %}所有正職員工於各完整週皆已精準達成調整後週班型軟目標，無缺口或超標。{% else %}所有正職員工於各完整週皆已達成調整後週班型軟目標，無缺口。{% endif %}</p>
    {% endif %}

    <h2>四、週六最終分配（最終班口徑）</h2>
    <p class="scope-note">
      全體週六同日配對數：正常快照 {{ saturdayFinalSummary.normalSaturdayPairCount }} 對 → 最終出勤 <strong>{{ saturdayFinalSummary.finalSaturdayPairCount }}</strong> 對{% if saturdayFinalSummary.specialRoleName %}（計數職務：{{ saturdayFinalSummary.specialRoleName }}）{% endif %}。
    </p>
    <table>
      <thead>
        <tr>
          <th>正職員工</th>
          <th>正常快照週六節數</th>
          <th>回補增加週六節數</th>
          <th>最終週六節數</th>
          <th>正常週六同日配對</th>
          <th>最終週六同日配對</th>
        </tr>
      </thead>
      <tbody>
        {% for row in saturdayFinalSummary.rows %}
        <tr>
          <th scope="row" class="text-left">{{ row.staffLabel }}</th>
          <td class="num">{{ row.normalSaturdayShifts }}</td>
          <td class="num">{{ row.backfillSaturdayShifts }}</td>
          <td class="num"><strong>{{ row.finalSaturdayShifts }}</strong></td>
          <td class="num">{{ row.normalSaturdayPairs }}</td>
          <td class="num"><strong>{{ row.finalSaturdayPairs }}</strong></td>
        </tr>
        {% endfor %}
      </tbody>
    </table>

    <h2>五、待兼職補足剩餘名額（最終班口徑，共 {{ remainingShortfalls['items'] | length }} 筆）</h2>
    {% if remainingShortfalls['items'] %}
    <table>
      <thead>
        <tr>
          <th>日期</th>
          <th>星期</th>
          <th>班別</th>
          <th>職務／計數模式</th>
          <th>目標人數</th>
          <th>已排正職</th>
          <th>剩餘缺額</th>
          <th>備註</th>
        </tr>
      </thead>
      <tbody>
        {% for sf in remainingShortfalls['items'] %}
        <tr>
          <td class="num">{{ sf.date }}</td>
          <td>{{ sf.weekdayLabel }}</td>
          <td>{{ sf.shiftLabel }}</td>
          <td>{{ sf.roleLabel }}</td>
          <td class="num">{{ sf.targetCount }}</td>
          <td class="num">{{ sf.assignedCount }}</td>
          <td class="num gap-highlight">{{ sf.shortfall }}</td>
          <td class="text-left">{% if sf.closedRoleNames %}停開職務：{{ sf.closedRoleNames | join('、') }}{% else %}—{% endif %}</td>
        </tr>
        {% endfor %}
      </tbody>
    </table>
    {% else %}
    <p class="ok-banner">本月所有營業時段皆已滿足目標人數，無剩餘待兼職補足名額。</p>
    {% endif %}
  </section>
</body>
</html>
"""


def _safe_hex_filter(value: Any, fallback: str = "") -> str:
    parsed = _parse_safe_hex(value)
    return parsed if parsed is not None else fallback


_JINJA_ENV = Environment(autoescape=True, undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True)
_JINJA_ENV.filters["safe_hex"] = _safe_hex_filter
_REPORT_TEMPLATE = _JINJA_ENV.from_string(_REPORT_HTML_TEMPLATE)


def render_report_html(report_data: Mapping[str, Any]) -> str:
    """Render frozen versioned report_data into an auto-escaped, print-ready Traditional Chinese HTML5 report."""
    try:
        return _REPORT_TEMPLATE.render(**dict(report_data))
    except Exception as exc:
        raise ReportRenderError(f"Failed rendering report HTML: {exc}") from exc


def find_chrome_binary(explicit: str | None = None) -> str:
    candidates: list[str] = []
    for raw in (explicit, os.environ.get("SCHEDULING_CHROME_BIN")):
        if not raw:
            continue
        candidates.append(raw)
        resolved = shutil.which(raw)
        if resolved:
            candidates.append(resolved)
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    for path in candidates:
        if path and Path(path).is_file() and os.access(path, os.X_OK):
            return path
    raise ReportRenderError("No Chrome/Chromium binary available for PDF rendering")


def render_html_to_pdf(
    html: str,
    *,
    chrome_binary: str | None = None,
    timeout_seconds: float = 30.0,
) -> bytes:
    """Render frozen HTML to PDF bytes via isolated headless Chrome CLI (D-API-10)."""
    if not isinstance(html, str) or not html.strip():
        raise ReportRenderError("Cannot render empty HTML to PDF")
    binary = find_chrome_binary(chrome_binary)
    with tempfile.TemporaryDirectory(prefix="scheduling-pdf-") as tmp_dir:
        tmp_path = Path(tmp_dir)
        html_path = tmp_path / "report.html"
        pdf_path = tmp_path / "report.pdf"
        profile_dir = tmp_path / "chrome-profile"
        html_path.write_text(html, encoding="utf-8")

        cmd = [
            binary,
            "--headless=new",
            f"--user-data-dir={profile_dir}",
            "--disable-gpu",
            "--disable-dev-shm-usage",
            "--disable-extensions",
            "--disable-background-networking",
            "--no-pdf-header-footer",
            f"--print-to-pdf={pdf_path}",
        ]
        if sys.platform == "linux":
            cmd.append("--no-sandbox")
        cmd.append(html_path.as_uri())

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ReportRenderError(f"PDF rendering timed out after {timeout_seconds}s") from exc
        except OSError as exc:
            raise ReportRenderError(f"Failed launching Chrome for PDF rendering: {exc}") from exc

        if proc.returncode != 0 or not pdf_path.is_file():
            stderr_snippet = (proc.stderr or "").strip()[:300]
            raise ReportRenderError(
                f"Chrome PDF rendering failed (exit={proc.returncode}): {stderr_snippet}"
            )
        pdf_bytes = pdf_path.read_bytes()
        if not pdf_bytes.startswith(b"%PDF-"):
            raise ReportRenderError("Rendered PDF artifact does not start with %PDF- header")
        return pdf_bytes
