"""D-API-03 complete configuration, validated before starting a write transaction."""

from collections import Counter, defaultdict
from datetime import date
from itertools import combinations
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel
from pydantic_core import PydanticCustomError


def _reject_nul_chars(value) -> None:
    if isinstance(value, str):
        if "\x00" in value:
            raise ValueError("字串不可包含 NUL (\\x00) 字元")
    elif isinstance(value, dict):
        for k, v in value.items():
            if isinstance(k, str) and "\x00" in k:
                raise ValueError("欄位名稱不可包含 NUL (\\x00) 字元")
            _reject_nul_chars(v)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_nul_chars(item)


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", alias_generator=to_camel)

    @model_validator(mode="before")
    @classmethod
    def _no_nul_chars(cls, data):
        _reject_nul_chars(data)
        return data


def domain_error(path: str, message: str, *, staff_id=None, day=None, shift_id=None, rule_id="API-REQ-007"):
    ctx = {"path": path, "ruleId": rule_id, "message": message}
    if staff_id is not None:
        ctx["staffId"] = str(staff_id)
    if day is not None:
        ctx["date"] = day.isoformat() if hasattr(day, "isoformat") else str(day)
    if shift_id is not None:
        ctx["shiftId"] = str(shift_id)
    raise PydanticCustomError("domain_rule", "{message}", ctx)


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


FIXED_SHIFT_MINUTES = 240


def _clock_minutes(clock: str) -> int:
    hour, minute = clock.split(":")
    return int(hour) * 60 + int(minute)


class Shift(Payload):
    shift_id: UUID
    name: Name
    start_time: Clock
    end_time: Clock
    paid_minutes: Count

    @model_validator(mode="after")
    def fixed_four_hour_same_day(self):
        if self.end_time <= self.start_time:
            raise ValueError("Shift must end later on the same day")
        if _clock_minutes(self.end_time) - _clock_minutes(self.start_time) != FIXED_SHIFT_MINUTES:
            raise ValueError("首版每班起訖時長固定為 4 小時（240 分鐘）")
        if self.paid_minutes != FIXED_SHIFT_MINUTES:
            raise ValueError("首版每班計薪時數固定為 4 小時（240 分鐘）")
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
    daily_distinct_minimums: list[DailyMinimum] | None = None


class Independent(Payload):
    counting_mode: Literal["INDEPENDENT"]
    slots: list[IndependentSlot]
    daily_distinct_minimums: list[DailyMinimum] | None = None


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
    extra_role_ids: list[UUID] | None = None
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


MAX_STAFF_COUNT = 30
MAX_ROLE_COUNT = 10
MAX_SHIFT_COUNT = 8
MAX_FIXED_ASSIGNMENTS_COUNT = 100


class ClinicSettingsPayload(Payload):
    schema_version: Literal[1]
    calendar: Calendar
    shifts: Annotated[list[Shift], Field(min_length=1)]
    roles: Annotated[list[Role], Field(min_length=1)]
    coverage: Shared | Independent = Field(discriminator="counting_mode")
    staff: list[Staff]
    fixed_assignments: list[Fixed]
    mode: Literal["COMFORT"]
    role_bindings: RoleBindings
    comfort_policy: Comfort
    presentation: Presentation

    def _validate_clinic_references(self):
        if len(self.staff) > MAX_STAFF_COUNT:
            domain_error("configuration.staff", f"員工人數不得超過 {MAX_STAFF_COUNT} 人", rule_id="API-REQ-017")
        if len(self.roles) > MAX_ROLE_COUNT:
            domain_error("configuration.roles", f"職務數量不得超過 {MAX_ROLE_COUNT} 個", rule_id="API-REQ-017")
        if len(self.shifts) > MAX_SHIFT_COUNT:
            domain_error("configuration.shifts", f"班別數量不得超過 {MAX_SHIFT_COUNT} 個", rule_id="API-REQ-017")
        if len(self.fixed_assignments) > MAX_FIXED_ASSIGNMENTS_COUNT:
            domain_error(
                "configuration.fixedAssignments",
                f"每週固定班設定不得超過 {MAX_FIXED_ASSIGNMENTS_COUNT} 筆",
                rule_id="API-REQ-017",
            )
        shift_ids = unique((s.shift_id for s in self.shifts), "shiftId")
        by_shift = {s.shift_id: s for s in self.shifts}
        role_ids = unique((r.role_id for r in self.roles), "roleId")
        staff_ids = unique((s.staff_id for s in self.staff), "staffId")
        unique((s.employee_number for s in self.staff if s.employee_number is not None), "employeeNumber")
        open_cells = cells(self.calendar.weekly_open)
        closed = unique(self.calendar.closed_weekdays, "closed weekday")
        for day, s in open_cells:
            if day in closed or s not in shift_ids:
                domain_error("configuration.calendar.weeklyOpen", "營業時段與固定休診或班別定義衝突",
                             shift_id=s, rule_id="API-REQ-001")
        opened = {r.role_id: cells(r.weekly_open) for r in self.roles}
        for idx, r in enumerate(self.roles):
            extra = opened[r.role_id] - open_cells
            if extra:
                _, bad_shift = min(extra)
                domain_error(f"configuration.roles.{idx}.weeklyOpen", "職務開班超出診所營業範圍",
                             shift_id=bad_shift, rule_id="API-REQ-002")
        bindings = unique(self.role_bindings.extra_role_ids or (), "extra role")
        if self.role_bindings.special_pair_role_id is not None:
            bindings.add(self.role_bindings.special_pair_role_id)
        if (bindings | self.presentation.role_text_colors.keys()) - role_ids:
            domain_error("configuration.roleBindings", "引用未知的職務編號", rule_id="API-REQ-007")

        by_staff = {s.staff_id: s for s in self.staff}
        staff_available = {}
        for idx, s in enumerate(self.staff):
            if unique(s.role_ids, "staff role") - role_ids:
                domain_error(f"configuration.staff.{idx}.roleIds", "員工引用未知的職務",
                             staff_id=s.staff_id, rule_id="API-REQ-007")
            avail = cells(s.available_weekly)
            extra = avail - open_cells
            if extra:
                _, bad_shift = min(extra)
                domain_error(f"configuration.staff.{idx}.availableWeekly", "員工常態時段超出診所營業範圍",
                             staff_id=s.staff_id, shift_id=bad_shift, rule_id="API-REQ-007")
            staff_available[s.staff_id] = avail

        role_limits, shared_limits = self.check_coverage(opened)
        unique((f.template_id for f in self.fixed_assignments), "templateId")
        fixed_per_staff_day = defaultdict(list)
        fixed_per_role_cell = Counter()
        fixed_per_shared_cell = Counter()
        for idx, f in enumerate(self.fixed_assignments):
            path = f"configuration.fixedAssignments.{idx}"
            if f.staff_id not in staff_ids:
                domain_error(path, "固定班引用未知員工", staff_id=f.staff_id, shift_id=f.shift_id, rule_id="API-REQ-013")
            person = by_staff[f.staff_id]
            if person.employment_type != "FT":
                domain_error(path, "固定班僅能指派正職員工", staff_id=f.staff_id, shift_id=f.shift_id, rule_id="CPF-REQ-004")
            if f.role_id not in person.role_ids:
                domain_error(path, "固定班員工不具備指定職務資格", staff_id=f.staff_id, shift_id=f.shift_id, rule_id="CPF-REQ-005")
            cell = (f.weekday, f.shift_id)
            if cell not in opened.get(f.role_id, ()):
                domain_error(path, "固定班超出該職務開班時段", staff_id=f.staff_id, shift_id=f.shift_id, rule_id="CPF-REQ-005")
            if cell not in staff_available[f.staff_id]:
                domain_error(path, "固定班超出員工常態可用時段", staff_id=f.staff_id, shift_id=f.shift_id, rule_id="CPF-REQ-005")
            fixed_per_staff_day[f.staff_id, f.weekday].append((idx, f.shift_id))
            fixed_per_role_cell[f.weekday, f.shift_id, f.role_id] += 1
            fixed_per_shared_cell[f.weekday, f.shift_id] += 1

        for (sid, _weekday), entries in fixed_per_staff_day.items():
            if len(entries) > 2:
                domain_error(f"configuration.fixedAssignments.{entries[-1][0]}", "同一員工單日固定班不得超過兩節",
                             staff_id=sid, shift_id=entries[-1][1], rule_id="CPF-REQ-006")
            for (_, a), (idx_b, b) in combinations(entries, 2):
                if a == b:
                    domain_error(f"configuration.fixedAssignments.{idx_b}", "同一員工不得重複固定於相同時段",
                                 staff_id=sid, shift_id=b, rule_id="CPF-REQ-005")
                sa, sb = by_shift[a], by_shift[b]
                if sa.start_time < sb.end_time and sb.start_time < sa.end_time:
                    domain_error(f"configuration.fixedAssignments.{idx_b}", "同一員工固定班時段重疊",
                                 staff_id=sid, shift_id=b, rule_id="CPF-REQ-005")
        for (weekday, shift_id, role_id), count in fixed_per_role_cell.items():
            limit = role_limits.get((weekday, shift_id, role_id))
            if limit is None or count > limit:
                domain_error("configuration.fixedAssignments", "固定班人數超過職務需求上限",
                             shift_id=shift_id, rule_id="CPF-REQ-004")
        for cell, count in fixed_per_shared_cell.items():
            limit = shared_limits.get(cell)
            if limit is not None and count > limit:
                domain_error("configuration.fixedAssignments", "固定班人數超過共用時段上限",
                             shift_id=cell[1], rule_id="CPF-REQ-004")

        unique(self.comfort_policy.applicable_weekdays, "applicable weekday")
        mapping = self.comfort_policy.pattern_mapping
        for pattern in [*mapping.late, *mapping.early, mapping.combination, *mapping.other]:
            if unique(pattern, "pattern shift") - shift_ids:
                domain_error("configuration.comfortPolicy.patternMapping", "班型映射引用未知班別", rule_id="API-REQ-013")
        late_sets = {frozenset(p) for p in mapping.late}
        early_sets = {frozenset(p) for p in mapping.early}
        if late_sets & early_sets:
            domain_error("configuration.comfortPolicy.patternMapping", "早班與晚班班型映射不得重疊", rule_id="CPF-REQ-013")
        if mapping.combination and mapping.late and frozenset(mapping.combination) not in late_sets:
            domain_error("configuration.comfortPolicy.patternMapping", "指定組合班須包含於晚班映射中", rule_id="CPF-REQ-013")
        return staff_ids, open_cells

    @model_validator(mode="after")
    def validate_clinic(self):
        self._validate_clinic_references()
        return self

    def check_coverage(self, opened):
        seen = set()
        covered_role_cells = set()
        role_limits = {}
        shared_limits = {}
        for idx, slot in enumerate(self.coverage.slots):
            path = f"configuration.coverage.slots.{idx}"
            cell = (slot.weekday, slot.shift_id)
            if isinstance(slot, IndependentSlot):
                key = (*cell, slot.role_id)
                roles = [slot.role_id]
                role_limits[key] = slot.maximum_count
                covered_role_cells.add(key)
            else:
                key = cell
                roles = unique((r.role_id for r in slot.role_requirements), "shared role")
                if sum(r.minimum_count for r in slot.role_requirements) > slot.maximum_count:
                    domain_error(path, "共用職務最低人數總和超過時段上限", shift_id=slot.shift_id, rule_id="API-REQ-002")
                if sum(r.maximum_count for r in slot.role_requirements) < slot.minimum_full_time:
                    domain_error(path, "共用職務人數上限總和低於最低正職需求", shift_id=slot.shift_id, rule_id="API-REQ-002")
                open_here = {r for r, cells_r in opened.items() if cell in cells_r}
                if roles != open_here:
                    domain_error(path, "共用時段須涵蓋該時段所有開班職務", shift_id=slot.shift_id, rule_id="API-REQ-002")
                shared_limits[cell] = slot.maximum_count
                for r in slot.role_requirements:
                    role_limits[(*cell, r.role_id)] = r.maximum_count
                    covered_role_cells.add((*cell, r.role_id))
            if key in seen or not roles or any(cell not in opened.get(r, ()) for r in roles):
                domain_error(path, "時段需求重複或超出職務開班範圍", shift_id=slot.shift_id, rule_id="API-REQ-002")
            seen.add(key)
        expected_role_cells = {(weekday, shift_id, role_id) for role_id, cells_r in opened.items() for weekday, shift_id in cells_r}
        missing = expected_role_cells - covered_role_cells
        if missing:
            _, shift_id, _ = min(missing)
            domain_error("configuration.coverage.slots", "開班職務缺少對應的人力需求設定",
                         shift_id=shift_id, rule_id="API-REQ-002")
        daily_minimums = self.coverage.daily_distinct_minimums or ()
        unique(((m.weekday, m.role_id) for m in daily_minimums), "daily minimum")
        for idx, m in enumerate(daily_minimums):
            if m.role_id not in opened or not any(d == m.weekday for d, _ in opened[m.role_id]):
                domain_error(f"configuration.coverage.dailyDistinctMinimums.{idx}",
                             "每日最低不同人數引用未開班之職務或星期", rule_id="API-REQ-002")
        return role_limits, shared_limits


class MonthlyLeavePayload(Payload):
    month: Month
    closed_dates: list[date] = Field(default_factory=list)
    requests: list[Request] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_month_bounds(self):
        date.fromisoformat(self.month + "-01")
        special_dates = unique(self.closed_dates, "closed date")
        for d in special_dates:
            if d.isoformat()[:7] != self.month:
                domain_error("configuration.period.closedDates", "特殊休診日期超出排班月份", day=d, rule_id="API-REQ-007")
        unique((r.staff_id for r in self.requests), "staff request")
        for idx, r in enumerate(self.requests):
            if r.submission_state == "NOT_SUBMITTED" and r.days:
                domain_error(f"configuration.requests.{idx}", "未提交狀態不得包含排休日期",
                             staff_id=r.staff_id, rule_id="API-REQ-009")
            unique((d.date for d in r.days), "request date")
            for day_idx, d in enumerate(r.days):
                path = f"configuration.requests.{idx}.days.{day_idx}"
                if d.date.isoformat()[:7] != self.month or d.date in special_dates:
                    domain_error(path, "排休日期超出月份或為特殊休診日",
                                 staff_id=r.staff_id, day=d.date, rule_id="API-REQ-007")
                if d.kind == "FULL_OFF" and d.off_shift_ids:
                    domain_error(path, "全天排休不得指定個別休假班別",
                                 staff_id=r.staff_id, day=d.date, rule_id="API-REQ-008")
        return self


class Configuration(ClinicSettingsPayload):
    period: Period
    requests: list[Request]

    @model_validator(mode="after")
    def validate_clinic(self):
        return self

    @model_validator(mode="after")
    def references(self):
        staff_ids, open_cells = self._validate_clinic_references()
        month = self.period.month
        date.fromisoformat(month + "-01")
        special_dates = unique(self.period.closed_dates, "closed date")
        for d in special_dates:
            if d.isoformat()[:7] != month:
                domain_error("configuration.period.closedDates", "特殊休診日期超出排班月份", day=d, rule_id="API-REQ-007")
        unique((r.staff_id for r in self.requests), "staff request")
        for idx, r in enumerate(self.requests):
            if r.staff_id not in staff_ids:
                domain_error(f"configuration.requests.{idx}", "排休引用未知員工", staff_id=r.staff_id, rule_id="API-REQ-007")
            if r.submission_state == "NOT_SUBMITTED" and r.days:
                domain_error(f"configuration.requests.{idx}", "未提交狀態不得包含排休日期",
                             staff_id=r.staff_id, rule_id="API-REQ-009")
            unique((d.date for d in r.days), "request date")
            for day_idx, d in enumerate(r.days):
                path = f"configuration.requests.{idx}.days.{day_idx}"
                weekday = (d.date.weekday() + 1) % 7
                allowed = {s for day, s in open_cells if day == weekday}
                off = unique(d.off_shift_ids, "off shift")
                if d.date.isoformat()[:7] != month or d.date in special_dates:
                    domain_error(path, "排休日期超出月份或為特殊休診日",
                                 staff_id=r.staff_id, day=d.date, rule_id="API-REQ-007")
                if not off <= allowed:
                    bad_shift = min(off - allowed)
                    domain_error(path, "排休班別超出當日營業範圍",
                                 staff_id=r.staff_id, day=d.date, shift_id=bad_shift, rule_id="API-REQ-007")
                if d.kind == "FULL_OFF" and off:
                    domain_error(path, "全天排休不得指定個別休假班別",
                                 staff_id=r.staff_id, day=d.date, rule_id="API-REQ-008")
                if d.kind == "PARTIAL_OFF" and not (off and off < allowed):
                    domain_error(path, "部分排休須選取當日營業班別的真子集",
                                 staff_id=r.staff_id, day=d.date, rule_id="CPF-REQ-011")
        return self


def combine_configuration(
    clinic_settings: ClinicSettingsPayload | dict,
    monthly_leave: MonthlyLeavePayload | dict,
) -> Configuration:
    clinic_data = (
        clinic_settings.model_dump(mode="json", by_alias=True)
        if isinstance(clinic_settings, ClinicSettingsPayload)
        else dict(clinic_settings)
    )
    leave_data = (
        monthly_leave.model_dump(mode="json", by_alias=True)
        if isinstance(monthly_leave, MonthlyLeavePayload)
        else dict(monthly_leave)
    )
    merged = {
        **clinic_data,
        "period": {
            "month": leave_data["month"],
            "closedDates": list(leave_data.get("closedDates", ())),
        },
        "requests": list(leave_data.get("requests", ())),
    }
    return Configuration.model_validate(merged)


def split_configuration(config: Configuration | dict) -> tuple[dict, dict]:
    data = config.model_dump(mode="json", by_alias=True) if isinstance(config, Configuration) else dict(config)
    period = data.get("period") or {}
    clinic = {k: v for k, v in data.items() if k not in ("period", "requests")}
    leave = {
        "month": period.get("month", ""),
        "closedDates": list(period.get("closedDates", ())),
        "requests": list(data.get("requests", ())),
    }
    return clinic, leave
