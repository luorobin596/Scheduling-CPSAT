"""Immutable run input snapshots, lossless normal/final JSON serialization, and pure-Python verification."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from copy import deepcopy
from datetime import date
from fractions import Fraction
from typing import Any
from uuid import UUID

from .domain import (
    Assignment,
    BackfillStep,
    FinalSnapshot,
    Metrics,
    NormalSnapshot,
    PreRestTrace,
    RemainingShortfall,
    RoleClosureRecord,
    StageStaffSummary,
    SubstitutionNeed,
    TracedAssignment,
    WeeklyTargets,
)
from .rest import MonthInput, build_month_input
from .scoring import (
    objective_names,
    compute_weekly_targets,
    extract_month_metrics,
    score as independent_score,
)
from .validation import final_violations, violations

MODEL_VERSION = "comfort-cpsat-v3"
VALID_JOB_STATES = frozenset({"QUEUED", "RUNNING", "COMPLETED", "FAILED", "INTERRUPTED"})
VALID_OUTCOMES = frozenset(
    {"SOLVED", "NO_SOLUTION_FOUND", "INFEASIBLE", "INVALID_INPUT", "MODEL_ERROR", "INTERNAL_ERROR"}
)
_NORMAL_SOURCES = frozenset({"PERSONAL_REQUIRED", "FIXED", "SUBSTITUTE", "NORMAL_SYSTEM"})


class SnapshotValidationError(ValueError):
    """Raised when independent verification rejects a normal or final snapshot."""

    def __init__(self, errors: Sequence[str]):
        self.errors = tuple(errors)
        super().__init__("; ".join(self.errors) if self.errors else "SNAPSHOT_VALIDATION_FAILED")


def missing_request_staff_ids(configuration: Mapping[str, Any]) -> tuple[str, ...]:
    """Return sorted FT staff UUID strings who have not submitted requests for this month."""
    submitted = {
        str(req["staffId"]): req.get("submissionState")
        for req in configuration.get("requests", ())
    }
    return tuple(
        sorted(
            str(person["staffId"])
            for person in configuration.get("staff", ())
            if person.get("employmentType") == "FT" and submitted.get(str(person["staffId"])) != "SUBMITTED"
        )
    )


def build_input_snapshot(
    *,
    configuration_id: str | None,
    configuration: Mapping[str, Any],
    effective_policy: Mapping[str, Any],
    schema_version: int,
    policy_version: str,
    seed: int,
    budget_ms: int,
    accept_missing_requests: bool,
    confirmed_missing_staff_ids: Sequence[str],
    missing_staff_ids: Sequence[str],
    model_version: str = MODEL_VERSION,
) -> dict[str, Any]:
    """Freeze raw configuration, effective policy, missing-request confirmation, and solver parameters."""
    return {
        "schemaVersion": int(schema_version),
        "policyVersion": str(policy_version),
        "modelVersion": str(model_version),
        "configurationId": str(configuration_id) if configuration_id is not None else None,
        "month": str(configuration["period"]["month"]),
        "mode": str(configuration["mode"]),
        "configuration": deepcopy(dict(configuration)),
        "effectivePolicy": deepcopy(dict(effective_policy)),
        "missingRequestsConfirmation": {
            "acceptMissingRequests": bool(accept_missing_requests),
            "confirmedMissingStaffIds": sorted(str(sid) for sid in confirmed_missing_staff_ids),
            "missingStaffIds": sorted(str(sid) for sid in missing_staff_ids),
        },
        "solverConfig": {
            "seed": int(seed),
            "budgetMs": int(budget_ms),
        },
    }


def _parse_strict_int(value: Any, *, field: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{field} must not be boolean")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        if not value or (value[0] in "+-" and not value[1:].isdigit()) or (value[0] not in "+-" and not value.isdigit()):
            raise ValueError(f"{field} must be a decimal integer string, got {value!r}")
        return int(value)
    raise ValueError(f"{field} must be an integer or decimal integer string, got {type(value).__name__}")


def _parse_strict_bool(value: Any, *, field: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{field} must be a boolean, got {type(value).__name__}")
    return value


def _serialize_assignment(a: Assignment) -> dict[str, str]:
    return {
        "staffId": str(a.staff_id),
        "date": a.date.isoformat(),
        "shiftId": str(a.shift_id),
        "roleId": str(a.role_id),
    }


def _deserialize_assignment(raw: Mapping[str, Any]) -> Assignment:
    return Assignment(
        staff_id=UUID(raw["staffId"]),
        date=date.fromisoformat(raw["date"]),
        shift_id=UUID(raw["shiftId"]),
        role_id=UUID(raw["roleId"]),
    )


def _serialize_traced(a: TracedAssignment) -> dict[str, Any]:
    return {
        "staffId": str(a.staff_id),
        "date": a.date.isoformat(),
        "shiftId": str(a.shift_id),
        "roleId": str(a.role_id),
        "stage": a.stage,
        "source": a.source,
        "preRestDate": a.pre_rest_date.isoformat() if a.pre_rest_date is not None else None,
        "backfillRound": a.backfill_round,
    }


def _deserialize_traced(raw: Mapping[str, Any]) -> TracedAssignment:
    return TracedAssignment(
        staff_id=UUID(raw["staffId"]),
        date=date.fromisoformat(raw["date"]),
        shift_id=UUID(raw["shiftId"]),
        role_id=UUID(raw["roleId"]),
        stage=raw["stage"],
        source=raw["source"],
        pre_rest_date=date.fromisoformat(raw["preRestDate"]) if raw.get("preRestDate") is not None else None,
        backfill_round=raw.get("backfillRound"),
    )


def _serialize_rational(value: int | Fraction) -> dict[str, str]:
    frac = Fraction(value)
    return {"numerator": str(frac.numerator), "denominator": str(frac.denominator)}


def _deserialize_rational(raw: Mapping[str, Any], *, field: str) -> Fraction:
    num = _parse_strict_int(raw["numerator"], field=f"{field}.numerator")
    den = _parse_strict_int(raw["denominator"], field=f"{field}.denominator")
    if den <= 0:
        raise ValueError(f"{field}.denominator must be positive, got {den}")
    return Fraction(num, den)


def _deserialize_score_value(raw: Mapping[str, Any], *, field: str) -> int | Fraction:
    frac = _deserialize_rational(raw, field=field)
    return frac if frac.denominator != 1 else frac.numerator


def _serialize_normalization(month_input: MonthInput) -> dict[str, Any]:
    rest_plans_payload: dict[str, Any] = {}
    for sid in sorted(month_input.rest_plans, key=str):
        plan = month_input.rest_plans[sid]
        rest_plans_payload[str(sid)] = {
            "allowanceMinutes": plan.allowance_minutes,
            "personalMinutes": plan.personal_minutes,
            "shortfallMinutes": plan.shortfall_minutes,
            "remainderMinutes": plan.remainder_minutes,
            "restDates": [d.isoformat() for d in plan.rest_dates],
            "capacityMinutes": plan.capacity_minutes,
            "assignedRestMinutes": plan.assigned_rest_minutes,
            "availableDayCount": plan.available_day_count,
            "wholeDaysNeeded": plan.whole_days_needed,
            "candidateDates": [d.isoformat() for d in plan.candidate_dates],
            "excludedDates": {
                d.isoformat(): list(reasons)
                for d, reasons in sorted(plan.excluded_dates.items())
            },
            "submissionState": plan.submission_state,
            "source": plan.source,
        }

    closed_weekdays = frozenset(month_input.config.calendar.closed_weekdays)
    days_payload = [
        {
            "date": d.date.isoformat(),
            "weekday": d.weekday,
            "weekIndex": d.week_index,
            "inMonth": d.in_month,
            "countsForMonthMetrics": d.counts_for_month_metrics,
            "specialClosed": d.special_closed,
            "regularClosed": d.weekday in closed_weekdays,
            "openShifts": sorted(str(sid) for sid in d.open_shifts),
            "virtualWeeklyReason": d.virtual_weekly.reason if d.virtual_weekly is not None else None,
        }
        for d in month_input.days
    ]

    return {
        "seed": month_input.seed,
        "weekendDayCount": month_input.weekend_day_count,
        "regularClosureDayCount": month_input.regular_closure_day_count,
        "occupied": [
            {"staffId": str(sid), "date": d.isoformat()}
            for sid, d in sorted(month_input.occupied, key=lambda pair: (str(pair[0]), pair[1].isoformat()))
        ],
        "restPlans": rest_plans_payload,
        "days": days_payload,
    }


def serialize_normal_snapshot(
    month_input: MonthInput,
    normal_snapshot: NormalSnapshot,
    *,
    solver_info: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Serialize a verified Round-1 NormalSnapshot and its normalization context to JSON-ready dict."""
    names = objective_names(normal_snapshot.ac_priority)
    if len(normal_snapshot.score) != len(names):
        raise ValueError(f"Expected {len(names)} objective components, got {len(normal_snapshot.score)}")

    wt = normal_snapshot.weekly_targets
    m = normal_snapshot.metrics

    objectives = []
    for idx, (name, value) in enumerate(zip(names, normal_snapshot.score, strict=True), start=1):
        rat = _serialize_rational(value)
        objectives.append(
            {
                "layer": idx,
                "name": name,
                "numerator": rat["numerator"],
                "denominator": rat["denominator"],
                "isProvenOptimal": idx <= normal_snapshot.proven_prefix,
            }
        )

    return {
        "normalization": _serialize_normalization(month_input),
        "actualAssignments": [_serialize_assignment(a) for a in normal_snapshot.actual_assignments],
        "virtualAssignments": [_serialize_assignment(a) for a in normal_snapshot.virtual_assignments],
        "tracedAssignments": [_serialize_traced(a) for a in normal_snapshot.traced_assignments],
        "weeklyTargets": {
            "weeks": list(wt.weeks),
            "staffIds": [str(sid) for sid in wt.staff_ids],
            "lateTargets": [list(row) for row in wt.late_targets],
            "acTargets": [list(row) for row in wt.ac_targets],
            "earlyTargets": [list(row) for row in wt.early_targets],
            "lateOpportunities": [list(row) for row in wt.late_opportunities],
            "acOpportunities": [list(row) for row in wt.ac_opportunities],
            "earlyOpportunities": [list(row) for row in wt.early_opportunities],
            "forcedFixedLate": [list(row) for row in wt.forced_fixed_late],
            "forcedFixedAc": [list(row) for row in wt.forced_fixed_ac],
            "forcedFixedEarly": [list(row) for row in wt.forced_fixed_early],
        },
        "metrics": {
            "staffIds": [str(sid) for sid in wt.staff_ids],
            "singles": list(m.singles),
            "hours": list(m.hours),
            "capacities": list(m.capacities),
            "weeklySingles": [list(row) for row in m.weekly_singles],
            "late": [list(row) for row in m.late],
            "ac": [list(row) for row in m.ac],
            "early": [list(row) for row in m.early],
            "bc": [list(row) for row in m.bc],
            "ab": [list(row) for row in m.ab],
            "lateTargets": [list(row) for row in m.late_targets],
            "acTargets": [list(row) for row in m.ac_targets],
            "earlyTargets": [list(row) for row in m.early_targets],
            "otherPatterns": (
                [[list(row) for row in mat] for mat in m.other_patterns]
                if m.other_patterns is not None
                else None
            ),
        },
        **({"acPriority": True} if normal_snapshot.ac_priority else {}),
        "objectives": objectives,
        "provenPrefix": normal_snapshot.proven_prefix,
        "saturdayPairCount": normal_snapshot.saturday_pair_count,
        "saturdayPairProven": normal_snapshot.saturday_pair_proven,
        "roleClosures": [
            {
                "date": c.date.isoformat(),
                "shiftId": str(c.shift_id),
                "roleId": str(c.role_id),
                "originalStaffId": str(c.original_staff_id),
                "reason": c.reason,
            }
            for c in normal_snapshot.role_closures
        ],
        "substitutionNeeds": [
            {
                "date": s.date.isoformat(),
                "shiftId": str(s.shift_id),
                "roleId": str(s.role_id),
                "originalStaffId": str(s.original_staff_id),
                "eligibleCandidates": [str(cid) for cid in s.eligible_candidates],
                "excludedReasons": {
                    str(sid): list(reasons)
                    for sid, reasons in sorted(s.excluded_reasons.items(), key=lambda item: str(item[0]))
                },
            }
            for s in normal_snapshot.substitution_needs
        ],
        "solverInfo": deepcopy(dict(solver_info)) if solver_info is not None else None,
    }


def deserialize_normal_snapshot(payload: Mapping[str, Any]) -> NormalSnapshot:
    """Losslessly reconstruct NormalSnapshot from persisted normal_json dict."""
    ac_priority = _parse_strict_bool(payload.get("acPriority", False), field="acPriority")
    names = objective_names(ac_priority)
    raw_objectives = payload["objectives"]
    if len(raw_objectives) != len(names):
        raise ValueError(f"Expected {len(names)} objectives, got {len(raw_objectives)}")

    score_items: list[int | Fraction] = []
    for idx, (item, expected_name) in enumerate(zip(raw_objectives, names, strict=True), start=1):
        if _parse_strict_int(item["layer"], field=f"objectives[{idx - 1}].layer") != idx:
            raise ValueError(f"Objective layer mismatch at index {idx - 1}: {item['layer']}")
        if item["name"] != expected_name:
            raise ValueError(f"Objective name mismatch at layer {idx}: {item['name']} != {expected_name}")
        _parse_strict_bool(item["isProvenOptimal"], field=f"objectives[{idx - 1}].isProvenOptimal")
        score_items.append(_deserialize_score_value(item, field=f"objectives[{idx - 1}]"))

    proven_prefix = _parse_strict_int(payload["provenPrefix"], field="provenPrefix")
    if not (0 <= proven_prefix <= len(names)):
        raise ValueError(f"provenPrefix out of range: {proven_prefix}")
    saturday_pair_count = _parse_strict_int(payload["saturdayPairCount"], field="saturdayPairCount")
    saturday_pair_proven = _parse_strict_bool(payload["saturdayPairProven"], field="saturdayPairProven")

    wt_raw = payload["weeklyTargets"]
    wt = WeeklyTargets(
        weeks=tuple(wt_raw["weeks"]),
        staff_ids=tuple(UUID(sid) for sid in wt_raw["staffIds"]),
        late_targets=tuple(tuple(row) for row in wt_raw["lateTargets"]),
        ac_targets=tuple(tuple(row) for row in wt_raw["acTargets"]),
        early_targets=tuple(tuple(row) for row in wt_raw["earlyTargets"]),
        late_opportunities=tuple(tuple(row) for row in wt_raw["lateOpportunities"]),
        ac_opportunities=tuple(tuple(row) for row in wt_raw["acOpportunities"]),
        early_opportunities=tuple(tuple(row) for row in wt_raw["earlyOpportunities"]),
        forced_fixed_late=tuple(tuple(row) for row in wt_raw["forcedFixedLate"]),
        forced_fixed_ac=tuple(tuple(row) for row in wt_raw["forcedFixedAc"]),
        forced_fixed_early=tuple(tuple(row) for row in wt_raw["forcedFixedEarly"]),
    )

    m_raw = payload["metrics"]
    other_raw = m_raw.get("otherPatterns")
    metrics = Metrics(
        singles=tuple(m_raw["singles"]),
        hours=tuple(m_raw["hours"]),
        capacities=tuple(m_raw["capacities"]),
        weekly_singles=tuple(tuple(row) for row in m_raw["weeklySingles"]),
        late=tuple(tuple(row) for row in m_raw["late"]),
        ac=tuple(tuple(row) for row in m_raw["ac"]),
        early=tuple(tuple(row) for row in m_raw["early"]),
        bc=tuple(tuple(row) for row in m_raw["bc"]),
        ab=tuple(tuple(row) for row in m_raw["ab"]),
        late_targets=tuple(tuple(row) for row in m_raw["lateTargets"]),
        ac_targets=tuple(tuple(row) for row in m_raw["acTargets"]),
        early_targets=tuple(tuple(row) for row in m_raw["earlyTargets"]),
        other_patterns=(
            tuple(tuple(tuple(row) for row in mat) for mat in other_raw)
            if other_raw is not None
            else None
        ),
    )

    role_closures = tuple(
        RoleClosureRecord(
            date=date.fromisoformat(c["date"]),
            shift_id=UUID(c["shiftId"]),
            role_id=UUID(c["roleId"]),
            original_staff_id=UUID(c["originalStaffId"]),
            reason=c["reason"],
        )
        for c in payload["roleClosures"]
    )

    substitution_needs = tuple(
        SubstitutionNeed(
            date=date.fromisoformat(s["date"]),
            shift_id=UUID(s["shiftId"]),
            role_id=UUID(s["roleId"]),
            original_staff_id=UUID(s["originalStaffId"]),
            eligible_candidates=tuple(UUID(cid) for cid in s["eligibleCandidates"]),
            excluded_reasons={
                UUID(sid): tuple(reasons) for sid, reasons in s["excludedReasons"].items()
            },
        )
        for s in payload["substitutionNeeds"]
    )

    return NormalSnapshot(
        actual_assignments=tuple(_deserialize_assignment(a) for a in payload["actualAssignments"]),
        virtual_assignments=tuple(_deserialize_assignment(a) for a in payload["virtualAssignments"]),
        traced_assignments=tuple(_deserialize_traced(a) for a in payload["tracedAssignments"]),
        weekly_targets=wt,
        metrics=metrics,
        score=tuple(score_items),
        ac_priority=ac_priority,
        proven_prefix=proven_prefix,
        saturday_pair_count=saturday_pair_count,
        saturday_pair_proven=saturday_pair_proven,
        role_closures=role_closures,
        substitution_needs=substitution_needs,
    )


def serialize_final_snapshot(
    final_snapshot: FinalSnapshot,
    *,
    solver_info: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Serialize a verified Round-2 FinalSnapshot to JSON-ready dict."""
    return {
        "assignments": [_serialize_assignment(a) for a in final_snapshot.assignments],
        "backfillAssignments": [_serialize_assignment(a) for a in final_snapshot.backfill_assignments],
        "tracedAssignments": [_serialize_traced(a) for a in final_snapshot.traced_assignments],
        "backfillSteps": [
            {
                "roundIndex": step.round_index,
                "staffId": str(step.staff_id),
                "date": step.date.isoformat(),
                "assignments": [_serialize_assignment(a) for a in step.assignments],
                "currentMinutesBefore": step.current_minutes_before,
                "addedMinutes": step.added_minutes,
                "currentMinutesAfter": step.current_minutes_after,
                "tier": step.tier,
            }
            for step in final_snapshot.backfill_steps
        ],
        "preRestTraces": [
            {
                "staffId": str(trace.staff_id),
                "date": trace.date.isoformat(),
                "status": trace.status,
                "filledShifts": [_serialize_assignment(a) for a in trace.filled_shifts],
                "source": trace.source,
            }
            for trace in final_snapshot.pre_rest_traces
        ],
        "remainingShortfalls": [
            {
                "date": sf.date.isoformat(),
                "weekday": sf.weekday,
                "shiftId": str(sf.shift_id),
                "roleId": str(sf.role_id) if sf.role_id is not None else None,
                "countingMode": sf.counting_mode,
                "targetCount": sf.target_count,
                "assignedCount": sf.assigned_count,
                "shortfall": sf.shortfall,
                "closedRoles": [str(rid) for rid in sf.closed_roles],
            }
            for sf in final_snapshot.remaining_shortfalls
        ],
        "staffSummaries": [
            {
                "staffId": str(s.staff_id),
                "capacityMinutes": s.capacity_minutes,
                "normalMinutes": s.normal_minutes,
                "backfillMinutes": s.backfill_minutes,
                "finalMinutes": s.final_minutes,
                "normalRatio": _serialize_rational(s.normal_ratio) if s.normal_ratio is not None else None,
                "normalSingles": s.normal_singles,
                "finalSingles": s.final_singles,
                "normalSaturdayShifts": s.normal_saturday_shifts,
                "finalSaturdayShifts": s.final_saturday_shifts,
                "normalSaturdayPairs": s.normal_saturday_pairs,
                "finalSaturdayPairs": s.final_saturday_pairs,
            }
            for s in final_snapshot.staff_summaries
        ],
        "finalSaturdayPairCount": final_snapshot.final_saturday_pair_count,
        "solverInfo": deepcopy(dict(solver_info)) if solver_info is not None else None,
    }


def deserialize_final_snapshot(payload: Mapping[str, Any]) -> FinalSnapshot:
    """Losslessly reconstruct FinalSnapshot from persisted final_json dict."""
    backfill_steps = tuple(
        BackfillStep(
            round_index=_parse_strict_int(step["roundIndex"], field="backfillSteps.roundIndex"),
            staff_id=UUID(step["staffId"]),
            date=date.fromisoformat(step["date"]),
            assignments=tuple(_deserialize_assignment(a) for a in step["assignments"]),
            current_minutes_before=_parse_strict_int(step["currentMinutesBefore"], field="backfillSteps.currentMinutesBefore"),
            added_minutes=_parse_strict_int(step["addedMinutes"], field="backfillSteps.addedMinutes"),
            current_minutes_after=_parse_strict_int(step["currentMinutesAfter"], field="backfillSteps.currentMinutesAfter"),
            tier=step["tier"],
        )
        for step in payload["backfillSteps"]
    )

    pre_rest_traces = tuple(
        PreRestTrace(
            staff_id=UUID(trace["staffId"]),
            date=date.fromisoformat(trace["date"]),
            status=trace["status"],
            filled_shifts=tuple(_deserialize_assignment(a) for a in trace["filledShifts"]),
            source=trace["source"],
        )
        for trace in payload["preRestTraces"]
    )

    remaining_shortfalls = tuple(
        RemainingShortfall(
            date=date.fromisoformat(sf["date"]),
            weekday=_parse_strict_int(sf["weekday"], field="remainingShortfalls.weekday"),
            shift_id=UUID(sf["shiftId"]),
            role_id=UUID(sf["roleId"]) if sf.get("roleId") is not None else None,
            counting_mode=sf["countingMode"],
            target_count=_parse_strict_int(sf["targetCount"], field="remainingShortfalls.targetCount"),
            assigned_count=_parse_strict_int(sf["assignedCount"], field="remainingShortfalls.assignedCount"),
            shortfall=_parse_strict_int(sf["shortfall"], field="remainingShortfalls.shortfall"),
            closed_roles=tuple(UUID(rid) for rid in sf["closedRoles"]),
        )
        for sf in payload["remainingShortfalls"]
    )

    staff_summaries = tuple(
        StageStaffSummary(
            staff_id=UUID(s["staffId"]),
            capacity_minutes=_parse_strict_int(s["capacityMinutes"], field="staffSummaries.capacityMinutes"),
            normal_minutes=_parse_strict_int(s["normalMinutes"], field="staffSummaries.normalMinutes"),
            backfill_minutes=_parse_strict_int(s["backfillMinutes"], field="staffSummaries.backfillMinutes"),
            final_minutes=_parse_strict_int(s["finalMinutes"], field="staffSummaries.finalMinutes"),
            normal_ratio=(
                _deserialize_rational(s["normalRatio"], field="staffSummaries.normalRatio")
                if s.get("normalRatio") is not None
                else None
            ),
            normal_singles=_parse_strict_int(s["normalSingles"], field="staffSummaries.normalSingles"),
            final_singles=_parse_strict_int(s["finalSingles"], field="staffSummaries.finalSingles"),
            normal_saturday_shifts=_parse_strict_int(s["normalSaturdayShifts"], field="staffSummaries.normalSaturdayShifts"),
            final_saturday_shifts=_parse_strict_int(s["finalSaturdayShifts"], field="staffSummaries.finalSaturdayShifts"),
            normal_saturday_pairs=_parse_strict_int(s["normalSaturdayPairs"], field="staffSummaries.normalSaturdayPairs"),
            final_saturday_pairs=_parse_strict_int(s["finalSaturdayPairs"], field="staffSummaries.finalSaturdayPairs"),
        )
        for s in payload["staffSummaries"]
    )

    return FinalSnapshot(
        assignments=tuple(_deserialize_assignment(a) for a in payload["assignments"]),
        backfill_assignments=tuple(_deserialize_assignment(a) for a in payload["backfillAssignments"]),
        traced_assignments=tuple(_deserialize_traced(a) for a in payload["tracedAssignments"]),
        backfill_steps=backfill_steps,
        pre_rest_traces=pre_rest_traces,
        remaining_shortfalls=remaining_shortfalls,
        staff_summaries=staff_summaries,
        final_saturday_pair_count=_parse_strict_int(payload["finalSaturdayPairCount"], field="finalSaturdayPairCount"),
    )


def reconstruct_month_input(
    input_snapshot: Mapping[str, Any],
    normal_payload: Mapping[str, Any],
) -> MonthInput:
    """Reconstruct MonthInput strictly from persisted input_json and normal_json without silent fallback."""
    norm = normal_payload["normalization"]
    occupied = [
        (UUID(item["staffId"]), date.fromisoformat(item["date"]))
        for item in norm["occupied"]
    ]
    raw_rest_plans = norm["restPlans"]
    selected_rests = {
        UUID(sid): [date.fromisoformat(d) for d in plan["restDates"]]
        for sid, plan in raw_rest_plans.items()
    }
    expected_ft_ids = {
        UUID(str(person["staffId"]))
        for person in input_snapshot["configuration"].get("staff", ())
        if person.get("employmentType") == "FT"
    }
    if set(selected_rests) != expected_ft_ids:
        raise ValueError(
            "Persisted normalization.restPlans staff set does not match configuration FT staff"
        )

    rebuilt = build_month_input(
        input_snapshot["configuration"],
        policy=input_snapshot["effectivePolicy"],
        seed=_parse_strict_int(norm["seed"], field="normalization.seed"),
        occupied=occupied,
        selected_rests=selected_rests,
    )

    if rebuilt.weekend_day_count != _parse_strict_int(norm["weekendDayCount"], field="normalization.weekendDayCount"):
        raise ValueError("Persisted normalization.weekendDayCount does not match reconstructed calendar")
    if rebuilt.regular_closure_day_count != _parse_strict_int(
        norm["regularClosureDayCount"], field="normalization.regularClosureDayCount"
    ):
        raise ValueError("Persisted normalization.regularClosureDayCount does not match reconstructed calendar")

    for sid, plan in rebuilt.rest_plans.items():
        saved = raw_rest_plans[str(sid)]
        checks = (
            ("allowanceMinutes", plan.allowance_minutes),
            ("personalMinutes", plan.personal_minutes),
            ("shortfallMinutes", plan.shortfall_minutes),
            ("remainderMinutes", plan.remainder_minutes),
            ("capacityMinutes", plan.capacity_minutes),
            ("assignedRestMinutes", plan.assigned_rest_minutes),
            ("availableDayCount", plan.available_day_count),
            ("wholeDaysNeeded", plan.whole_days_needed),
        )
        for key, expected_val in checks:
            if _parse_strict_int(saved[key], field=f"normalization.restPlans[{sid}].{key}") != expected_val:
                raise ValueError(f"Persisted normalization.restPlans[{sid}].{key} mismatch")
        if saved.get("submissionState") != plan.submission_state:
            raise ValueError(f"Persisted normalization.restPlans[{sid}].submissionState mismatch")

    return rebuilt


def _derive_role_closures(month_input: MonthInput) -> tuple[RoleClosureRecord, ...]:
    rests_map = {sid: frozenset(plan.rest_dates) for sid, plan in month_input.rest_plans.items()}
    records: list[RoleClosureRecord] = []
    for day in month_input.in_month_days:
        if not day.counts_for_month_metrics:
            continue
        rests_today = frozenset(sid for sid, rdates in rests_map.items() if day.date in rdates)
        for fixed in day.fixed:
            staff_avail = day.available.get(fixed.staff_id, frozenset()) - day.off.get(fixed.staff_id, frozenset())
            if not (fixed.shift_id in staff_avail and fixed.staff_id not in rests_today) and not fixed.allow_substitution:
                records.append(
                    RoleClosureRecord(
                        date=day.date,
                        shift_id=fixed.shift_id,
                        role_id=fixed.role_id,
                        original_staff_id=fixed.staff_id,
                    )
                )
    records.sort(key=lambda r: (r.date, str(r.shift_id), str(r.role_id), str(r.original_staff_id)))
    return tuple(records)


def verify_normal_snapshot(month_input: MonthInput, normal_snapshot: NormalSnapshot) -> tuple[str, ...]:
    """Independently verify MonthInput normalization and Round-1 NormalSnapshot without CP-SAT."""
    errors: list[str] = []

    selected_rests = {sid: plan.rest_dates for sid, plan in month_input.rest_plans.items()}
    expected_ft_ids = {s.staff_id for s in month_input.config.staff if s.employment_type == "FT"}
    verified_input = month_input
    if set(selected_rests) != expected_ft_ids:
        errors.append("MONTH_INPUT_REST_PLANS_STAFF_MISMATCH")
    else:
        try:
            expected_input = build_month_input(
                month_input.config,
                policy=month_input.policy,
                seed=month_input.seed,
                occupied=month_input.occupied,
                selected_rests=selected_rests,
            )
        except ValueError as exc:
            errors.append(f"MONTH_INPUT_INVALID: {exc}")
        else:
            verified_input = expected_input
            if month_input.days != expected_input.days:
                errors.append("MONTH_INPUT_DAYS_MISMATCH")
            if month_input.rest_plans != expected_input.rest_plans:
                errors.append("MONTH_INPUT_REST_PLANS_MISMATCH")
            if month_input.weekend_day_count != expected_input.weekend_day_count:
                errors.append("MONTH_INPUT_WEEKEND_COUNT_MISMATCH")
            if month_input.regular_closure_day_count != expected_input.regular_closure_day_count:
                errors.append("MONTH_INPUT_CLOSURE_COUNT_MISMATCH")

    rests = {sid: plan.rest_dates for sid, plan in verified_input.rest_plans.items()}
    max_shifts = int(verified_input.policy["dailyRules"]["maxShifts"])
    errors.extend(
        violations(
            verified_input.config,
            verified_input.days,
            rests,
            normal_snapshot.actual_assignments,
            virtual_assignments=normal_snapshot.virtual_assignments,
            max_shifts=max_shifts,
        )
    )

    names = objective_names(normal_snapshot.ac_priority)
    if len(normal_snapshot.score) != len(names):
        errors.append(
            f"NORMAL_SCORE_LENGTH_MISMATCH: expected {len(names)}, got {len(normal_snapshot.score)}"
        )
    if not (0 <= normal_snapshot.proven_prefix <= len(names)):
        errors.append(f"NORMAL_PROVEN_PREFIX_OUT_OF_RANGE: {normal_snapshot.proven_prefix}")
    if normal_snapshot.saturday_pair_proven and normal_snapshot.proven_prefix < len(names):
        errors.append("NORMAL_SATURDAY_PAIR_PROVEN_REQUIRES_FULL_PREFIX")

    expected_closures = _derive_role_closures(verified_input)
    actual_closures = tuple(
        sorted(
            normal_snapshot.role_closures,
            key=lambda r: (r.date, str(r.shift_id), str(r.role_id), str(r.original_staff_id)),
        )
    )
    if actual_closures != expected_closures:
        errors.append("NORMAL_ROLE_CLOSURES_MISMATCH")

    expected_wt = compute_weekly_targets(verified_input)
    if normal_snapshot.weekly_targets != expected_wt:
        errors.append("NORMAL_WEEKLY_TARGETS_MISMATCH")

    known_shift_ids = {s.shift_id for s in verified_input.config.shifts}
    unknown_shifts = [
        a.shift_id
        for a in (*normal_snapshot.actual_assignments, *normal_snapshot.virtual_assignments)
        if a.shift_id not in known_shift_ids
    ]
    if unknown_shifts:
        errors.append(f"NORMAL_UNKNOWN_SHIFT: {unknown_shifts[0]}")
    else:
        try:
            expected_metrics, expected_sat_pairs = extract_month_metrics(
                verified_input,
                normal_snapshot.actual_assignments,
                normal_snapshot.virtual_assignments,
                weekly_targets=expected_wt,
            )
            expected_score = independent_score(expected_metrics, ac_priority=normal_snapshot.ac_priority)
        except (KeyError, ValueError) as exc:
            errors.append(f"NORMAL_METRICS_ERROR: {exc}")
        else:
            if normal_snapshot.metrics != expected_metrics:
                errors.append("NORMAL_METRICS_MISMATCH")
            if normal_snapshot.score != expected_score:
                errors.append("NORMAL_SCORE_MISMATCH")
            if normal_snapshot.saturday_pair_count != expected_sat_pairs:
                errors.append(
                    f"NORMAL_SATURDAY_PAIR_COUNT_MISMATCH: expected {expected_sat_pairs}, got {normal_snapshot.saturday_pair_count}"
                )

    actual_counter = Counter(
        (a.staff_id, a.date, a.shift_id, a.role_id) for a in normal_snapshot.actual_assignments
    )
    traced_counter = Counter(
        (a.staff_id, a.date, a.shift_id, a.role_id) for a in normal_snapshot.traced_assignments
    )
    if traced_counter != actual_counter:
        errors.append("NORMAL_TRACED_ASSIGNMENTS_MISMATCH")
    for row in normal_snapshot.traced_assignments:
        if row.stage != "NORMAL" or row.source not in _NORMAL_SOURCES:
            errors.append(f"NORMAL_TRACED_SOURCE_INVALID: {row.stage}/{row.source}")
        if row.pre_rest_date is not None or row.backfill_round is not None:
            errors.append("NORMAL_TRACED_BACKFILL_FIELDS_FORBIDDEN")

    return tuple(dict.fromkeys(errors))


def verify_protection(mi, normal, solver_info):
    """Compare independently recomputed individual metrics to the frozen baseline."""
    info = (solver_info or {}).get("backfill") or {}
    if info.get("status") not in ("OPTIMAL", "PARTIAL"):
        return ()
    limits = info.get("protection", {})
    expected = {
        str(s)
        for s, plan in mi.rest_plans.items()
        if plan.personal_minutes >= plan.allowance_minutes
    }
    if set(limits) != expected:
        return ("PROTECTED_STAFF_MISMATCH",)
    metrics = normal.metrics
    wt = normal.weekly_targets
    sat = Counter(
        a.staff_id for a in normal.actual_assignments if a.date.weekday() == 5
    )
    for i, sid in enumerate(wt.staff_ids):
        if str(sid) not in expected:
            continue
        bound = limits[str(sid)]
        if (
            metrics.hours[i] < bound["minutes"]
            or metrics.singles[i] > bound["singles"]
            or sat[sid] > bound["saturday"]
            or len(bound["weekly"]) != len(wt.weeks)
        ):
            return ("PROTECTED_MONTH_CHANGED",)
        for w, (late, ac, early) in enumerate(bound["weekly"]):
            if (
                metrics.late[w][i] > late
                or abs(metrics.ac[w][i] - wt.ac_targets[w][i]) > ac
                or abs(metrics.early[w][i] - wt.early_targets[w][i]) > early
            ):
                return ("PROTECTED_WEEK_CHANGED",)
    return ()


def verify_final_snapshot(
    month_input: MonthInput,
    normal_snapshot: NormalSnapshot,
    final_snapshot: FinalSnapshot,
) -> tuple[str, ...]:
    """Independently verify Round-1 normal checkpoint and Round-2 final snapshot before atomic publish."""
    errors: list[str] = list(verify_normal_snapshot(month_input, normal_snapshot))
    if errors:
        return tuple(dict.fromkeys(errors))

    try:
        errors.extend(final_violations(month_input, normal_snapshot, final_snapshot))
    except (KeyError, ValueError) as exc:
        errors.append(f"FINAL_VERIFICATION_ERROR: {exc}")

    if len(final_snapshot.traced_assignments) != len(final_snapshot.assignments):
        errors.append("FINAL_TRACED_COUNT_MISMATCH")
    normal_part = [row for row in final_snapshot.traced_assignments if row.stage == "NORMAL"]
    extra_part = [row for row in final_snapshot.traced_assignments if row.stage == "FINAL_EXTRA"]
    if len(normal_part) + len(extra_part) != len(final_snapshot.traced_assignments):
        errors.append("FINAL_TRACED_STAGE_INVALID")
    if Counter(normal_part) != Counter(normal_snapshot.traced_assignments):
        errors.append("FINAL_NORMAL_TRACED_MISMATCH")
    if any(row.source != "EXTRA_BACKFILL" for row in extra_part):
        errors.append("FINAL_EXTRA_TRACED_SOURCE_INVALID")

    return tuple(dict.fromkeys(errors))
