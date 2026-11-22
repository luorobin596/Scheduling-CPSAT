import {useEffect, useState} from "react";
import {
  DAYS,
  WEEKDAY_ORDER,
  chronologicalShifts,
  isCellOpen,
  normalizeWeekly,
  pruneDailyMinimums,
  rebuildSlots,
  roleReferences,
  type Configuration,
  type CoverageConfig,
  type CoverageSlot,
  type Role,
  type WeeklyRow,
} from "./configuration";

function Count({label, value, onChange}: {label: string; value: number; onChange: (n: number) => void}) {
  const [text, setText] = useState(Number.isNaN(value) ? "" : String(value));
  useEffect(() => {
    if (!Number.isNaN(value) && Number(text) !== value) setText(String(value));
  }, [value]);
  const invalid = !/^\d+$/.test(text);
  return (
    <label className="count-field">
      <span>{label}</span>
      <input
        type="text"
        inputMode="numeric"
        aria-invalid={invalid || undefined}
        value={text}
        onChange={e => {
          const next = e.target.value;
          setText(next);
          onChange(/^\d+$/.test(next) ? Number(next) : Number.NaN);
        }}
      />
      {invalid && <small role="alert">請輸入非負整數</small>}
    </label>
  );
}

export function RoleSettings({
  config,
  change,
}: {
  config: Configuration;
  change: (next: Configuration) => void;
}) {
  const [name, setName] = useState("");
  const [notice, setNotice] = useState("");
  const {roles, calendar, coverage, shifts} = config;
  const open = normalizeWeekly(calendar.weeklyOpen);

  function updateRoles(nextRoles: Role[], nextMode = coverage.countingMode) {
    const mode: CoverageConfig["countingMode"] = nextRoles.length <= 1 ? "INDEPENDENT" : nextMode;
    const baseCoverage: CoverageConfig =
      mode === coverage.countingMode ? coverage : {...coverage, countingMode: mode, slots: []};
    change({
      ...config,
      roles: nextRoles,
      coverage: {
        ...baseCoverage,
        slots: rebuildSlots(nextRoles, open, baseCoverage),
        dailyDistinctMinimums: pruneDailyMinimums(nextRoles, coverage.dailyDistinctMinimums),
      },
    });
  }

  function setWeekly(roleId: string, rows: WeeklyRow[]) {
    const normalized = normalizeWeekly(rows);
    const blocking = config.fixedAssignments.filter(
      f => f.roleId === roleId && !isCellOpen(normalized, f.weekday, f.shiftId),
    );
    if (blocking.length) {
      const labels = blocking.map(f => `${DAYS[f.weekday]} ${shiftName(f.shiftId)}`);
      setNotice(`無法關閉該職務開班時段，請先移除以下每週固定班：${labels.join("、")}`);
      return;
    }
    setNotice("");
    updateRoles(roles.map(r => (r.roleId === roleId ? {...r, weeklyOpen: normalized} : r)));
  }

  function removeRole(role: Role) {
    const refs = roleReferences(config, role.roleId);
    if (refs.length) {
      setNotice(`無法刪除職務「${role.name}」，請先解除以下引用：${refs.join("、")}`);
      return;
    }
    setNotice("");
    const nextColors = {...config.presentation.roleTextColors};
    delete nextColors[role.roleId];
    const nextRoles = roles.filter(r => r.roleId !== role.roleId);
    const mode: CoverageConfig["countingMode"] = nextRoles.length <= 1 ? "INDEPENDENT" : coverage.countingMode;
    const baseCoverage: CoverageConfig =
      mode === coverage.countingMode ? coverage : {...coverage, countingMode: mode, slots: []};
    change({
      ...config,
      roles: nextRoles,
      coverage: {
        ...baseCoverage,
        slots: rebuildSlots(nextRoles, open, baseCoverage),
        dailyDistinctMinimums: pruneDailyMinimums(nextRoles, coverage.dailyDistinctMinimums),
      },
      presentation: {...config.presentation, roleTextColors: nextColors},
    });
  }

  function changeSlot(index: number, patch: Partial<CoverageSlot>) {
    change({
      ...config,
      coverage: {...coverage, slots: coverage.slots.map((s, i) => (i === index ? {...s, ...patch} : s))},
    });
  }

  function setDailyDistinct(roleId: string, weekday: number, minimumCount: number) {
    const rest = coverage.dailyDistinctMinimums.filter(m => !(m.roleId === roleId && m.weekday === weekday));
    const next = minimumCount === 0 ? rest : [...rest, {roleId, weekday, minimumCount}];
    change({...config, coverage: {...coverage, dailyDistinctMinimums: next}});
  }

  const roleName = (id?: string) => roles.find(r => r.roleId === id)?.name ?? "";
  const shiftName = (id: string) => shifts.find(s => s.shiftId === id)?.name ?? "";

  const matrixWeekdays = WEEKDAY_ORDER.filter(day => coverage.slots.some(s => s.weekday === day));
  const matrixShifts = chronologicalShifts(shifts).filter(s => coverage.slots.some(slot => slot.shiftId === s.shiftId));

  return (
    <section id="section-roles" aria-label="職務與需求">
      <h2>職務與需求</h2>
      {notice && <p role="alert">{notice}</p>}
      <label>
        新增職務名稱 <input value={name} onChange={e => setName(e.target.value)} />
      </label>
      <button
        type="button"
        disabled={!name.trim()}
        onClick={() => {
          setNotice("");
          updateRoles([...roles, {roleId: crypto.randomUUID(), name: name.trim(), weeklyOpen: []}]);
          setName("");
        }}
      >
        新增職務
      </button>
      {roles.map(r => (
        <fieldset key={r.roleId}>
          <legend>{r.name}</legend>
          <label>
            <input
              type="checkbox"
              aria-label={r.name + " 全選營業時段"}
              checked={
                open.some(w => w.shiftIds.length > 0) &&
                open.every(w => w.shiftIds.every(s => isCellOpen(r.weeklyOpen, w.weekday, s)))
              }
              onChange={e => setWeekly(r.roleId, e.target.checked ? structuredClone(open) : [])}
            />
            全選營業時段
          </label>
          <button type="button" onClick={() => removeRole(r)}>
            刪除職務
          </button>
          {open.map(w => (
            <div key={w.weekday}>
              {DAYS[w.weekday]}{" "}
              {w.shiftIds.map(id => (
                <label key={id}>
                  <input
                    type="checkbox"
                    aria-label={[r.name, DAYS[w.weekday], shiftName(id)].join(" ")}
                    checked={isCellOpen(r.weeklyOpen, w.weekday, id)}
                    onChange={e => {
                      const ids = new Set(r.weeklyOpen.find(row => row.weekday === w.weekday)?.shiftIds);
                      if (e.target.checked) ids.add(id);
                      else ids.delete(id);
                      setWeekly(r.roleId, [
                        ...r.weeklyOpen.filter(row => row.weekday !== w.weekday),
                        {weekday: w.weekday, shiftIds: [...ids]},
                      ]);
                    }}
                  />
                  {shiftName(id)}
                </label>
              ))}
            </div>
          ))}
        </fieldset>
      ))}
      {roles.length > 1 && (
        <label>
          需求計數方式{" "}
          <select
            value={coverage.countingMode}
            onChange={e => {
              if (
                coverage.slots.some(
                  s =>
                    s.targetCount ||
                    s.minimumFullTime ||
                    s.maximumCount ||
                    s.roleRequirements?.some(r => r.minimumCount || r.maximumCount),
                ) &&
                !confirm("切換計數方式會重設各時段需求，繼續嗎？")
              )
                return;
              const next: CoverageConfig = {
                ...coverage,
                countingMode: e.target.value as CoverageConfig["countingMode"],
                slots: [],
              };
              change({...config, coverage: {...next, slots: rebuildSlots(roles, open, next)}});
            }}
          >
            <option value="INDEPENDENT">各職務獨立計數</option>
            <option value="SHARED">同時段共用人數</option>
          </select>
        </label>
      )}
      {matrixWeekdays.length > 0 && matrixShifts.length > 0 && (
        <div className="matrix-wrap">
          <h3>人力需求表格（星期 × 班別）</h3>
          <table className="coverage-matrix">
            <thead>
              <tr>
                <th>星期</th>
                {matrixShifts.map(s => (
                  <th key={s.shiftId}>{s.name}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {matrixWeekdays.map(day => (
                <tr key={day}>
                  <th scope="row">{DAYS[day]}</th>
                  {matrixShifts.map(shift => {
                    const cellEntries = coverage.slots
                      .map((slot, index) => ({slot, index}))
                      .filter(({slot}) => slot.weekday === day && slot.shiftId === shift.shiftId);
                    return (
                      <td key={shift.shiftId}>
                        {cellEntries.length === 0 ? (
                          <span>—</span>
                        ) : (
                          cellEntries.map(({slot: s, index: i}) => (
                            <fieldset key={[s.weekday, s.shiftId, s.roleId].join("|")}>
                              <legend>
                                {[DAYS[s.weekday], shiftName(s.shiftId), s.roleId ? roleName(s.roleId) : "共用需求"].join(
                                  " ",
                                )}
                              </legend>
                              <Count label="需求人數" value={s.targetCount} onChange={n => changeSlot(i, {targetCount: n})} />
                              <Count
                                label="最低正職"
                                value={s.minimumFullTime}
                                onChange={n => changeSlot(i, {minimumFullTime: n})}
                              />
                              <Count label="人數上限" value={s.maximumCount} onChange={n => changeSlot(i, {maximumCount: n})} />
                              {s.roleRequirements?.map(r => (
                                <div key={r.roleId}>
                                  {(["minimumCount", "maximumCount"] as const).map(field => (
                                    <Count
                                      key={field}
                                      label={roleName(r.roleId) + (field === "minimumCount" ? " 最低人數" : " 上限")}
                                      value={r[field]}
                                      onChange={n =>
                                        changeSlot(i, {
                                          roleRequirements: s.roleRequirements?.map(item =>
                                            item.roleId === r.roleId ? {...item, [field]: n} : item,
                                          ),
                                        })
                                      }
                                    />
                                  ))}
                                </div>
                              ))}
                            </fieldset>
                          ))
                        )}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {roles.some(r => r.weeklyOpen.length > 0) && (
        <fieldset>
          <legend>每日最低不同人數</legend>
          {roles
            .filter(r => r.weeklyOpen.length > 0)
            .map(r => (
              <div key={r.roleId}>
                <strong>{r.name}</strong>{" "}
                {WEEKDAY_ORDER.filter(day => r.weeklyOpen.some(w => w.weekday === day && w.shiftIds.length > 0)).map(
                  day => {
                    const entry = coverage.dailyDistinctMinimums.find(
                      m => m.roleId === r.roleId && m.weekday === day,
                    );
                    return (
                      <Count
                        key={day}
                        label={`${r.name} ${DAYS[day]} 最低不同人數`}
                        value={entry ? entry.minimumCount : 0}
                        onChange={n => setDailyDistinct(r.roleId, day, n)}
                      />
                    );
                  },
                )}
              </div>
            ))}
        </fieldset>
      )}
    </section>
  );
}
