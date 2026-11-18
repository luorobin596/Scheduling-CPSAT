"""D-API-03 complete configuration, validated before starting a write transaction."""

from datetime import date
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", alias_generator=to_camel)


Count = Annotated[int, Field(strict=True, ge=0)]
Day = Annotated[int, Field(strict=True, ge=0, le=6)]
Clock = Annotated[str, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]
Name = Annotated[str, Field(min_length=1, pattern=r"\S")]
Month = Annotated[str, Field(pattern=r"^[0-9]{4}-(?:0[1-9]|1[0-2])$")]
Color = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]


def unique(values, label):
    values = list(values)
    result = set(values)
    if len(result) != len(values):
        raise ValueError(f"Duplicate {label}")
    return result


class Weekly(Payload):
    weekday: Day
    shift_ids: list[UUID]


def cells(rows):
    unique((row.weekday for row in rows), "weekday")
    return {(row.weekday, s) for row in rows for s in unique(row.shift_ids, "shift")}


class Calendar(Payload):
    timezone: str
    closed_weekdays: list[Day]
    weekly_open: list[Weekly]

    @field_validator("timezone")
    @classmethod
    def known_zone(cls, v):
        try:
            ZoneInfo(v)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("Unknown timezone") from exc
        return v


class Shift(Payload):
    shift_id: UUID
    name: Name
    start_time: Clock
    end_time: Clock
    paid_minutes: Count

    @model_validator(mode="after")
    def same_day(self):
        if self.end_time <= self.start_time:
            raise ValueError("Shift must end later on the same day")
        return self


class Role(Payload):
    role_id: UUID
    name: Name
    weekly_open: list[Weekly]


class RoleRequirement(Payload):
    role_id: UUID
    minimum_count: Count
    maximum_count: Count

    @model_validator(mode="after")
    def bounds(self):
        if self.minimum_count > self.maximum_count:
            raise ValueError("Role minimum exceeds maximum")
        return self


class Slot(Payload):
    weekday: Day
    shift_id: UUID
    target_count: Count
    minimum_full_time: Count
    maximum_count: Count

    @model_validator(mode="after")
    def bounds(self):
        if not self.minimum_full_time <= self.target_count <= self.maximum_count:
            raise ValueError("Expected minimumFullTime <= targetCount <= maximumCount")
        return self


class IndependentSlot(Slot):
    role_id: UUID


class SharedSlot(Slot):
    role_requirements: list[RoleRequirement]


class DailyMinimum(Payload):
    weekday: Day
    role_id: UUID
    minimum_count: Count


class Shared(Payload):
    counting_mode: Literal["SHARED"]
    slots: list[SharedSlot]
    daily_distinct_minimums: list[DailyMinimum]


class Independent(Payload):
    counting_mode: Literal["INDEPENDENT"]
    slots: list[IndependentSlot]
    daily_distinct_minimums: list[DailyMinimum]


class Staff(Payload):
    staff_id: UUID
    employee_number: Annotated[int, Field(strict=True, gt=0)] | None
    name: Name
    employment_type: Literal["FT", "PT"]
    role_ids: Annotated[list[UUID], Field(min_length=1)]
    available_weekly: list[Weekly]


class Fixed(Payload):
    template_id: UUID
    weekday: Day
    shift_id: UUID
    role_id: UUID
    staff_id: UUID
    allow_substitution: Annotated[bool, Field(strict=True)]


class Period(Payload):
    month: Month
    closed_dates: list[date]


class LeaveDay(Payload):
    date: date
    kind: Literal["FULL_OFF", "PARTIAL_OFF"]
    off_shift_ids: list[UUID]


class Request(Payload):
    staff_id: UUID
    submission_state: Literal["SUBMITTED", "NOT_SUBMITTED"]
    days: list[LeaveDay]


class RoleBindings(Payload):
    extra_role_ids: list[UUID]
    special_pair_role_id: UUID | None


class Patterns(Payload):
    late: list[list[UUID]]
    early: list[list[UUID]]
    combination: list[UUID]
    other: list[list[UUID]]


class Comfort(Payload):
    applicable_weekdays: list[Day]
    ac_target: Count
    other_late_target: Count
    early_target: Count
    pattern_mapping: Patterns


class Presentation(Payload):
    role_text_colors: dict[UUID, Color]
    source_colors: dict[str, Color]


class Configuration(Payload):
    schema_version: Literal[1]
    calendar: Calendar
    shifts: Annotated[list[Shift], Field(min_length=1)]
    roles: Annotated[list[Role], Field(min_length=1)]
    coverage: Shared | Independent = Field(discriminator="counting_mode")
    staff: list[Staff]
    fixed_assignments: list[Fixed]
    period: Period
    requests: list[Request]
    mode: Literal["COMFORT"]
    role_bindings: RoleBindings
    comfort_policy: Comfort
    presentation: Presentation

    @model_validator(mode="after")
    def references(self):
        shift_ids = unique((s.shift_id for s in self.shifts), "shiftId")
        role_ids = unique((r.role_id for r in self.roles), "roleId")
        staff_ids = unique((s.staff_id for s in self.staff), "staffId")
        unique((s.employee_number for s in self.staff if s.employee_number is not None), "employeeNumber")
        open_cells = cells(self.calendar.weekly_open)
        closed = unique(self.calendar.closed_weekdays, "closed weekday")
        if any(day in closed or s not in shift_ids for day, s in open_cells):
            raise ValueError("Invalid business hours")
        opened = {r.role_id: cells(r.weekly_open) for r in self.roles}
        if any(slots - open_cells for slots in opened.values()):
            raise ValueError("Role open outside business hours")
        bindings = unique(self.role_bindings.extra_role_ids, "extra role")
        if self.role_bindings.special_pair_role_id is not None:
            bindings.add(self.role_bindings.special_pair_role_id)
        if (bindings | self.presentation.role_text_colors.keys()) - role_ids:
            raise ValueError("Unknown role reference")

        by_staff = {s.staff_id: s for s in self.staff}
        for s in self.staff:
            if unique(s.role_ids, "staff role") - role_ids or cells(s.available_weekly) - open_cells:
                raise ValueError("Invalid staff qualification or availability")
        unique((f.template_id for f in self.fixed_assignments), "templateId")
        for f in self.fixed_assignments:
            if (f.staff_id not in staff_ids or f.role_id not in by_staff[f.staff_id].role_ids
                    or (f.weekday, f.shift_id) not in opened[f.role_id]
                    or by_staff[f.staff_id].employment_type != "FT"):
                raise ValueError("Invalid fixed assignment")
        self.check_coverage(opened)
        unique(self.comfort_policy.applicable_weekdays, "applicable weekday")
        mapping = self.comfort_policy.pattern_mapping
        for pattern in [*mapping.late, *mapping.early, mapping.combination, *mapping.other]:
            if unique(pattern, "pattern shift") - shift_ids:
                raise ValueError("Unknown pattern shift")
        month = self.period.month
        date.fromisoformat(month + "-01")
        special_dates = unique(self.period.closed_dates, "closed date")
        if any(d.isoformat()[:7] != month for d in special_dates):
            raise ValueError("Closure outside month")
        unique((r.staff_id for r in self.requests), "staff request")
        for r in self.requests:
            if r.staff_id not in staff_ids or (r.submission_state == "NOT_SUBMITTED" and r.days):
                raise ValueError("Invalid request owner or state")
            unique((d.date for d in r.days), "request date")
            for d in r.days:
                weekday = (d.date.weekday() + 1) % 7
                allowed = {s for day, s in open_cells if day == weekday}
                off = unique(d.off_shift_ids, "off shift")
                if d.date.isoformat()[:7] != month or not off <= allowed:
                    raise ValueError("Invalid leave date or shift")
                if d.kind == "PARTIAL_OFF" and not (off and off < allowed):
                    raise ValueError("Partial leave needs a proper subset of open shifts")
        return self

    def check_coverage(self, opened):
        seen = set()
        for slot in self.coverage.slots:
            cell = (slot.weekday, slot.shift_id)
            if isinstance(slot, IndependentSlot):
                key = (*cell, slot.role_id)
                roles = [slot.role_id]
            else:
                key = cell
                roles = unique((r.role_id for r in slot.role_requirements), "shared role")
                if sum(r.minimum_count for r in slot.role_requirements) > slot.maximum_count:
                    raise ValueError("Shared role minima exceed total maximum")
            if key in seen or not roles or any(cell not in opened.get(r, ()) for r in roles):
                raise ValueError("Duplicate slot or requirement outside role opening")
            seen.add(key)
        unique(((m.weekday, m.role_id) for m in self.coverage.daily_distinct_minimums), "daily minimum")
        for m in self.coverage.daily_distinct_minimums:
            if m.role_id not in opened or not any(d == m.weekday for d, _ in opened[m.role_id]):
                raise ValueError("Invalid daily role minimum")
