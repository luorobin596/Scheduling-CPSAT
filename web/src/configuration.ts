export type Shift = {
  shiftId: string;
  name: string;
  startTime: string;
  endTime: string;
  paidMinutes: number;
};

export type WeeklyRow = {
  weekday: number;
  shiftIds: string[];
};

export type CalendarConfig = {
  timezone: string;
  closedWeekdays: number[];
  weeklyOpen: WeeklyRow[];
};

export type Role = {
  roleId: string;
  name: string;
  weeklyOpen: WeeklyRow[];
};

export type RoleRequirement = {
  roleId: string;
  minimumCount: number;
  maximumCount: number;
};

export type CoverageSlot = {
  weekday: number;
  shiftId: string;
  roleId?: string;
  targetCount: number;
  minimumFullTime: number;
  maximumCount: number;
  roleRequirements?: RoleRequirement[];
};

export type DailyDistinctMinimum = {
  weekday: number;
  roleId: string;
  minimumCount: number;
};

export type CoverageConfig = {
  countingMode: "SHARED" | "INDEPENDENT";
  slots: CoverageSlot[];
  dailyDistinctMinimums?: DailyDistinctMinimum[] | null;
};

export type StaffMember = {
  staffId: string;
  employeeNumber: number | null;
  name: string;
  employmentType: "FT" | "PT";
  roleIds: string[];
  availableWeekly: WeeklyRow[];
};

export type FixedAssignment = {
  templateId: string;
  weekday: number;
  shiftId: string;
  roleId: string;
  staffId: string;
  allowSubstitution: boolean;
};

export type FixedDraftRow = {
  templateId: string;
  roleId: string;
  weekday: number | null;
  shiftId: string;
  staffId: string;
  allowSubstitution: boolean;
};

export function fixedToDraftRows(fixed: FixedAssignment[]): FixedDraftRow[] {
  return fixed.map(f => ({
    templateId: f.templateId,
    roleId: f.roleId,
    weekday: f.weekday,
    shiftId: f.shiftId,
    staffId: f.staffId,
    allowSubstitution: f.allowSubstitution,
  }));
}

export function isFixedRowBlank(row: FixedDraftRow): boolean {
  return !row.roleId && row.weekday === null && !row.shiftId && !row.staffId;
}

export function isFixedRowComplete(row: FixedDraftRow): row is FixedAssignment {
  return Boolean(row.roleId && row.weekday !== null && row.shiftId && row.staffId);
}

export function extractCompleteFixedAssignments(rows: FixedDraftRow[]): FixedAssignment[] {
  return rows.filter(isFixedRowComplete).map(row => ({
    templateId: row.templateId,
    roleId: row.roleId,
    weekday: row.weekday,
    shiftId: row.shiftId,
    staffId: row.staffId,
    allowSubstitution: row.allowSubstitution,
  }));
}

export function validateFixedDraftRows(rows: FixedDraftRow[], config?: Configuration): FormattedError[] {
  const roleIds = config ? new Set(config.roles.map(r => r.roleId)) : null;
  const shiftIds = config ? new Set(config.shifts.map(s => s.shiftId)) : null;
  const staffIds = config ? new Set(config.staff.map(s => s.staffId)) : null;
  const errors: FormattedError[] = [];
  const seenKeys = new Map<string, number>();
  rows.forEach((rawRow, idx) => {
    const rowNum = idx + 1;
    const effectiveRoleId = !roleIds || roleIds.has(rawRow.roleId) ? rawRow.roleId : "";
    const effectiveShiftId = !shiftIds || shiftIds.has(rawRow.shiftId) ? rawRow.shiftId : "";
    const effectiveStaffId = !staffIds || staffIds.has(rawRow.staffId) ? rawRow.staffId : "";
    const row: FixedDraftRow = {
      ...rawRow,
      roleId: effectiveRoleId,
      weekday: effectiveShiftId ? rawRow.weekday : null,
      shiftId: effectiveShiftId,
      staffId: effectiveStaffId,
    };
    if (isFixedRowBlank(row)) return;
    if (!isFixedRowComplete(row)) {
      errors.push({
        sectionId: "section-fixed",
        sectionLabel: "每週固定班",
        message: `每週固定班第 ${rowNum} 列尚未填寫完整，請補齊固定職務、固定時段與固定人員，或移除該列`,
      });
      return;
    }
    const key = `${row.weekday}|${row.shiftId}|${row.staffId}`;
    const firstRow = seenKeys.get(key);
    if (firstRow !== undefined) {
      errors.push({
        sectionId: "section-fixed",
        sectionLabel: "每週固定班",
        message: `每週固定班第 ${rowNum} 列與第 ${firstRow} 列重複（同一員工不得重複固定於相同時段）`,
      });
    } else {
      seenKeys.set(key, rowNum);
    }
  });
  return errors;
}

export type LeaveDay = {
  date: string;
  kind: "FULL_OFF" | "PARTIAL_OFF";
  offShiftIds: string[];
};

export type StaffRequest = {
  staffId: string;
  submissionState: "SUBMITTED" | "NOT_SUBMITTED";
  days: LeaveDay[];
};

export type RoleBindings = {
  extraRoleIds?: string[] | null;
  specialPairRoleId: string | null;
};

export type PatternMapping = {
  late: string[][];
  early: string[][];
  combination: string[];
  other: string[][];
};

export type ComfortPolicy = {
  applicableWeekdays: number[];
  acTarget: number;
  otherLateTarget: number;
  earlyTarget: number;
  patternMapping: PatternMapping;
};

export type Presentation = {
  roleTextColors: Record<string, string>;
  sourceColors: Record<string, string>;
};

export type Configuration = {
  schemaVersion: 1;
  calendar: CalendarConfig;
  shifts: Shift[];
  roles: Role[];
  coverage: CoverageConfig;
  staff: StaffMember[];
  fixedAssignments: FixedAssignment[];
  period: { month: string; closedDates: string[] };
  requests: StaffRequest[];
  mode: "COMFORT";
  roleBindings: RoleBindings;
  comfortPolicy: ComfortPolicy;
  presentation: Presentation;
};

export type EffectivePolicy = {
  policyVersion: string;
  dailyRules: { maxShifts: number; capacityMinutes: number; halfDayLeaveMinutes: number };
  systemRestPolicy: { wholeDayMinutes: number };
  extraPolicy: { roleIds: string[] };
  specialDayPolicy: { weekday: number; roleId: string | null };
  weeklyTargets: ComfortPolicy;
};

export type ApiErrorDetail = {
  path?: string;
  staffId?: string;
  date?: string;
  shiftId?: string;
  ruleId?: string;
  message: string;
};

export type FormattedError = {
  sectionId: string;
  sectionLabel: string;
  message: string;
};

export const DAYS = ["週日", "週一", "週二", "週三", "週四", "週五", "週六"] as const;
export const WEEKDAY_ORDER = [1, 2, 3, 4, 5, 6, 0] as const;

export type StandardShiftKey = "A" | "B" | "C";
export type ShiftSlotRoles = Partial<Record<StandardShiftKey, string>>;

export const STANDARD_SHIFTS: Record<
  StandardShiftKey,
  { label: string; name: string; startTime: string; endTime: string; paidMinutes: number }
> = {
  A: { label: "早（A）", name: "早", startTime: "08:00", endTime: "12:00", paidMinutes: 240 },
  B: { label: "午（B）", name: "午", startTime: "13:30", endTime: "17:30", paidMinutes: 240 },
  C: { label: "晚（C）", name: "晚", startTime: "17:30", endTime: "21:30", paidMinutes: 240 },
};

export function buildPatternMapping(roles: ShiftSlotRoles): PatternMapping {
  const { A, B, C } = roles;
  const late: string[][] = [];
  if (A && C) late.push([A, C]);
  if (B && C) late.push([B, C]);
  if (C) late.push([C]);
  const early: string[][] = [];
  if (A && B) early.push([A, B]);
  if (A) early.push([A]);
  if (B) early.push([B]);
  const combination = A && C ? [A, C] : [];
  const other: string[][] = [];
  if (B && C) other.push([B, C]);
  if (A && B) other.push([A, B]);
  return { late, early, combination, other };
}

export function inferShiftSlotRoles(mapping: PatternMapping, shifts: Shift[]): ShiftSlotRoles {
  const valid = new Set(shifts.map(s => s.shiftId));
  const roles: ShiftSlotRoles = {};
  const lateSingles = mapping.late.filter(p => p.length === 1 && valid.has(p[0])).map(p => p[0]);
  const earlySingles = mapping.early.filter(p => p.length === 1 && valid.has(p[0])).map(p => p[0]);
  if (lateSingles.length) roles.C = lateSingles[0];
  if (mapping.combination.length === 2 && mapping.combination.every(id => valid.has(id))) {
    if (roles.C && mapping.combination.includes(roles.C)) {
      roles.A = mapping.combination.find(id => id !== roles.C);
    } else {
      roles.A = mapping.combination[0];
      roles.C = roles.C ?? mapping.combination[1];
    }
  }
  if (earlySingles.length >= 2) {
    roles.A = roles.A ?? earlySingles[0];
    roles.B = earlySingles.find(id => id !== roles.A);
  } else if (earlySingles.length === 1) {
    const only = earlySingles[0];
    if (only !== roles.A) {
      const pairedWithCInOther =
        !!roles.C && mapping.other.some(p => p.length === 2 && p.includes(only) && p.includes(roles.C!));
      const shiftName = shifts.find(s => s.shiftId === only)?.name;
      if (roles.A || pairedWithCInOther || shiftName === STANDARD_SHIFTS.B.name) {
        roles.B = only;
      } else {
        roles.A = only;
      }
    }
  }
  const twoShiftPairs = [...mapping.early, ...mapping.late, ...mapping.other].filter(
    p => p.length === 2 && p.every(id => valid.has(id)),
  );
  if (!roles.B) {
    for (const pair of twoShiftPairs) {
      if (roles.A && pair.includes(roles.A)) {
        const candidate = pair.find(id => id !== roles.A && id !== roles.C);
        if (candidate) {
          roles.B = candidate;
          break;
        }
      }
      if (roles.C && pair.includes(roles.C)) {
        const candidate = pair.find(id => id !== roles.C && id !== roles.A);
        if (candidate) {
          roles.B = candidate;
          break;
        }
      }
    }
  }
  if (!roles.A) {
    for (const pair of mapping.early.filter(p => p.length === 2 && p.every(id => valid.has(id)))) {
      if (roles.B && pair.includes(roles.B)) {
        const candidate = pair.find(id => id !== roles.B && id !== roles.C);
        if (candidate) {
          roles.A = candidate;
          break;
        }
      }
    }
  }
  return roles;
}

export function stripShiftFromPatternMapping(mapping: PatternMapping, shiftId: string): PatternMapping {
  return {
    late: mapping.late.filter(p => !p.includes(shiftId)),
    early: mapping.early.filter(p => !p.includes(shiftId)),
    combination: mapping.combination.includes(shiftId) ? [] : mapping.combination,
    other: mapping.other.filter(p => !p.includes(shiftId)),
  };
}

const emptyCounts = { minimumFullTime: 0, targetCount: 0, maximumCount: 0 };

export function isCellOpen(rows: WeeklyRow[], weekday: number, shiftId: string): boolean {
  return rows.some(r => r.weekday === weekday && r.shiftIds.includes(shiftId));
}

export function normalizeWeekly(rows: WeeklyRow[]): WeeklyRow[] {
  return rows
    .map(r => ({ weekday: r.weekday, shiftIds: [...new Set(r.shiftIds)] }))
    .filter(r => r.shiftIds.length > 0)
    .sort((a, b) => a.weekday - b.weekday);
}

export function rebuildSlots(roles: Role[], open: WeeklyRow[], coverage: CoverageConfig): CoverageSlot[] {
  return normalizeWeekly(open).flatMap(({ weekday, shiftIds }) =>
    shiftIds.flatMap(shiftId => {
      const ids = roles.filter(r => isCellOpen(r.weeklyOpen, weekday, shiftId)).map(r => r.roleId);
      const existing = coverage.slots.filter(s => s.weekday === weekday && s.shiftId === shiftId);
      if (coverage.countingMode === "INDEPENDENT") {
        return ids.map(
          roleId => existing.find(s => s.roleId === roleId) ?? { ...emptyCounts, weekday, shiftId, roleId },
        );
      }
      if (!ids.length) return [];
      const prev = existing.find(s => s.roleRequirements);
      return [
        {
          ...emptyCounts,
          ...prev,
          weekday,
          shiftId,
          roleRequirements: ids.map(
            roleId =>
              prev?.roleRequirements?.find(r => r.roleId === roleId) ?? { roleId, minimumCount: 0, maximumCount: 0 },
          ),
        },
      ];
    }),
  );
}

export function fixedBlockingCalendarChange(config: Configuration, nextCalendar: CalendarConfig): string[] {
  const nextOpen = new Set(
    normalizeWeekly(nextCalendar.weeklyOpen).flatMap(w => w.shiftIds.map(s => `${w.weekday}|${s}`)),
  );
  const shiftName = (id: string) => config.shifts.find(s => s.shiftId === id)?.name ?? id;
  const roleName = (id: string) => config.roles.find(r => r.roleId === id)?.name ?? id;
  const staffName = (id: string) => config.staff.find(s => s.staffId === id)?.name ?? id;
  return config.fixedAssignments
    .filter(f => !nextOpen.has(`${f.weekday}|${f.shiftId}`))
    .map(f => `${roleName(f.roleId)} ${DAYS[f.weekday]} ${shiftName(f.shiftId)}（${staffName(f.staffId)}）`);
}

export function applyCalendarChange(config: Configuration, nextCalendar: CalendarConfig): Configuration {
  const normalizedOpen = normalizeWeekly(nextCalendar.weeklyOpen);
  const openSet = new Set(normalizedOpen.flatMap(w => w.shiftIds.map(s => `${w.weekday}|${s}`)));
  const filterWeekly = (rows: WeeklyRow[]) =>
    normalizeWeekly(
      rows.map(w => ({ weekday: w.weekday, shiftIds: w.shiftIds.filter(id => openSet.has(`${w.weekday}|${id}`)) })),
    );
  const nextRoles = config.roles.map(r => ({ ...r, weeklyOpen: filterWeekly(r.weeklyOpen) }));
  const nextCoverage: CoverageConfig = {
    ...config.coverage,
    slots: rebuildSlots(nextRoles, normalizedOpen, config.coverage),
  };
  const nextStaff = config.staff.map(s => ({ ...s, availableWeekly: filterWeekly(s.availableWeekly) }));
  const nextRequests = config.requests.map(req => ({
    ...req,
    days: req.days.flatMap(day => {
      const weekday = new Date(`${day.date}T12:00:00Z`).getUTCDay();
      const allowed = normalizedOpen.find(w => w.weekday === weekday)?.shiftIds ?? [];
      if (!allowed.length) return [];
      if (day.kind === "FULL_OFF") return [day];
      const off = day.offShiftIds.filter(id => allowed.includes(id));
      if (!off.length || off.length >= allowed.length) return [];
      return [{ ...day, offShiftIds: off }];
    }),
  }));
  return {
    ...config,
    calendar: { ...nextCalendar, weeklyOpen: normalizedOpen },
    roles: nextRoles,
    coverage: nextCoverage,
    staff: nextStaff,
    requests: nextRequests,
  };
}

export function shiftReferences(config: Configuration, shiftId: string, includePatternMapping = false): string[] {
  const refs: string[] = [];
  const openDays = config.calendar.weeklyOpen.filter(w => w.shiftIds.includes(shiftId)).map(w => DAYS[w.weekday]);
  if (openDays.length) refs.push(`每週營業時段（${openDays.join("、")}）`);
  const roles = config.roles
    .filter(r => r.weeklyOpen.some(w => w.shiftIds.includes(shiftId)))
    .map(r => r.name);
  if (roles.length) refs.push(`職務開班（${roles.join("、")}）`);
  const staff = config.staff
    .filter(s => s.availableWeekly.some(w => w.shiftIds.includes(shiftId)))
    .map(s => s.name);
  if (staff.length) refs.push(`員工常態時段（${staff.join("、")}）`);
  const fixed = config.fixedAssignments.filter(f => f.shiftId === shiftId);
  if (fixed.length) refs.push(`每週固定班（${fixed.length} 筆）`);
  const reqs = config.requests.filter(r => r.days.some(d => d.offShiftIds.includes(shiftId)));
  if (reqs.length) refs.push(`個人月排休（${reqs.length} 人）`);
  if (includePatternMapping) {
    const pm = config.comfortPolicy.patternMapping;
    const inMapping = [...pm.late, ...pm.early, pm.combination, ...pm.other].some(p => p.includes(shiftId));
    if (inMapping) refs.push("模式班型映射");
  }
  return refs;
}

export function roleReferences(config: Configuration, roleId: string): string[] {
  const refs: string[] = [];
  const staff = config.staff.filter(s => s.roleIds.includes(roleId)).map(s => s.name);
  if (staff.length) refs.push(`員工資格（${staff.join("、")}）`);
  const fixed = config.fixedAssignments.filter(f => f.roleId === roleId);
  if (fixed.length) refs.push(`每週固定班（${fixed.length} 筆）`);
  if (config.roleBindings.extraRoleIds?.includes(roleId)) refs.push("允許回補職務");
  if (config.roleBindings.specialPairRoleId === roleId) refs.push("週六同分配對職務");
  return refs;
}

export function staffReferences(config: Configuration, staffId: string): string[] {
  const refs: string[] = [];
  const fixed = config.fixedAssignments.filter(f => f.staffId === staffId);
  if (fixed.length) {
    const labels = fixed.map(f => {
      const shift = config.shifts.find(s => s.shiftId === f.shiftId)?.name ?? f.shiftId;
      const role = config.roles.find(r => r.roleId === f.roleId)?.name ?? f.roleId;
      return `${role} ${DAYS[f.weekday]} ${shift}`;
    });
    refs.push(`每週固定班（${labels.join("、")}）`);
  }
  const req = config.requests.find(r => r.staffId === staffId && r.days.length > 0);
  if (req) refs.push(`個人月排休（${req.days.length} 天）`);
  return refs;
}

export const FIXED_SHIFT_MINUTES = 240;

export function clockMinutes(time: string): number {
  if (!/^\d{2}:\d{2}$/.test(time)) return NaN;
  const [h, m] = time.split(":").map(Number);
  return h * 60 + m;
}

export function computeFixedEndTime(startTime: string): string {
  const start = clockMinutes(startTime);
  if (Number.isNaN(start)) return "";
  const end = start + FIXED_SHIFT_MINUTES;
  if (end >= 24 * 60) return "";
  const hh = String(Math.floor(end / 60)).padStart(2, "0");
  const mm = String(end % 60).padStart(2, "0");
  return `${hh}:${mm}`;
}

export function validateDraft(config: Configuration): FormattedError[] {
  const errors: FormattedError[] = [];
  for (const shift of config.shifts) {
    if (!shift.startTime) {
      errors.push({ sectionId: "section-business", sectionLabel: "營業設定", message: `${shift.name}：請填寫開始時間` });
    } else if (!shift.endTime || clockMinutes(shift.startTime) + FIXED_SHIFT_MINUTES >= 24 * 60) {
      errors.push({
        sectionId: "section-business",
        sectionLabel: "營業設定",
        message: `${shift.name}：首版每班固定 4 小時且不支援跨午夜，開始時間最晚為 19:59`,
      });
    } else if (shift.startTime >= shift.endTime) {
      errors.push({
        sectionId: "section-business",
        sectionLabel: "營業設定",
        message: `${shift.name}：結束須晚於開始，第一版不支援跨午夜`,
      });
    } else if (clockMinutes(shift.endTime) - clockMinutes(shift.startTime) !== FIXED_SHIFT_MINUTES) {
      errors.push({
        sectionId: "section-business",
        sectionLabel: "營業設定",
        message: `${shift.name}：首版每班起訖時長固定為 4 小時（240 分鐘）`,
      });
    }
    if (shift.paidMinutes !== FIXED_SHIFT_MINUTES) {
      errors.push({
        sectionId: "section-business",
        sectionLabel: "營業設定",
        message: `${shift.name}：首版每班計薪時數固定為 4 小時（240 分鐘）`,
      });
    }
  }
  const shiftName = (id: string) => config.shifts.find(s => s.shiftId === id)?.name ?? id;
  const roleName = (id?: string) => config.roles.find(r => r.roleId === id)?.name ?? "";
  for (const slot of config.coverage.slots) {
    const label = `${DAYS[slot.weekday]} ${shiftName(slot.shiftId)} ${slot.roleId ? roleName(slot.roleId) : "共用需求"}`;
    const nums = [slot.targetCount, slot.minimumFullTime, slot.maximumCount];
    if (nums.some(n => !Number.isInteger(n) || n < 0)) {
      errors.push({ sectionId: "section-roles", sectionLabel: "職務與需求", message: `${label}：人數欄位須為非負整數` });
    } else if (!(slot.minimumFullTime <= slot.targetCount && slot.targetCount <= slot.maximumCount)) {
      errors.push({
        sectionId: "section-roles",
        sectionLabel: "職務與需求",
        message: `${label}：須滿足 最低正職 ≤ 需求人數 ≤ 人數上限`,
      });
    }
    for (const req of slot.roleRequirements ?? []) {
      if (!Number.isInteger(req.minimumCount) || !Number.isInteger(req.maximumCount) || req.minimumCount < 0 || req.maximumCount < 0) {
        errors.push({
          sectionId: "section-roles",
          sectionLabel: "職務與需求",
          message: `${label} ${roleName(req.roleId)}：人數須為非負整數`,
        });
      } else if (req.minimumCount > req.maximumCount) {
        errors.push({
          sectionId: "section-roles",
          sectionLabel: "職務與需求",
          message: `${label} ${roleName(req.roleId)}：最低人數不可大於上限`,
        });
      }
    }
  }
  const policyNums = [
    ["AC 週目標", config.comfortPolicy.acTarget],
    ["其他晚班週目標", config.comfortPolicy.otherLateTarget],
    ["早班週目標", config.comfortPolicy.earlyTarget],
  ] as const;
  for (const [label, value] of policyNums) {
    if (!Number.isInteger(value) || value < 0) {
      errors.push({ sectionId: "section-mode", sectionLabel: "排班模式與週目標", message: `${label}須為非負整數` });
    }
  }
  const closedSet = new Set(config.period.closedDates);
  for (const req of config.requests) {
    const staffName = config.staff.find(s => s.staffId === req.staffId)?.name ?? req.staffId;
    for (const day of req.days) {
      if (day.date.slice(0, 7) !== config.period.month || closedSet.has(day.date)) {
        errors.push({
          sectionId: "section-requests",
          sectionLabel: "每月排休",
          message: `員工：${staffName}、日期：${day.date} — 排休日期超出月份或為特殊休診日`,
        });
        continue;
      }
      if (day.kind === "PARTIAL_OFF") {
        const weekday = new Date(`${day.date}T12:00:00Z`).getUTCDay();
        const open = config.calendar.weeklyOpen.find(w => w.weekday === weekday)?.shiftIds ?? [];
        if (day.offShiftIds.length === 0 || day.offShiftIds.length >= open.length) {
          errors.push({
            sectionId: "section-requests",
            sectionLabel: "每月排休",
            message: `員工：${staffName}、日期：${day.date} — 部分排休須選取當日營業班別的真子集`,
          });
        }
      }
    }
  }
  return errors;
}

function sectionForPath(path: string): { id: string; label: string } {
  const top = path
    .replace(/^body\./, "")
    .replace(/^configuration\./, "")
    .replace(/^clinicSettings\./, "")
    .replace(/^monthlyLeave\./, "")
    .split(".")[0];
  if (top === "fixedAssignments") return { id: "section-fixed", label: "每週固定班" };
  if (top === "staff") return { id: "section-staff", label: "員工與固定班" };
  if (top === "roles" || top === "coverage") return { id: "section-roles", label: "職務與需求" };
  if (top === "roleBindings") return { id: "section-bindings", label: "進階設定" };
  if (top === "requests" || top === "period" || top === "closedDates") return { id: "section-requests", label: "當月排休" };
  if (top === "comfortPolicy" || top === "mode") return { id: "section-mode", label: "排班模式與週目標" };
  return { id: "section-business", label: "營業設定" };
}

export type ClinicSettings = Omit<Configuration, "period" | "requests">;

export type MonthlyLeave = {
  month: string;
  closedDates: string[];
  requests: StaffRequest[];
};

export function createEmptyClinicSettings(): ClinicSettings {
  return {
    schemaVersion: 1,
    calendar: {timezone: "Asia/Taipei", closedWeekdays: [], weeklyOpen: []},
    shifts: [],
    roles: [],
    coverage: {countingMode: "INDEPENDENT", slots: [], dailyDistinctMinimums: null},
    staff: [],
    fixedAssignments: [],
    mode: "COMFORT",
    roleBindings: {extraRoleIds: null, specialPairRoleId: null},
    comfortPolicy: {
      applicableWeekdays: [],
      acTarget: 0,
      otherLateTarget: 0,
      earlyTarget: 0,
      patternMapping: {late: [], early: [], combination: [], other: []},
    },
    presentation: {
      roleTextColors: {},
      sourceColors: {
        personal: "#cfe2f3",
        systemRest: "#d9ead3",
        extra: "#d9ead3",
        roleClosure: "#f4cccc",
        clinicClosure: "#d9d9d9",
      },
    },
  };
}

export function createEmptyConfiguration(month: string): Configuration {
  return {
    ...createEmptyClinicSettings(),
    period: {month, closedDates: []},
    requests: [],
  };
}

export function extractClinicSettings(config: Configuration): ClinicSettings {
  return {
    schemaVersion: config.schemaVersion,
    calendar: config.calendar,
    shifts: config.shifts,
    roles: config.roles,
    coverage: {...config.coverage, dailyDistinctMinimums: null},
    staff: config.staff,
    fixedAssignments: config.fixedAssignments,
    mode: config.mode,
    roleBindings: config.roleBindings,
    comfortPolicy: config.comfortPolicy,
    presentation: config.presentation,
  };
}

export function extractMonthlyLeave(config: Configuration): MonthlyLeave {
  return {
    month: config.period.month,
    closedDates: config.period.closedDates,
    requests: config.requests,
  };
}

export function validateClinicOnlyDraft(config: Configuration): FormattedError[] {
  return validateDraft({...config, period: {...config.period, closedDates: []}, requests: []});
}

export function formatApiErrors(config: Configuration, fallback: string, details: ApiErrorDetail[]): FormattedError[] {
  if (!details.length) {
    return [{ sectionId: "section-business", sectionLabel: "排班設定", message: fallback }];
  }
  return details.map(d => {
    const path = d.path ?? "";
    const section = sectionForPath(path);
    const locators: string[] = [];
    if (d.staffId) {
      const person = config.staff.find(s => s.staffId === d.staffId);
      locators.push(`員工：${person ? person.name : d.staffId}`);
    }
    if (d.date) locators.push(`日期：${d.date}`);
    if (d.shiftId) {
      const shift = config.shifts.find(s => s.shiftId === d.shiftId);
      locators.push(`班別：${shift ? shift.name : d.shiftId}`);
    }
    const prefix = locators.length ? `${locators.join("、")} — ` : path ? `${path}：` : "";
    return { sectionId: section.id, sectionLabel: section.label, message: `${prefix}${d.message}` };
  });
}

export function chronologicalShifts(shifts: Shift[]): Shift[] {
  return [...shifts].sort((a, b) => (a.startTime || "24:00").localeCompare(b.startTime || "24:00"));
}
