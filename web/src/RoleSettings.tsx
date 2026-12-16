import {useState} from "react";
import {CoverageEditor} from "./CoverageEditor";
import {
  DAYS,
  WEEKDAY_ORDER,
  chronologicalShifts,
  isCellOpen,
  normalizeWeekly,
  rebuildSlots,
  roleReferences,
  type Configuration,
  type CoverageConfig,
  type CoverageSlot,
  type Role,
  type WeeklyRow,
} from "./configuration";

const ROLE_PRESETS = [
  {name: "骨科", savedNames: ["骨科"], defaultColor: undefined},
  {name: "兒童", savedNames: ["兒童", "小兒"], defaultColor: "#cc0000"},
] as const;

const ROLE_COLOR_OPTIONS = [
  {value: "", label: "預設黑色"},
  {value: "#cc0000", label: "紅色（#cc0000）"},
  {value: "#1d4ed8", label: "藍色（#1d4ed8）"},
  {value: "#7c3aed", label: "紫色（#7c3aed）"},
  {value: "#0f766e", label: "深綠（#0f766e）"},
] as const;

const PER_SHIFT_FIELDS = [
  {key: "targetCount", label: "需求人數"},
  {key: "minimumFullTime", label: "最低正職人數"},
  {key: "maximumCount", label: "人數上限"},
] as const;

const SHARED_ROLE_FIELDS = [
  {key: "minimumCount", label: "最低人數"},
  {key: "maximumCount", label: "人數上限"},
] as const;

type CoverageCount = typeof PER_SHIFT_FIELDS[number]["key"];
type SharedRoleCount = typeof SHARED_ROLE_FIELDS[number]["key"];

const slotKey = (slot: CoverageSlot) => `${slot.weekday}|${slot.shiftId}`;

export function RoleSettings({
  config,
  change,
}: {
  config: Configuration;
  change: (next: Configuration) => void;
}) {
  const [notice, setNotice] = useState("");
  const {roles, calendar, coverage, shifts} = config;
  const open = normalizeWeekly(calendar.weeklyOpen);
  const shared = coverage.countingMode === "SHARED";

  function updateRoles(nextRoles: Role[], presentation = config.presentation) {
    const mode = nextRoles.length <= 1 ? "INDEPENDENT" : coverage.countingMode;
    const baseCoverage: CoverageConfig =
      mode === coverage.countingMode ? coverage : {...coverage, countingMode: mode, slots: []};
    change({
      ...config,
      roles: nextRoles,
      presentation,
      coverage: {
        ...baseCoverage,
        slots: rebuildSlots(nextRoles, open, baseCoverage),
      },
    });
  }

  function setRoleTextColor(roleId: string, color: string) {
    const nextColors = {...config.presentation.roleTextColors};
    if (color) nextColors[roleId] = color;
    else delete nextColors[roleId];
    change({
      ...config,
      presentation: {...config.presentation, roleTextColors: nextColors},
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
    updateRoles(nextRoles, {...config.presentation, roleTextColors: nextColors});
  }

  function changeSlots(update: (slot: CoverageSlot) => CoverageSlot) {
    change({
      ...config,
      coverage: {...coverage, slots: coverage.slots.map(update)},
    });
  }

  function updateCounts(roleId: string | undefined, field: CoverageCount, value: number, key?: string) {
    changeSlots(slot => {
      if (slot.roleId !== roleId || (key !== undefined && slotKey(slot) !== key)) return slot;
      if (key === undefined && field === "targetCount" && Number.isFinite(value)) {
        return {...slot, targetCount: value, maximumCount: Math.max(slot.maximumCount, value)};
      }
      return {...slot, [field]: value};
    });
  }

  function updateSharedRoleCounts(roleId: string, field: SharedRoleCount, value: number, key?: string) {
    changeSlots(slot => {
      if (!slot.roleRequirements?.some(requirement => requirement.roleId === roleId)) return slot;
      if (key !== undefined && slotKey(slot) !== key) return slot;
      return {
        ...slot,
        roleRequirements: slot.roleRequirements.map(requirement =>
          requirement.roleId === roleId ? {...requirement, [field]: value} : requirement),
      };
    });
  }

  const shiftName = (id: string) => shifts.find(s => s.shiftId === id)?.name ?? "";
  const orderedShifts = chronologicalShifts(shifts);
  const orderedSlots = WEEKDAY_ORDER.flatMap(day => orderedShifts.flatMap(shift =>
    coverage.slots.filter(slot => slot.weekday === day && slot.shiftId === shift.shiftId),
  ));
  const entryLabel = (slot: CoverageSlot, name: string) => `${DAYS[slot.weekday]} ${shiftName(slot.shiftId)} ${name}`;

  return (
    <section id="section-roles" aria-label="職務與需求">
      <h2>職務與需求</h2>
      {notice && <p role="alert">{notice}</p>}
      <fieldset>
        <legend>啟用職務</legend>
        {ROLE_PRESETS.map(({name, savedNames, defaultColor}) => {
          const role = savedNames.map(savedName => roles.find(r => r.name === savedName)).find(Boolean);
          return (
            <label key={name}>
              <input
                type="checkbox"
                checked={!!role}
                onChange={event => {
                  if (event.target.checked) {
                    setNotice("");
                    const newRoleId = crypto.randomUUID();
                    const nextPresentation = defaultColor
                      ? {
                          ...config.presentation,
                          roleTextColors: {
                            ...config.presentation.roleTextColors,
                            [newRoleId]: defaultColor,
                          },
                        }
                      : config.presentation;
                    updateRoles([...roles, {roleId: newRoleId, name, weeklyOpen: []}], nextPresentation);
                  } else if (role) {
                    removeRole(role);
                  }
                }}
              />
              {name}
            </label>
          );
        })}
      </fieldset>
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
      {roles.map(r => {
        const rawColor = config.presentation.roleTextColors[r.roleId] ?? "";
        const matchedOption = ROLE_COLOR_OPTIONS.find(
          opt => opt.value.toLowerCase() === rawColor.toLowerCase(),
        );
        const colorValue = matchedOption ? matchedOption.value : rawColor;
        const hasCustomColor = Boolean(rawColor) && !matchedOption;
        return (
        <fieldset key={r.roleId}>
          <legend>{r.name}</legend>
          <div className="role-toolbar">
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
            <label className="role-color-field">
              班別字色{" "}
              <span
                className="role-color-swatch"
                aria-hidden="true"
                style={{backgroundColor: rawColor || "#111827"}}
              />
              <select
                value={colorValue}
                onChange={e => setRoleTextColor(r.roleId, e.target.value)}
              >
                {ROLE_COLOR_OPTIONS.map(opt => (
                  <option key={opt.value || "default"} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
                {hasCustomColor && <option value={rawColor}>自訂（{rawColor}）</option>}
              </select>
            </label>
            <button type="button" onClick={() => removeRole(r)}>
              刪除職務
            </button>
          </div>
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
          {shared ? (
            <CoverageEditor<SharedRoleCount>
              entries={orderedSlots.flatMap(slot => {
                const requirement = slot.roleRequirements?.find(item => item.roleId === r.roleId);
                return requirement ? [{key: slotKey(slot), label: entryLabel(slot, r.name), counts: requirement}] : [];
              })}
              fields={SHARED_ROLE_FIELDS}
              onChange={(field, value, key) => updateSharedRoleCounts(r.roleId, field, value, key)}
            />
          ) : (
            <CoverageEditor<CoverageCount>
              entries={orderedSlots.filter(slot => slot.roleId === r.roleId).map(slot => ({
                key: slotKey(slot), label: entryLabel(slot, r.name), counts: slot,
              }))}
              fields={PER_SHIFT_FIELDS}
              bulkFields={PER_SHIFT_FIELDS.slice(0, 2)}
              onChange={(field, value, key) => updateCounts(r.roleId, field, value, key)}
            />
          )}
        </fieldset>
        );
      })}
      {shared && orderedSlots.length > 0 && (
        <fieldset>
          <legend>同時段共用需求</legend>
          <CoverageEditor<CoverageCount>
            entries={orderedSlots.map(slot => ({key: slotKey(slot), label: entryLabel(slot, "共用需求"), counts: slot}))}
            fields={PER_SHIFT_FIELDS}
            bulkFields={PER_SHIFT_FIELDS.slice(0, 2)}
            onChange={(field, value, key) => updateCounts(undefined, field, value, key)}
          />
        </fieldset>
      )}
    </section>
  );
}
