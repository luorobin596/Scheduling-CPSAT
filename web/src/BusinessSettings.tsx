import {useState} from "react";
import {
  DAYS,
  STANDARD_SHIFTS,
  WEEKDAY_ORDER,
  applyCalendarChange,
  chronologicalShifts,
  buildPatternMapping,
  fixedBlockingCalendarChange,
  inferShiftSlotRoles,
  shiftReferences,
  stripShiftFromPatternMapping,
  type CalendarConfig,
  type Configuration,
  type Shift,
  type StandardShiftKey,
} from "./configuration";

export type Business = Pick<Configuration, "shifts" | "calendar">;

export function hoursToMinutes(value: string): number | null {
  if (!/^\d+(\.\d+)?$/.test(value)) return null;
  const [whole, fraction = ""] = value.split(".");
  const scale = 10n ** BigInt(fraction.length);
  const numerator = BigInt(whole + fraction) * 60n;
  if (numerator % scale !== 0n || numerator / scale > BigInt(Number.MAX_SAFE_INTEGER)) return null;
  return Number(numerator / scale);
}

function clockMinutes(time: string) {
  if (!time) return NaN;
  const [h, m] = time.split(":").map(Number);
  return h * 60 + m;
}

export function BusinessSettings({
  config,
  change,
}: {
  config: Configuration;
  change: (next: Configuration) => void;
}) {
  const [name, setName] = useState("");
  const [paidText, setPaidText] = useState<Record<string, string>>({});
  const [notice, setNotice] = useState("");
  const {calendar, shifts} = config;
  const orderedShifts = chronologicalShifts(shifts);
  const slotRoles = inferShiftSlotRoles(config.comfortPolicy.patternMapping, shifts);

  function updateShift(shift: Shift, fields: Partial<Shift>) {
    setNotice("");
    change({...config, shifts: shifts.map(s => (s.shiftId === shift.shiftId ? {...s, ...fields} : s))});
  }

  function updateTime(shift: Shift, fields: Partial<Shift>) {
    const next = {...shift, ...fields};
    const duration = clockMinutes(next.endTime) - clockMinutes(next.startTime);
    if (
      duration > 0 &&
      paidText[shift.shiftId] === undefined &&
      (shift.paidMinutes === clockMinutes(shift.endTime) - clockMinutes(shift.startTime) ||
        !shift.endTime ||
        !shift.startTime)
    ) {
      fields.paidMinutes = duration;
    }
    updateShift(shift, fields);
  }

  function updateCalendar(nextCalendar: CalendarConfig) {
    const blocking = fixedBlockingCalendarChange(config, nextCalendar);
    if (blocking.length) {
      setNotice(`無法關閉營業時段，請先移除以下每週固定班：${blocking.join("、")}`);
      return;
    }
    setNotice("");
    change(applyCalendarChange(config, nextCalendar));
  }

  function toggleOpen(day: number, id: string, checked: boolean) {
    const ids = new Set(calendar.weeklyOpen.find(r => r.weekday === day)?.shiftIds);
    if (checked) ids.add(id);
    else ids.delete(id);
    setOpenShifts(day, [...ids]);
  }

  function setOpenShifts(day: number, ids: string[]) {
    const rows = calendar.weeklyOpen.filter(r => r.weekday !== day);
    if (ids.length) rows.push({weekday: day, shiftIds: [...ids]});
    updateCalendar({...calendar, closedWeekdays: calendar.closedWeekdays.filter(d => d !== day), weeklyOpen: rows.sort((a, b) => a.weekday - b.weekday)});
  }

  function removeShift(shift: Shift) {
    const refs = shiftReferences(config, shift.shiftId);
    if (refs.length) {
      setNotice(`無法刪除班別「${shift.name}」，請先解除以下引用：${refs.join("、")}`);
      return;
    }
    setNotice("");
    const nextPaid = {...paidText};
    delete nextPaid[shift.shiftId];
    setPaidText(nextPaid);
    change({
      ...config,
      shifts: shifts.filter(s => s.shiftId !== shift.shiftId),
      comfortPolicy: {
        ...config.comfortPolicy,
        patternMapping: stripShiftFromPatternMapping(config.comfortPolicy.patternMapping, shift.shiftId),
      },
    });
  }

  function toggleStandardShift(key: StandardShiftKey, checked: boolean) {
    const existingId = slotRoles[key];
    if (checked) {
      if (existingId) return;
      const preset = STANDARD_SHIFTS[key];
      const shiftId = crypto.randomUUID();
      const nextRoles = {...slotRoles, [key]: shiftId};
      setNotice("");
      change({
        ...config,
        shifts: [
          ...shifts,
          {
            shiftId,
            name: preset.name,
            startTime: preset.startTime,
            endTime: preset.endTime,
            paidMinutes: preset.paidMinutes,
          },
        ],
        comfortPolicy: {
          ...config.comfortPolicy,
          patternMapping: buildPatternMapping(nextRoles),
        },
      });
      return;
    }
    if (!existingId) return;
    const shift = shifts.find(s => s.shiftId === existingId);
    if (!shift) return;
    const refs = shiftReferences(config, existingId);
    if (refs.length) {
      setNotice(`無法停用班別「${shift.name}」，請先解除以下引用：${refs.join("、")}`);
      return;
    }
    const nextRoles = {...slotRoles};
    delete nextRoles[key];
    setNotice("");
    const nextPaid = {...paidText};
    delete nextPaid[existingId];
    setPaidText(nextPaid);
    change({
      ...config,
      shifts: shifts.filter(s => s.shiftId !== existingId),
      comfortPolicy: {
        ...config.comfortPolicy,
        patternMapping: buildPatternMapping(nextRoles),
      },
    });
  }

  return (
    <section id="section-business" aria-label="班別及每週營業">
      <h2>營業設定</h2>
      {notice && <p role="alert">{notice}</p>}
      <h3>班別與計薪</h3>
      <fieldset>
        <legend>快速啟用常用班別（A／B／C）</legend>
        {(["A", "B", "C"] as const).map(key => {
          const preset = STANDARD_SHIFTS[key];
          return (
            <label key={key}>
              <input
                type="checkbox"
                checked={!!slotRoles[key]}
                onChange={e => toggleStandardShift(key, e.target.checked)}
              />
              {preset.label}
            </label>
          );
        })}
      </fieldset>
      <label>
        新增班別名稱 <input value={name} onChange={e => setName(e.target.value)} />
      </label>
      <button
        type="button"
        disabled={!name.trim()}
        onClick={() => {
          setNotice("");
          change({
            ...config,
            shifts: [
              ...shifts,
              {shiftId: crypto.randomUUID(), name: name.trim(), startTime: "", endTime: "", paidMinutes: 0},
            ],
          });
          setName("");
        }}
      >
        新增班別
      </button>
      {orderedShifts.map(s => {
        const crossMidnight = !!s.startTime && !!s.endTime && s.startTime >= s.endTime;
        const badPaid = s.paidMinutes < 0;
        return (
          <fieldset key={s.shiftId}>
            <legend>{s.name}</legend>
            <label>
              班別名稱 <input value={s.name} onChange={e => updateShift(s, {name: e.target.value})} />
            </label>
            <label>
              開始時間{" "}
              <input type="time" value={s.startTime} onChange={e => updateTime(s, {startTime: e.target.value})} />
            </label>
            <label>
              結束時間{" "}
              <input type="time" value={s.endTime} onChange={e => updateTime(s, {endTime: e.target.value})} />
            </label>
            <label>
              計薪時數{" "}
              <input
                inputMode="decimal"
                value={paidText[s.shiftId] ?? String(s.paidMinutes / 60)}
                onChange={e => {
                  setPaidText({...paidText, [s.shiftId]: e.target.value});
                  updateShift(s, {paidMinutes: hoursToMinutes(e.target.value) ?? -1});
                }}
              />
            </label>
            <button type="button" onClick={() => removeShift(s)}>
              刪除班別
            </button>
            {crossMidnight && <p role="alert">{s.name}：結束須晚於開始，第一版不支援跨午夜</p>}
            {badPaid && <p role="alert">{s.name}：計薪時數須精確換算為非負整分鐘</p>}
          </fieldset>
        );
      })}
      <h3>每週營業模板</h3>
      <table>
        <thead>
          <tr>
            <th>星期</th>
            <th>休診</th>
            <th>全天</th>
            {orderedShifts.map(s => (
              <th key={s.shiftId}>{s.name}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {WEEKDAY_ORDER.map(day => (
            <tr key={day}>
              <th scope="row">{DAYS[day]}</th>
              <td>
                <input
                  type="checkbox"
                  aria-label={DAYS[day] + "休診"}
                  checked={calendar.closedWeekdays.includes(day)}
                  onChange={e => {
                    const closed = new Set(calendar.closedWeekdays);
                    if (e.target.checked) closed.add(day);
                    else closed.delete(day);
                    updateCalendar({
                      ...calendar,
                      closedWeekdays: [...closed].sort((a, b) => a - b),
                      weeklyOpen: calendar.weeklyOpen.filter(r => !closed.has(r.weekday)),
                    });
                  }}
                />
              </td>
              <td>
                <input type="checkbox" aria-label={DAYS[day] + "全天"} disabled={!shifts.length}
                  checked={shifts.length > 0 && shifts.every(s => calendar.weeklyOpen.find(r => r.weekday === day)?.shiftIds.includes(s.shiftId))}
                  onChange={e => setOpenShifts(day, e.target.checked ? orderedShifts.map(s => s.shiftId) : [])}
                />
              </td>
              {orderedShifts.map(s => (
                <td key={s.shiftId}>
                  <input
                    type="checkbox"
                    aria-label={DAYS[day] + " " + s.name}
                    checked={calendar.weeklyOpen.some(r => r.weekday === day && r.shiftIds.includes(s.shiftId))}
                    onChange={e => toggleOpen(day, s.shiftId, e.target.checked)}
                  />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
