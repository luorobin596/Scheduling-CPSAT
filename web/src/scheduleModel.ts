import {
  inferShiftSlotRoles,
  type LeaveDay,
  type PatternMapping,
  type Shift,
  type StaffMember,
} from "./configuration";
import type {
  NormalizedDay,
  PreRestTrace,
  RoleClosureRecord,
  RunView,
  TracedAssignment,
} from "./runs";

export const WEEKDAY_NAMES = ["日", "一", "二", "三", "四", "五", "六"] as const;

export const DEFAULT_PASTEL_TINTS = {
  personal: "#cfe2f3",
  systemRest: "#d9ead3",
  extra: "#d9ead3",
  roleClosure: "#f4cccc",
  clinicClosure: "#d9d9d9",
} as const;

export type CellToken = {
  text: string;
  color?: string;
  kind: "shift" | "closed" | "off";
  detail: string;
};

export type CellSourceKind =
  | "clinic-closed"
  | "role-closure"
  | "system-rest"
  | "extra-backfill"
  | "personal-rest"
  | "personal-required"
  | "normal"
  | "pt-readonly"
  | "unscheduled";

export type ScheduleCell = {
  staffId: string;
  date: string;
  tokens: CellToken[];
  sourceKind: CellSourceKind;
  backgroundColor?: string;
  title: string;
};

export type ScheduleRow = {
  date: string;
  shortDate: string;
  weekday: number;
  weekdayLabel: string;
  isSunday: boolean;
  isClosed: boolean;
  specialClosed: boolean;
  cells: ScheduleCell[];
};

export type FormattedShortfall = {
  date: string;
  weekdayLabel: string;
  shiftLabel: string;
  roleLabel: string;
  countingMode: "INDEPENDENT" | "SHARED";
  targetCount: number;
  assignedCount: number;
  shortfall: number;
  closedRoleNames: string[];
};

export type WeeklyStatRow = {
  staffId: string;
  staffLabel: string;
  weeks: {
    weekNumber: number;
    lateActual: number;
    lateTarget: number;
    acActual: number;
    acTarget: number;
    earlyActual: number;
    earlyTarget: number;
    weeklySingles: number;
  }[];
};

export type ScheduleViewModel = {
  month: string;
  ftStaff: StaffMember[];
  ptStaff: StaffMember[];
  allStaff: StaffMember[];
  rows: ScheduleRow[];
  firstDate: string;
  lastDate: string;
  virtualBoundaryDayCount: number;
  shortfalls: FormattedShortfall[];
  weeklyStats: WeeklyStatRow[];
  weekNumbers: number[];
  coloredRoles: {roleId: string; name: string; color: string}[];
  sourceTints: Record<keyof typeof DEFAULT_PASTEL_TINTS, string>;
};

const HEX_COLOR_RE = /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/;

function parseSafeHex(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  const trimmed = value.trim();
  return HEX_COLOR_RE.test(trimmed) ? trimmed : undefined;
}

function srgbToLinear(channel: number): number {
  return channel <= 0.03928 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
}

function relativeLuminance(hex: string): number {
  const raw = hex.slice(1);
  const full = raw.length === 3 ? raw.split("").map(c => c + c).join("") : raw;
  const r = srgbToLinear(parseInt(full.slice(0, 2), 16) / 255);
  const g = srgbToLinear(parseInt(full.slice(2, 4), 16) / 255);
  const b = srgbToLinear(parseInt(full.slice(4, 6), 16) / 255);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function resolvePastelTint(
  sourceColors: Record<string, string> | undefined,
  key: keyof typeof DEFAULT_PASTEL_TINTS,
): string {
  const candidate = parseSafeHex(sourceColors?.[key]);
  // Only accept light pastel backgrounds so dark text remains accessible (WCAG AA/AAA).
  if (candidate && relativeLuminance(candidate) >= 0.55) {
    return candidate;
  }
  return DEFAULT_PASTEL_TINTS[key];
}

export function resolveRoleTextColor(
  roleId: string,
  roleTextColors: Record<string, string> | undefined,
): string | undefined {
  // Default text color is black (undefined -> inherits #111827). Only explicitly configured roles get a distinct color.
  return parseSafeHex(roleTextColors?.[roleId]);
}

export function buildShiftCodeMap(
  shifts: Shift[],
  patternMapping?: PatternMapping,
): {
  ordered: Shift[];
  codeById: Map<string, string>;
  orderIndexById: Map<string, number>;
} {
  const ordered = [...shifts].sort((a, b) =>
    a.startTime === b.startTime ? a.shiftId.localeCompare(b.shiftId) : a.startTime.localeCompare(b.startTime),
  );
  const explicit = new Map<string, string>();
  const used = new Set<string>();

  // 1. Explicit ASCII code in shift name (e.g. "A班", "早(A)", "C")
  for (const shift of ordered) {
    const match = /^([A-Z])(?:班|\b|$)|\(([A-Z])\)|（([A-Z])）/.exec(shift.name.trim());
    const letter = match?.[1] ?? match?.[2] ?? match?.[3];
    if (letter && !used.has(letter)) {
      explicit.set(shift.shiftId, letter);
      used.add(letter);
    }
  }

  // 2. Canonical slot roles from comfortPolicy.patternMapping (A/B/C), so 2-shift 早/晚 maps to A/C matching weekly stats
  if (patternMapping) {
    const inferred = inferShiftSlotRoles(patternMapping, ordered);
    for (const slot of ["A", "B", "C"] as const) {
      const sid = inferred[slot];
      if (sid && !explicit.has(sid) && !used.has(slot)) {
        explicit.set(sid, slot);
        used.add(slot);
      }
    }
  }

  // 3. Sequential unused alphabet fallback in chronological order
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ";
  const codeById = new Map<string, string>();
  const orderIndexById = new Map<string, number>();
  let nextLetterIdx = 0;
  ordered.forEach((shift, idx) => {
    orderIndexById.set(shift.shiftId, idx);
    const chosen = explicit.get(shift.shiftId);
    if (chosen) {
      codeById.set(shift.shiftId, chosen);
    } else {
      while (nextLetterIdx < alphabet.length && used.has(alphabet[nextLetterIdx])) {
        nextLetterIdx += 1;
      }
      const fallback = alphabet[nextLetterIdx] ?? String(idx + 1);
      used.add(fallback);
      codeById.set(shift.shiftId, fallback);
    }
  });
  return {ordered, codeById, orderIndexById};
}

function sortStaff(members: StaffMember[]): StaffMember[] {
  return [...members].sort((a, b) => {
    const an = a.employeeNumber ?? Number.MAX_SAFE_INTEGER;
    const bn = b.employeeNumber ?? Number.MAX_SAFE_INTEGER;
    if (an !== bn) return an - bn;
    if (a.name !== b.name) return a.name.localeCompare(b.name, "zh-Hant");
    return a.staffId.localeCompare(b.staffId);
  });
}

function sourceLabel(source: TracedAssignment["source"]): string {
  switch (source) {
    case "FIXED":
      return "固定班";
    case "PERSONAL_REQUIRED":
      return "個人指定班";
    case "SUBSTITUTE":
      return "代班";
    case "NORMAL_SYSTEM":
      return "正常班";
    case "EXTRA_BACKFILL":
      return "系統預排休回補";
  }
}

export function buildScheduleViewModel(run: RunView): ScheduleViewModel | null {
  if (!run.hasFinalSolution || !run.solution?.normal || !run.solution?.final || !run.inputSnapshot?.configuration) {
    return null;
  }

  const config = run.inputSnapshot.configuration;
  const normal = run.solution.normal;
  const finalSnap = run.solution.final;
  const roleTextColors = config.presentation?.roleTextColors ?? {};
  const sourceTints = {
    personal: resolvePastelTint(config.presentation?.sourceColors, "personal"),
    systemRest: resolvePastelTint(config.presentation?.sourceColors, "systemRest"),
    extra: resolvePastelTint(config.presentation?.sourceColors, "extra"),
    roleClosure: resolvePastelTint(config.presentation?.sourceColors, "roleClosure"),
    clinicClosure: resolvePastelTint(config.presentation?.sourceColors, "clinicClosure"),
  };

  const {codeById, orderIndexById} = buildShiftCodeMap(config.shifts, config.comfortPolicy?.patternMapping);
  const shiftById = new Map(config.shifts.map(s => [s.shiftId, s]));
  const roleById = new Map(config.roles.map(r => [r.roleId, r]));

  const ftStaff = sortStaff(config.staff.filter(s => s.employmentType === "FT"));
  const ptStaff = sortStaff(config.staff.filter(s => s.employmentType === "PT"));
  const allStaff = [...ftStaff, ...ptStaff];

  // Index assignments, closures, pre-rest traces, and personal requests by (staffId, date).
  const assignmentsByKey = new Map<string, TracedAssignment[]>();
  for (const row of finalSnap.tracedAssignments) {
    const key = `${row.staffId}|${row.date}`;
    const list = assignmentsByKey.get(key) ?? [];
    list.push(row);
    assignmentsByKey.set(key, list);
  }
  for (const list of assignmentsByKey.values()) {
    list.sort((a, b) => (orderIndexById.get(a.shiftId) ?? 99) - (orderIndexById.get(b.shiftId) ?? 99));
  }

  const closuresByKey = new Map<string, RoleClosureRecord[]>();
  for (const closure of normal.roleClosures) {
    const key = `${closure.originalStaffId}|${closure.date}`;
    const list = closuresByKey.get(key) ?? [];
    list.push(closure);
    closuresByKey.set(key, list);
  }
  for (const list of closuresByKey.values()) {
    list.sort((a, b) => (orderIndexById.get(a.shiftId) ?? 99) - (orderIndexById.get(b.shiftId) ?? 99));
  }

  const preRestByKey = new Map<string, PreRestTrace>();
  for (const trace of finalSnap.preRestTraces) {
    preRestByKey.set(`${trace.staffId}|${trace.date}`, trace);
  }

  const requestByKey = new Map<string, LeaveDay>();
  for (const req of config.requests) {
    if (req.submissionState !== "SUBMITTED") continue;
    for (const day of req.days) {
      requestByKey.set(`${req.staffId}|${day.date}`, day);
    }
  }

  // Strictly include ONLY in-month days for attendance rows (exclude virtual boundary days).
  const allDays = normal.normalization.days;
  const inMonthDays: NormalizedDay[] = allDays.filter(d => d.inMonth);
  const virtualBoundaryDayCount = allDays.length - inMonthDays.length;

  const rows: ScheduleRow[] = inMonthDays.map(day => {
    const isSunday = day.weekday === 0;
    const isClosed = day.regularClosed || day.specialClosed || day.openShifts.length === 0;
    const weekdayLabel = WEEKDAY_NAMES[day.weekday] ?? String(day.weekday);
    const shortDate = day.date.slice(5).replace("-", "/");

    const cells: ScheduleCell[] = allStaff.map(person => {
      if (isClosed) {
        return {
          staffId: person.staffId,
          date: day.date,
          tokens:
            person.employmentType === "FT"
              ? [{text: "休診", kind: "off", detail: day.specialClosed ? "特別休診（額外給假）" : "固定休診"}]
              : [],
          sourceKind: "clinic-closed",
          backgroundColor: sourceTints.clinicClosure,
          title: day.specialClosed ? "特別休診（額外給假）" : "固定休診",
        };
      }

      if (person.employmentType === "PT") {
        return {
          staffId: person.staffId,
          date: day.date,
          tokens: [],
          sourceKind: "pt-readonly",
          title: "兼職欄（第一版唯讀，不自動指派）",
        };
      }

      const key = `${person.staffId}|${day.date}`;
      const assigned = assignmentsByKey.get(key) ?? [];
      const closures = closuresByKey.get(key) ?? [];
      const preRest = preRestByKey.get(key);
      const personalReq = requestByKey.get(key);

      const makeShiftToken = (row: TracedAssignment): CellToken => {
        const code = codeById.get(row.shiftId) ?? "?";
        const shiftName = shiftById.get(row.shiftId)?.name ?? code;
        const roleName = roleById.get(row.roleId)?.name ?? row.roleId;
        return {
          text: code,
          color: resolveRoleTextColor(row.roleId, roleTextColors),
          kind: "shift",
          detail: `${shiftName}（${roleName}，${sourceLabel(row.source)}）`,
        };
      };

      // 1. Role closure affecting this fixed staff member (UI-AC-017)
      if (closures.length > 0) {
        const fullDayClosed =
          assigned.length === 0 &&
          (personalReq?.kind === "FULL_OFF" || Boolean(preRest) || closures.length >= day.openShifts.length);
        if (fullDayClosed) {
          const closureDetails = closures
            .map(
              c =>
                `${shiftById.get(c.shiftId)?.name ?? codeById.get(c.shiftId) ?? ""}（${roleById.get(c.roleId)?.name ?? ""}）停開`,
            )
            .join("、");
          const causeNote = preRest ? "系統預排休致職務停開（全天）" : "職務停開（全天）";
          return {
            staffId: person.staffId,
            date: day.date,
            tokens: [{text: "OFF", kind: "off", detail: `${causeNote}：${closureDetails}`}],
            sourceKind: "role-closure",
            backgroundColor: sourceTints.roleClosure,
            title: `${causeNote}：${closureDetails}`,
          };
        }

        // Combine worked shifts and single-shift closures ('-') chronologically
        type CombinedEntry = {order: number; token: CellToken};
        const combined: CombinedEntry[] = [];
        for (const a of assigned) {
          combined.push({order: orderIndexById.get(a.shiftId) ?? 99, token: makeShiftToken(a)});
        }
        for (const c of closures) {
          const shiftName = shiftById.get(c.shiftId)?.name ?? codeById.get(c.shiftId) ?? "";
          const roleName = roleById.get(c.roleId)?.name ?? "";
          combined.push({
            order: orderIndexById.get(c.shiftId) ?? 99,
            token: {
              text: "-",
              color: resolveRoleTextColor(c.roleId, roleTextColors),
              kind: "closed",
              detail: `${shiftName}（${roleName}）停開`,
            },
          });
        }
        combined.sort((x, y) => x.order - y.order);
        const tokens = combined.map(item => item.token);
        return {
          staffId: person.staffId,
          date: day.date,
          tokens,
          sourceKind: "role-closure",
          backgroundColor: sourceTints.roleClosure,
          title: tokens.map(t => t.detail).join("；"),
        };
      }

      // 2. System pre-rest or backfill on pre-rest day (UI-AC-017)
      if (preRest) {
        if (assigned.length === 0) {
          return {
            staffId: person.staffId,
            date: day.date,
            tokens: [{text: "OFF", kind: "off", detail: "系統預排休（未回補）"}],
            sourceKind: "system-rest",
            backgroundColor: sourceTints.systemRest,
            title: "系統預排休（未回補）",
          };
        }
        const tokens = assigned.map(makeShiftToken);
        return {
          staffId: person.staffId,
          date: day.date,
          tokens,
          sourceKind: "extra-backfill",
          backgroundColor: sourceTints.extra,
          title: `系統預排休回補（${preRest.status === "PARTIALLY_FILLED" ? "部分回補" : "完整回補"}）：${tokens.map(t => t.detail).join("、")}`,
        };
      }

      // 3. Personal leave / personal required shifts
      const hasPersonalRequired = assigned.some(a => a.source === "PERSONAL_REQUIRED");
      if (personalReq || hasPersonalRequired) {
        if (assigned.length === 0) {
          return {
            staffId: person.staffId,
            date: day.date,
            tokens: [{text: "OFF", kind: "off", detail: "個人排休"}],
            sourceKind: "personal-rest",
            backgroundColor: sourceTints.personal,
            title: personalReq?.kind === "FULL_OFF" ? "個人全天排休" : "個人部分排休（當日無出勤）",
          };
        }
        const tokens = assigned.map(makeShiftToken);
        return {
          staffId: person.staffId,
          date: day.date,
          tokens,
          sourceKind: "personal-required",
          backgroundColor: sourceTints.personal,
          title: `個人意願：${tokens.map(t => t.detail).join("、")}`,
        };
      }

      // 4. Normal working day
      if (assigned.length > 0) {
        const tokens = assigned.map(makeShiftToken);
        return {
          staffId: person.staffId,
          date: day.date,
          tokens,
          sourceKind: "normal",
          title: tokens.map(t => t.detail).join("、"),
        };
      }

      // 5. Open day without assignments
      return {
        staffId: person.staffId,
        date: day.date,
        tokens: [],
        sourceKind: "unscheduled",
        title: "當日無排班",
      };
    });

    return {
      date: day.date,
      shortDate,
      weekday: day.weekday,
      weekdayLabel,
      isSunday,
      isClosed,
      specialClosed: day.specialClosed,
      cells,
    };
  });

  // Remaining shortfalls (UI-REQ-020)
  const shortfalls: FormattedShortfall[] = finalSnap.remainingShortfalls.map(sf => {
    const code = codeById.get(sf.shiftId) ?? "";
    const shiftName = shiftById.get(sf.shiftId)?.name ?? sf.shiftId;
    const roleLabel =
      sf.countingMode === "SHARED" || !sf.roleId
        ? "共用需求"
        : roleById.get(sf.roleId)?.name ?? sf.roleId;
    return {
      date: sf.date,
      weekdayLabel: WEEKDAY_NAMES[sf.weekday] ?? String(sf.weekday),
      shiftLabel: code ? `${code}（${shiftName}）` : shiftName,
      roleLabel,
      countingMode: sf.countingMode,
      targetCount: sf.targetCount,
      assignedCount: sf.assignedCount,
      shortfall: sf.shortfall,
      closedRoleNames: sf.closedRoles.map(rid => roleById.get(rid)?.name ?? rid),
    };
  });

  // Full-week pattern metrics from NormalSnapshot aligned in FT display order
  const wt = normal.weeklyTargets;
  const metrics = normal.metrics;
  const staffIdxById = new Map(wt.staffIds.map((sid, i) => [sid, i]));
  const weekNumbers = wt.weeks.map((w, idx) => (typeof w === "number" ? w + 1 : idx + 1));
  const orderedStatStaffIds = [
    ...ftStaff.map(s => s.staffId).filter(sid => staffIdxById.has(sid)),
    ...wt.staffIds.filter(sid => !ftStaff.some(s => s.staffId === sid)),
  ];
  const staffMap = new Map(config.staff.map(s => [s.staffId, s]));
  const weeklyStats: WeeklyStatRow[] = orderedStatStaffIds.map(sid => {
    const staffIdx = staffIdxById.get(sid)!;
    const person = staffMap.get(sid);
    const staffLabel = person
      ? `${person.employeeNumber !== null ? `#${person.employeeNumber} ` : ""}${person.name}`
      : sid;
    return {
      staffId: sid,
      staffLabel,
      weeks: weekNumbers.map((weekNumber, wIdx) => ({
        weekNumber,
        lateActual: metrics.late[wIdx]?.[staffIdx] ?? 0,
        lateTarget: metrics.lateTargets[wIdx]?.[staffIdx] ?? 0,
        acActual: metrics.ac[wIdx]?.[staffIdx] ?? 0,
        acTarget: metrics.acTargets[wIdx]?.[staffIdx] ?? 0,
        earlyActual: metrics.early[wIdx]?.[staffIdx] ?? 0,
        earlyTarget: metrics.earlyTargets[wIdx]?.[staffIdx] ?? 0,
        weeklySingles: metrics.weeklySingles[wIdx]?.[staffIdx] ?? 0,
      })),
    };
  });

  // Legend: only roles with explicit custom colors (default roles render in black)
  const coloredRoles = config.roles
    .map(role => {
      const color = resolveRoleTextColor(role.roleId, roleTextColors);
      return color ? {roleId: role.roleId, name: role.name, color} : null;
    })
    .filter((item): item is {roleId: string; name: string; color: string} => item !== null);

  return {
    month: run.month,
    ftStaff,
    ptStaff,
    allStaff,
    rows,
    firstDate: inMonthDays[0]?.date ?? "",
    lastDate: inMonthDays[inMonthDays.length - 1]?.date ?? "",
    virtualBoundaryDayCount,
    shortfalls,
    weeklyStats,
    weekNumbers,
    coloredRoles,
    sourceTints,
  };
}
