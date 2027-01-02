"""Pure domain data models (D-API-01: zero internal module dependencies)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction
from typing import Literal
from uuid import UUID

AssignmentSource = Literal[
    "PERSONAL_REQUIRED",
    "FIXED",
    "SUBSTITUTE",
    "NORMAL_SYSTEM",
    "EXTRA_BACKFILL",
]
AssignmentStage = Literal["NORMAL", "FINAL_EXTRA"]
PreRestDayStatus = Literal["UNFILLED", "PARTIALLY_FILLED", "FULLY_FILLED"]
BackfillTier = Literal["DOUBLE", "SINGLE"]


@dataclass(frozen=True)
class Metrics:
    singles: tuple[int, ...]
    hours: tuple[int, ...]
    capacities: tuple[int, ...]
    weekly_singles: tuple[tuple[int, ...], ...]
    late: tuple[tuple[int, ...], ...]
    ac: tuple[tuple[int, ...], ...]
    early: tuple[tuple[int, ...], ...]
    bc: tuple[tuple[int, ...], ...]
    ab: tuple[tuple[int, ...], ...]
    late_targets: tuple[tuple[int, ...], ...]
    ac_targets: tuple[tuple[int, ...], ...]
    early_targets: tuple[tuple[int, ...], ...]
    other_patterns: tuple[tuple[tuple[int, ...], ...], ...] | None = None


@dataclass(frozen=True)
class Assignment:
    staff_id: UUID
    date: date
    shift_id: UUID
    role_id: UUID


@dataclass(frozen=True)
class WeeklyTargets:
    weeks: tuple[int, ...]
    staff_ids: tuple[UUID, ...]
    late_targets: tuple[tuple[int, ...], ...]
    ac_targets: tuple[tuple[int, ...], ...]
    early_targets: tuple[tuple[int, ...], ...]
    late_opportunities: tuple[tuple[int, ...], ...]
    ac_opportunities: tuple[tuple[int, ...], ...]
    early_opportunities: tuple[tuple[int, ...], ...]
    forced_fixed_late: tuple[tuple[int, ...], ...]
    forced_fixed_ac: tuple[tuple[int, ...], ...]
    forced_fixed_early: tuple[tuple[int, ...], ...]


@dataclass(frozen=True)
class RoleClosureRecord:
    date: date
    shift_id: UUID
    role_id: UUID
    original_staff_id: UUID
    reason: Literal["FIXED_STAFF_UNAVAILABLE_NO_SUBSTITUTION"] = "FIXED_STAFF_UNAVAILABLE_NO_SUBSTITUTION"


@dataclass(frozen=True)
class SubstitutionNeed:
    date: date
    shift_id: UUID
    role_id: UUID
    original_staff_id: UUID
    eligible_candidates: tuple[UUID, ...]
    excluded_reasons: dict[UUID, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class TracedAssignment:
    staff_id: UUID
    date: date
    shift_id: UUID
    role_id: UUID
    stage: AssignmentStage
    source: AssignmentSource
    pre_rest_date: date | None = None
    backfill_round: int | None = None


@dataclass(frozen=True)
class PreRestTrace:
    staff_id: UUID
    date: date
    status: PreRestDayStatus
    filled_shifts: tuple[Assignment, ...]
    source: Literal["SYSTEM_PRE_REST"] = "SYSTEM_PRE_REST"


@dataclass(frozen=True)
class RemainingShortfall:
    date: date
    weekday: int
    shift_id: UUID
    role_id: UUID | None
    counting_mode: Literal["INDEPENDENT", "SHARED"]
    target_count: int
    assigned_count: int
    shortfall: int
    closed_roles: tuple[UUID, ...] = ()


@dataclass(frozen=True)
class StageStaffSummary:
    staff_id: UUID
    capacity_minutes: int
    normal_minutes: int
    backfill_minutes: int
    final_minutes: int
    normal_ratio: Fraction | None
    normal_singles: int
    final_singles: int
    normal_saturday_shifts: int
    final_saturday_shifts: int
    normal_saturday_pairs: int
    final_saturday_pairs: int


@dataclass(frozen=True)
class BackfillStep:
    round_index: int
    staff_id: UUID
    date: date
    assignments: tuple[Assignment, ...]
    current_minutes_before: int
    added_minutes: int
    current_minutes_after: int
    tier: BackfillTier


@dataclass(frozen=True)
class NormalSnapshot:
    actual_assignments: tuple[Assignment, ...]
    virtual_assignments: tuple[Assignment, ...]
    traced_assignments: tuple[TracedAssignment, ...]
    weekly_targets: WeeklyTargets
    metrics: Metrics
    score: tuple[int | Fraction, ...]
    proven_prefix: int
    saturday_pair_count: int
    saturday_pair_proven: bool
    role_closures: tuple[RoleClosureRecord, ...]
    substitution_needs: tuple[SubstitutionNeed, ...]
    ac_priority: bool = False


@dataclass(frozen=True)
class FinalSnapshot:
    assignments: tuple[Assignment, ...]
    backfill_assignments: tuple[Assignment, ...]
    traced_assignments: tuple[TracedAssignment, ...]
    backfill_steps: tuple[BackfillStep, ...]
    pre_rest_traces: tuple[PreRestTrace, ...]
    remaining_shortfalls: tuple[RemainingShortfall, ...]
    staff_summaries: tuple[StageStaffSummary, ...]
    final_saturday_pair_count: int

    @property
    def normal_singles_by_staff(self) -> Mapping[UUID, int]:
        return {s.staff_id: s.normal_singles for s in self.staff_summaries}

    @property
    def final_singles_by_staff(self) -> Mapping[UUID, int]:
        return {s.staff_id: s.final_singles for s in self.staff_summaries}
