import {useEffect, useRef, useState} from "react";
import {chronologicalShifts, DAYS, type Configuration, type LeaveDay, type StaffMember} from "./configuration";

const LEAVE_MODES = [["FULL_OFF", "全天休"], ["PARTIAL_OFF", "半天休"]] as const;

export function monthBounds(month: string): {min?: string; max?: string} {
  if (!/^\d{4}-\d{2}$/.test(month)) return {};
  const min = `${month}-01`;
  const end = new Date(`${min}T12:00:00Z`);
  end.setUTCMonth(end.getUTCMonth() + 1, 0);
  return {min, max: `${month}-${String(end.getUTCDate()).padStart(2, "0")}`};
}

type Props = {
  config: Configuration;
  staff: StaffMember;
  days: LeaveDay[];
  onDayChange: (date: string, next?: LeaveDay) => void;
};

export function LeaveCalendar({config, staff, days, onDayChange}: Props) {
  const [mode, setMode] = useState<LeaveDay["kind"] | "">("");
  const [activeDate, setActiveDate] = useState("");
  const shiftEditor = useRef<HTMLFieldSetElement>(null);
  const month = config.period.month;
  const {min, max} = monthBounds(month);
  const shifts = chronologicalShifts(config.shifts);
  const entries = new Map(days.map(day => [day.date, day]));
  const names = (ids: string[]) => ids.map(id => shifts.find(shift => shift.shiftId === id)?.name ?? id).join("、");

  function openShifts(date: string, weekday: number) {
    if (config.period.closedDates.includes(date)) return [];
    const ids = config.calendar.weeklyOpen.find(row => row.weekday === weekday)?.shiftIds ?? [];
    return shifts.filter(shift => ids.includes(shift.shiftId));
  }

  const startWeekday = min ? new Date(`${min}T12:00:00Z`).getUTCDay() : 0;
  const dayCount = max ? Number(max.slice(-2)) : 0;
  const weeks = Math.ceil((startWeekday + dayCount) / 7);
  const activeEntry = entries.get(activeDate);
  const activeWeekday = activeDate ? new Date(`${activeDate}T12:00:00Z`).getUTCDay() : -1;
  const activeShifts = openShifts(activeDate, activeWeekday);
  const off = activeEntry?.kind === "PARTIAL_OFF" ? activeEntry.offShiftIds : [];
  const eligibleForPartial = activeShifts.length >= 2;
  const offOutsideHours = off.some(id => !activeShifts.some(shift => shift.shiftId === id));
  const allOff = off.length > 0 && activeShifts.every(shift => off.includes(shift.shiftId));
  const required = off.length && !offOutsideHours && !allOff
    ? activeShifts.filter(shift => !off.includes(shift.shiftId)) : [];
  const unavailable = required.filter(shift => !staff.availableWeekly.some(
    row => row.weekday === activeWeekday && row.shiftIds.includes(shift.shiftId),
  ));

  useEffect(() => {
    if (activeDate) shiftEditor.current?.focus();
  }, [activeDate]);

  function chooseDate(date: string, openCount: number) {
    if (mode === "FULL_OFF" && openCount > 0) {
      setActiveDate("");
      onDayChange(date, entries.get(date)?.kind === "FULL_OFF" ? undefined : {date, kind: "FULL_OFF", offShiftIds: []});
    } else {
      setActiveDate(date);
    }
  }

  function toggleShift(shiftId: string, checked: boolean) {
    const next = checked ? [...off, shiftId] : off.filter(id => id !== shiftId);
    onDayChange(activeDate, next.length ? {date: activeDate, kind: "PARTIAL_OFF", offShiftIds: next} : undefined);
  }

  return (
    <>
      <div className="leave-mode" role="radiogroup" aria-label="排休方式">
        {LEAVE_MODES.map(([kind, label]) => (
          <label key={kind}>
            <input type="radio" name="leave-mode" checked={mode === kind} onChange={() => {
              setMode(kind);
              setActiveDate("");
            }} />
            {label}
          </label>
        ))}
      </div>
      {mode && (
        <div className="leave-calendar-layout">
          <table className="leave-calendar">
            <caption>{month.slice(0, 4)} 年 {Number(month.slice(5))} 月</caption>
            <thead><tr>{DAYS.map(day => <th scope="col" key={day}>{day}</th>)}</tr></thead>
            <tbody>
              {Array.from({length: weeks}, (_, week) => (
                <tr key={week}>
                  {DAYS.map((_, weekday) => {
                    const number = week * 7 + weekday - startWeekday + 1;
                    if (number < 1 || number > dayCount) return <td key={weekday} />;
                    const date = `${month}-${String(number).padStart(2, "0")}`;
                    const entry = entries.get(date);
                    const openCount = openShifts(date, weekday).length;
                    const canSelect = !!entry || openCount >= (mode === "FULL_OFF" ? 1 : 2);
                    const leave = entry?.kind === "FULL_OFF" ? "全天休"
                      : entry?.kind === "PARTIAL_OFF" ? `休 ${names(entry.offShiftIds)}` : "";
                    const availability = openCount === 0 ? "休診" : !canSelect ? "僅一班" : "";
                    const caption = [leave, availability].filter(Boolean).join(" · ");
                    return (
                      <td key={weekday}>
                        <button type="button" className="leave-date" data-leave={entry?.kind}
                          disabled={!canSelect} aria-label={[date, caption].filter(Boolean).join(" ")}
                          aria-pressed={mode === "FULL_OFF" ? entry?.kind === "FULL_OFF" : activeDate === date}
                          title={availability === "僅一班" ? "當日僅一個營業班別，可選全天休" : caption || undefined}
                          onClick={() => chooseDate(date, openCount)}>
                          <span>{number}</span>
                          {caption && <small>{caption}</small>}
                        </button>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
          {activeDate && (
            <fieldset className="leave-shift-editor" ref={shiftEditor} tabIndex={-1}>
              <legend>{activeDate} {eligibleForPartial ? "休假班別" : "排休"}</legend>
              {eligibleForPartial && (
                <div className="leave-shift-options">
                  {activeShifts.map(shift => (
                    <label key={shift.shiftId}>
                      <input type="checkbox" checked={off.includes(shift.shiftId)}
                        onChange={e => toggleShift(shift.shiftId, e.target.checked)} />
                      休 {shift.name}
                    </label>
                  ))}
                </div>
              )}
              {activeEntry?.kind === "FULL_OFF" && <p>目前為全天休</p>}
              {required.length > 0 && <p>指定上班：{required.map(shift => shift.name).join("、")}</p>}
              {eligibleForPartial && off.length === 0 && !activeEntry && <p>勾選要休的班別。未選班別時由系統安排。</p>}
              {offOutsideHours && <p role="alert">原排休包含已停開的班別，請清除後重新選擇。</p>}
              {!offOutsideHours && allOff && <p role="alert">已勾選當日全部班別，請改選全天休或取消部分勾選。</p>}
              {unavailable.length > 0 && (
                <p role="alert">{staff.name}（{activeDate}）超出常態時段：{unavailable.map(shift => shift.name).join("、")}</p>
              )}
              {activeEntry && (
                <button type="button" onClick={() => onDayChange(activeDate)}>清除此日</button>
              )}
            </fieldset>
          )}
        </div>
      )}
    </>
  );
}
