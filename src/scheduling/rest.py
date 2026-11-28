from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date
from random import Random
from typing import Any, Literal
from uuid import UUID

from .calendar import Day, expand
from .contracts import Configuration
from .policy import effective_policy

SubmissionState = Literal["SUBMITTED", "NOT_SUBMITTED"]


@dataclass(frozen=True)
class RestPlan:
    allowance_minutes: int
    personal_minutes: int
    shortfall_minutes: int
    remainder_minutes: int
    rest_dates: tuple[date, ...]
    capacity_minutes: int
    assigned_rest_minutes: int = 0
    available_day_count: int = 0
    whole_days_needed: int = 0
    candidate_dates: tuple[date, ...] = ()
    excluded_dates: dict[date, tuple[str, ...]] = field(default_factory=dict)
    submission_state: SubmissionState = "NOT_SUBMITTED"
    source: Literal["SYSTEM_PRE_REST"] = "SYSTEM_PRE_REST"


@dataclass(frozen=True)
class MonthInput:
    config: Configuration
    policy: dict[str, Any]
    days: tuple[Day, ...]
    rest_plans: dict[UUID, RestPlan]
    seed: int
    occupied: frozenset[tuple[UUID, date]]
    weekend_day_count: int = 0
    regular_closure_day_count: int = 0

    @property
    def in_month_days(self) -> tuple[Day, ...]:
        return tuple(d for d in self.days if d.in_month)

    @property
    def out_of_month_days(self) -> tuple[Day, ...]:
        return tuple(d for d in self.days if not d.in_month)

    @property
    def virtual_weekly_days(self) -> tuple[Day, ...]:
        return tuple(d for d in self.days if d.virtual_weekly is not None)

    @property
    def weekly_target_total(self) -> int:
        wt = self.policy["weeklyTargets"]
        return wt["acTarget"] + wt["otherLateTarget"] + wt["earlyTarget"]

    def with_rest_selection(
        self,
        *,
        seed: int | None = None,
        occupied: Iterable[tuple[UUID, date]] | None = None,
        selected_rests: Mapping[UUID, Sequence[date]] | None = None,
    ) -> "MonthInput":
        next_seed = self.seed if seed is None else seed
        next_occupied = self.occupied if occupied is None else frozenset(occupied)
        day_minutes = self.policy["dailyRules"]["capacityMinutes"]
        half_minutes = self.policy["dailyRules"]["halfDayLeaveMinutes"]
        whole_day_minutes = self.policy["systemRestPolicy"]["wholeDayMinutes"]
        plans = rest_plan(
            self.config,
            self.days,
            next_seed,
            next_occupied,
            day_minutes=day_minutes,
            half_minutes=half_minutes,
            whole_day_minutes=whole_day_minutes,
            selected_rests=selected_rests,
        )
        return MonthInput(
            config=self.config,
            policy=self.policy,
            days=self.days,
            rest_plans=plans,
            seed=next_seed,
            occupied=next_occupied,
            weekend_day_count=self.weekend_day_count,
            regular_closure_day_count=self.regular_closure_day_count,
        )


def _month_closure_counts(config: Configuration, days: Sequence[Day]) -> tuple[int, int]:
    month = [d for d in days if d.in_month]
    weekend = sum(d.weekday in (0, 6) for d in month)
    regular_closures = sum(d.weekday in config.calendar.closed_weekdays for d in month)
    return weekend, regular_closures


def rest_plan(
    config: Configuration,
    days: Sequence[Day],
    seed: int,
    occupied: Iterable[tuple[UUID, date]],
    day_minutes: int = 480,
    half_minutes: int = 240,
    *,
    whole_day_minutes: int | None = None,
    selected_rests: Mapping[UUID, Sequence[date]] | None = None,
) -> dict[UUID, RestPlan]:
    """Compute FT institutional capacity, pre-rest candidates, exclusion reasons, and one selection."""
    rest_unit = day_minutes if whole_day_minutes is None else whole_day_minutes
    if day_minutes <= 0 or rest_unit <= 0 or half_minutes < 0:
        raise ValueError("Policy minute units must be positive (and half_minutes >= 0)")

    occupied_set = frozenset(occupied)
    month = [d for d in days if d.in_month]
    weekend, regular_closures = _month_closure_counts(config, days)
    if regular_closures > weekend:
        raise ValueError("UNSUPPORTED_CALENDAR_POLICY")
    allowance = (weekend - regular_closures) * rest_unit

    ft_staff = sorted((s for s in config.staff if s.employment_type == "FT"), key=lambda row: row.staff_id)
    ft_staff_ids = {s.staff_id for s in ft_staff}
    if selected_rests is not None:
        invalid_staff = set(selected_rests) - ft_staff_ids
        if invalid_staff:
            names = ", ".join(sorted(str(sid) for sid in invalid_staff))
            raise ValueError(f"Unknown or non-FT staff in selected_rests: {names}")

    submission_by_staff: dict[UUID, SubmissionState] = {
        r.staff_id: r.submission_state for r in config.requests
    }
    plans: dict[UUID, RestPlan] = {}

    for s in ft_staff:
        person = s.staff_id
        submission_state: SubmissionState = submission_by_staff.get(person, "NOT_SUBMITTED")
        available_days: list[Day] = []
        personal = 0
        candidates: list[date] = []
        excluded: dict[date, tuple[str, ...]] = {}

        for d in month:
            reasons: list[str] = []
            if d.special_closed:
                reasons.append("SPECIAL_CLOSED")
            elif not d.open_shifts:
                reasons.append("REGULAR_CLOSED")
            elif not d.available[person]:
                reasons.append("STAFF_REGULAR_UNAVAILABLE")
            else:
                available_days.append(d)
                if person in d.off:
                    required = d.required.get(person, frozenset())
                    if not required:
                        personal += day_minutes
                        reasons.append("PERSONAL_FULL_OFF")
                    else:
                        if len(required) == 1:
                            personal += half_minutes
                        reasons.append("PERSONAL_PARTIAL_OFF_OR_REQUIRED")
                if any(f.staff_id == person for f in d.fixed):
                    reasons.append("FIXED_ASSIGNMENT")
                if (person, d.date) in occupied_set:
                    reasons.append("OCCUPIED_SUBSTITUTE")

            if reasons:
                excluded[d.date] = tuple(reasons)
            else:
                candidates.append(d.date)

        shortfall = max(0, allowance - personal)
        whole_days_needed, remainder = divmod(shortfall, rest_unit)
        candidate_tuple = tuple(candidates)
        candidate_set = frozenset(candidate_tuple)
        expected_count = min(len(candidates), whole_days_needed)

        if selected_rests is not None and person in selected_rests:
            raw_chosen = tuple(selected_rests[person])
            if len(set(raw_chosen)) != len(raw_chosen):
                raise ValueError(f"Duplicate pre-rest dates selected for {person}")
            if len(raw_chosen) != expected_count:
                raise ValueError(
                    f"Selected {len(raw_chosen)} pre-rest days for {person}, expected {expected_count}"
                )
            for chosen_day in raw_chosen:
                if chosen_day not in candidate_set:
                    why = excluded.get(chosen_day, ("OUT_OF_MONTH",))
                    raise ValueError(f"Ineligible pre-rest date {chosen_day.isoformat()} for {person}: {why}")
            chosen = tuple(sorted(raw_chosen))
        else:
            person_rng = Random(f"{seed}:{person}")
            chosen = tuple(sorted(person_rng.sample(candidates, expected_count)))

        assigned_rest_minutes = len(chosen) * rest_unit
        capacity = len(available_days) * day_minutes - personal - assigned_rest_minutes
        plans[person] = RestPlan(
            allowance_minutes=allowance,
            personal_minutes=personal,
            shortfall_minutes=shortfall,
            remainder_minutes=remainder,
            rest_dates=chosen,
            capacity_minutes=capacity,
            assigned_rest_minutes=assigned_rest_minutes,
            available_day_count=len(available_days),
            whole_days_needed=whole_days_needed,
            candidate_dates=candidate_tuple,
            excluded_dates=excluded,
            submission_state=submission_state,
        )
    return plans


def build_month_input(
    config: Configuration | Mapping[str, Any],
    *,
    policy: Mapping[str, Any] | None = None,
    seed: int = 0,
    occupied: Iterable[tuple[UUID, date]] = (),
    selected_rests: Mapping[UUID, Sequence[date]] | None = None,
) -> MonthInput:
    """Pure-backend entry point returning expanded calendar days, policy, and FT rest/capacity plans."""
    validated = config if isinstance(config, Configuration) else Configuration.model_validate(config)
    expected_policy = effective_policy(validated)
    if policy is None:
        resolved_policy = expected_policy
    else:
        resolved_policy = deepcopy(dict(policy))
        if resolved_policy.get("weeklyTargets") != expected_policy["weeklyTargets"]:
            raise ValueError("Policy weeklyTargets does not match configuration.comfortPolicy")
    days = tuple(expand(validated))
    occupied_set = frozenset(occupied)
    day_minutes = resolved_policy["dailyRules"]["capacityMinutes"]
    half_minutes = resolved_policy["dailyRules"]["halfDayLeaveMinutes"]
    whole_day_minutes = resolved_policy["systemRestPolicy"]["wholeDayMinutes"]
    plans = rest_plan(
        validated,
        days,
        seed,
        occupied_set,
        day_minutes=day_minutes,
        half_minutes=half_minutes,
        whole_day_minutes=whole_day_minutes,
        selected_rests=selected_rests,
    )
    weekend_days, regular_closure_days = _month_closure_counts(validated, days)
    return MonthInput(
        config=validated,
        policy=resolved_policy,
        days=days,
        rest_plans=plans,
        seed=seed,
        occupied=occupied_set,
        weekend_day_count=weekend_days,
        regular_closure_day_count=regular_closure_days,
    )
