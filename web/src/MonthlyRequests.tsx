import {useState} from "react";
import {chronologicalShifts} from "./configuration";
import type {Team} from "./StaffSettings";

type Day = {date: string; kind: "FULL_OFF" | "PARTIAL_OFF"; offShiftIds: string[]};
type Request = {staffId: string; submissionState: "SUBMITTED" | "NOT_SUBMITTED"; days: Day[]};
export type Monthly = Team & {period: {month: string; closedDates: string[]}; requests: Request[]};

function monthBounds(month: string): {min?: string; max?: string} {
  const match = /^(\d{4})-(\d{2})$/.exec(month);
  if (!match) return {};
  const year = Number(match[1]);
  const m = Number(match[2]);
  const lastDay = new Date(Date.UTC(year, m, 0)).getUTCDate();
  return {min: `${month}-01`, max: `${month}-${String(lastDay).padStart(2, "0")}`};
}

export function MonthlyRequests({config, change}: {config: Monthly; change: (c: Monthly) => void}) {
  const [person, setPerson] = useState("");
  const [date, setDate] = useState("");
  const [closure, setClosure] = useState("");
  const bounds = monthBounds(config.period.month);
  const staff = config.staff.find(s => s.staffId === person);
  const request = config.requests.find(r => r.staffId === person);
  const day = request?.days.find(d => d.date === date);
  const weekday = date ? new Date(date + "T12:00:00Z").getUTCDay() : -1;
  const rawOpen = config.period.closedDates.includes(date)
    ? []
    : (config.calendar.weeklyOpen.find(w => w.weekday === weekday)?.shiftIds ?? []);
  const orderedShifts = chronologicalShifts(config.shifts);
  const open = orderedShifts.map(s => s.shiftId).filter(id => rawOpen.includes(id));
  const valid = date.slice(0, 7) === config.period.month && open.length > 0;
  const partialTooFew = day?.kind === "PARTIAL_OFF" && day.offShiftIds.length === 0;
  const partialAllOff = day?.kind === "PARTIAL_OFF" && day.offShiftIds.length >= open.length;
  const partialValid = day?.kind === "PARTIAL_OFF" && !partialTooFew && !partialAllOff;
  const required = partialValid ? open.filter(id => !day.offShiftIds.includes(id)) : [];
  const names = (ids: string[]) => ids.map(id => config.shifts.find(s => s.shiftId === id)?.name ?? id).join("、");
  const conflict = required.filter(
    id => !staff?.availableWeekly.some(w => w.weekday === weekday && w.shiftIds.includes(id)),
  );
  const closedDateConflicts = config.requests.flatMap(r => {
    const member = config.staff.find(s => s.staffId === r.staffId)?.name ?? r.staffId;
    return r.days
      .filter(d => config.period.closedDates.includes(d.date))
      .map(d => `${member}（${d.date}）`);
  });

  function record(days: Day[], submitted: boolean) {
    change({
      ...config,
      requests: [
        ...config.requests.filter(r => r.staffId !== person),
        {staffId: person, submissionState: submitted ? "SUBMITTED" : "NOT_SUBMITTED", days},
      ],
    });
  }

  function setDay(value?: Day) {
    const remaining = request?.days.filter(d => d.date !== date) ?? [];
    const nextDays = value ? [...remaining, value].sort((a, b) => a.date.localeCompare(b.date)) : remaining;
    record(nextDays, true);
  }

  function clearDate(targetDate: string) {
    const remaining = request?.days.filter(d => d.date !== targetDate) ?? [];
    record(remaining, true);
  }

  const ftStaff = config.staff.filter(s => s.employmentType === "FT");

  return (
    <section>
      <h2>每月排休</h2>
      <fieldset>
        <legend>特殊全院休診</legend>
        <label>
          特殊休診日期{" "}
          <input
            type="date"
            min={bounds.min}
            max={bounds.max}
            value={closure}
            onChange={e => setClosure(e.target.value)}
          />
        </label>
        <button
          type="button"
          disabled={closure.slice(0, 7) !== config.period.month || config.period.closedDates.includes(closure)}
          onClick={() => {
            change({
              ...config,
              period: {...config.period, closedDates: [...config.period.closedDates, closure].sort()},
            });
            setClosure("");
          }}
        >
          加入休診日
        </button>
        {config.period.closedDates.map(d => (
          <p key={d}>
            {d}（額外給假）{" "}
            <button
              type="button"
              aria-label={`移除休診日 ${d}`}
              onClick={() =>
                change({
                  ...config,
                  period: {...config.period, closedDates: config.period.closedDates.filter(v => v !== d)},
                })
              }
            >
              移除休診日
            </button>
          </p>
        ))}
        {closedDateConflicts.length > 0 && (
          <p role="alert">特殊休診日已有個人排休，儲存前請清除：{closedDateConflicts.join("、")}</p>
        )}
      </fieldset>
      <fieldset>
        <legend>個人月排休</legend>
        {ftStaff.length > 0 && (
          <p>
            正職意願狀態：
            {ftStaff
              .map(s => {
                const req = config.requests.find(r => r.staffId === s.staffId);
                const submitted = req?.submissionState === "SUBMITTED";
                return `${s.name}（${submitted ? `已提交，${req?.days.length ?? 0} 天` : "未提交"}）`;
              })
              .join("｜")}
          </p>
        )}
        <label>
          選擇員工{" "}
          <select value={person} onChange={e => setPerson(e.target.value)}>
            <option value="">選擇人員</option>
            {config.staff.map(s => (
              <option key={s.staffId} value={s.staffId}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
        {staff && (
          <>
            {staff.employmentType === "PT" && <p>兼職人員不參與自動排班與月排休額度計算</p>}
            <label>
              <input
                type="checkbox"
                checked={request?.submissionState === "SUBMITTED"}
                disabled={!!request?.days.length}
                onChange={e => record([], e.target.checked)}
              />
              已提交本月意願
            </label>
            <label>
              排休日期{" "}
              <input
                type="date"
                min={bounds.min}
                max={bounds.max}
                value={date}
                onChange={e => setDate(e.target.value)}
              />
            </label>
            {valid && (
              <div role="radiogroup" aria-label="當日排休方式">
                <label>
                  <input
                    type="radio"
                    name="leave"
                    checked={day?.kind === "FULL_OFF"}
                    onChange={() => setDay({date, kind: "FULL_OFF", offShiftIds: []})}
                  />
                  全天排休
                </label>
                <label>
                  <input
                    type="radio"
                    name="leave"
                    checked={day?.kind === "PARTIAL_OFF"}
                    disabled={open.length < 2}
                    onChange={() => setDay({date, kind: "PARTIAL_OFF", offShiftIds: []})}
                  />
                  部分排休
                </label>
                {day?.kind === "PARTIAL_OFF" &&
                  open.map(id => (
                    <label key={id}>
                      <input
                        type="checkbox"
                        checked={day.offShiftIds.includes(id)}
                        onChange={e =>
                          setDay({
                            ...day,
                            offShiftIds: e.target.checked
                              ? [...day.offShiftIds, id]
                              : day.offShiftIds.filter(v => v !== id),
                          })
                        }
                      />
                      休 {names([id])}
                    </label>
                  ))}
                <p>
                  {day?.kind === "FULL_OFF"
                    ? "全天休假"
                    : partialTooFew
                      ? "請至少勾選一個排休班別（部分排休須為當日營業班別的真子集）"
                      : partialAllOff
                        ? "已勾選當日全部班別，請改選全天排休或取消部分勾選"
                        : required.length
                          ? "指定上班：" + names(required)
                          : "由系統安排"}
                </p>
                {!!conflict.length && (
                  <p role="alert">
                    {staff.name}（{date}）超出常態時段：{names(conflict)}
                  </p>
                )}
                <button type="button" disabled={!day} onClick={() => setDay()}>
                  清除此日
                </button>
              </div>
            )}
            {date && !valid && (
              <div>
                <p>此日期不在本月營業範圍</p>
                {day && (
                  <button type="button" onClick={() => clearDate(date)}>
                    清除此日
                  </button>
                )}
              </div>
            )}
            {request && request.days.length > 0 && (
              <ul>
                {request.days.map(d => (
                  <li key={d.date}>
                    {d.date}：{d.kind === "FULL_OFF" ? "全天排休" : `部分排休（休 ${names(d.offShiftIds) || "未選"}）`}{" "}
                    <button type="button" aria-label={`清除 ${d.date} 排休`} onClick={() => clearDate(d.date)}>
                      清除
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </fieldset>
    </section>
  );
}
