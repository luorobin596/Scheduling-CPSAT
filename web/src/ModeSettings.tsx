import {
  DAYS,
  buildPatternMapping,
  chronologicalShifts,
  inferShiftSlotRoles,
  type ComfortPolicy,
  type Shift,
  type StandardShiftKey,
} from "./configuration";

export type Policy = ComfortPolicy;

function patternKey(pattern: string[]): string {
  return [...pattern].sort().join("|");
}

function samePattern(a: string[], b: string[]): boolean {
  return a.length === b.length && patternKey(a) === patternKey(b);
}

export function ModeSettings({
  policy,
  shifts,
  change,
}: {
  policy: ComfortPolicy;
  shifts: Shift[];
  change: (v: ComfortPolicy) => void;
}) {
  const orderedShifts = chronologicalShifts(shifts);
  const slotRoles = inferShiftSlotRoles(policy.patternMapping, orderedShifts);
  const shiftName = (id: string) => orderedShifts.find(s => s.shiftId === id)?.name ?? id;
  const formatPattern = (pattern: string[]) => (pattern.length ? pattern.map(shiftName).join("+") : "未指定");

  function setRole(key: StandardShiftKey, shiftId: string) {
    const next = {...slotRoles};
    for (const other of ["A", "B", "C"] as const) {
      if (other !== key && next[other] === shiftId) delete next[other];
    }
    if (shiftId) next[key] = shiftId;
    else delete next[key];
    change({...policy, patternMapping: buildPatternMapping(next)});
  }

  // Candidate 1-shift and 2-shift patterns in chronological start-time order.
  const allPatterns: string[][] = [
    ...orderedShifts.map(s => [s.shiftId]),
    ...orderedShifts.flatMap((a, i) => orderedShifts.slice(i + 1).map(b => [a.shiftId, b.shiftId])),
  ];

  function toggleCategory(category: "late" | "early" | "other", pattern: string[], checked: boolean) {
    const pm = policy.patternMapping;
    const list = pm[category];
    const nextList = checked ? [...list.filter(p => !samePattern(p, pattern)), pattern] : list.filter(p => !samePattern(p, pattern));
    const nextMapping = {...pm, [category]: nextList};
    if (category === "late" && checked) {
      nextMapping.early = pm.early.filter(p => !samePattern(p, pattern));
    } else if (category === "early" && checked) {
      nextMapping.late = pm.late.filter(p => !samePattern(p, pattern));
      if (samePattern(pm.combination, pattern)) nextMapping.combination = [];
    } else if (category === "late" && !checked && samePattern(pm.combination, pattern)) {
      nextMapping.combination = [];
    }
    change({...policy, patternMapping: nextMapping});
  }

  const totalLate =
    (Number.isFinite(policy.acTarget) ? policy.acTarget : 0) +
    (Number.isFinite(policy.otherLateTarget) ? policy.otherLateTarget : 0);

  return (
    <section>
      <h2>排班模式與週目標</h2>
      <fieldset>
        <legend>排班模式與週目標</legend>
        <label>
          排班模式{" "}
          <select value="COMFORT" onChange={() => {}}>
            <option value="COMFORT">舒適公平型</option>
            <option value="HOURS_TARGET" disabled>
              時數達標型（尚未開放）
            </option>
          </select>
        </label>
        <fieldset>
          <legend>週目標適用星期</legend>
          {DAYS.map((d, i) => (
            <label key={d}>
              <input
                type="checkbox"
                checked={policy.applicableWeekdays.includes(i)}
                onChange={e =>
                  change({
                    ...policy,
                    applicableWeekdays: e.target.checked
                      ? [...policy.applicableWeekdays, i].sort((a, b) => a - b)
                      : policy.applicableWeekdays.filter(day => day !== i),
                  })
                }
              />
              {d}
            </label>
          ))}
        </fieldset>
        {(["acTarget", "otherLateTarget", "earlyTarget"] as const).map((field, i) => {
          const val = policy[field];
          const invalid = !Number.isInteger(val) || val < 0;
          return (
            <label key={field}>
              {["AC 週目標", "其他晚班週目標", "早班週目標"][i]}{" "}
              <input
                type="number"
                min="0"
                step="1"
                aria-invalid={invalid || undefined}
                value={Number.isNaN(val) ? "" : val}
                onChange={e => change({...policy, [field]: e.target.valueAsNumber})}
              />
            </label>
          );
        })}
        <p>含 AC 的總晚班目標：{totalLate}</p>
        {orderedShifts.length > 0 && (
          <fieldset>
            <legend>班型分類映射（依班別 ID）</legend>
            {(
              [
                ["A", "早班代表（A）"],
                ["B", "午班代表（B）"],
                ["C", "晚班代表（C）"],
              ] as const
            ).map(([key, label]) => (
              <label key={key}>
                {label}{" "}
                <select value={slotRoles[key] ?? ""} onChange={e => setRole(key, e.target.value)}>
                  <option value="">未指定</option>
                  {orderedShifts.map(s => (
                    <option key={s.shiftId} value={s.shiftId}>
                      {s.name}
                    </option>
                  ))}
                </select>
              </label>
            ))}
            <p>
              目前映射 — 晚班：{policy.patternMapping.late.map(formatPattern).join("、") || "無"}｜早班：
              {policy.patternMapping.early.map(formatPattern).join("、") || "無"}｜指定組合班：
              {formatPattern(policy.patternMapping.combination)}｜其他比較班型：
              {policy.patternMapping.other.map(formatPattern).join("、") || "無"}
            </p>
            <details>
              <summary>微調班型歸類</summary>
              <fieldset>
                <legend>晚班分類</legend>
                {allPatterns.map(p => (
                  <label key={"late-" + patternKey(p)}>
                    <input
                      type="checkbox"
                      aria-label={"晚班 " + formatPattern(p)}
                      checked={policy.patternMapping.late.some(item => samePattern(item, p))}
                      onChange={e => toggleCategory("late", p, e.target.checked)}
                    />
                    {formatPattern(p)}
                  </label>
                ))}
              </fieldset>
              <fieldset>
                <legend>早班分類</legend>
                {allPatterns.map(p => (
                  <label key={"early-" + patternKey(p)}>
                    <input
                      type="checkbox"
                      aria-label={"早班 " + formatPattern(p)}
                      checked={policy.patternMapping.early.some(item => samePattern(item, p))}
                      onChange={e => toggleCategory("early", p, e.target.checked)}
                    />
                    {formatPattern(p)}
                  </label>
                ))}
              </fieldset>
              <div>
                <label>
                  指定組合班{" "}
                  <select
                    value={patternKey(policy.patternMapping.combination)}
                    onChange={e => {
                      const found = policy.patternMapping.late.find(p => patternKey(p) === e.target.value) ?? [];
                      change({...policy, patternMapping: {...policy.patternMapping, combination: found}});
                    }}
                  >
                    <option value="">未指定</option>
                    {policy.patternMapping.late
                      .filter(p => p.length >= 2)
                      .map(p => (
                        <option key={patternKey(p)} value={patternKey(p)}>
                          {formatPattern(p)}
                        </option>
                      ))}
                  </select>
                </label>
              </div>
              <fieldset>
                <legend>其他比較班型</legend>
                {allPatterns
                  .filter(p => p.length >= 2)
                  .map(p => (
                    <label key={"other-" + patternKey(p)}>
                      <input
                        type="checkbox"
                        aria-label={"其他比較 " + formatPattern(p)}
                        checked={policy.patternMapping.other.some(item => samePattern(item, p))}
                        onChange={e => toggleCategory("other", p, e.target.checked)}
                      />
                      {formatPattern(p)}
                    </label>
                  ))}
              </fieldset>
            </details>
          </fieldset>
        )}
      </fieldset>
    </section>
  );
}
