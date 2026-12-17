import {useState} from "react";
import type {Configuration, LeaveDay} from "./configuration";
import {LeaveCalendar, monthBounds} from "./LeaveCalendar";

type Props = {
  config: Configuration;
  change: (next: Configuration) => void;
  onSave?: () => void;
  saveMessage?: string;
  monthHasSavedRecord?: boolean;
  isAuthenticated?: boolean;
};

export function MonthlyRequests({
  config,
  change,
  onSave,
  saveMessage,
  monthHasSavedRecord,
  isAuthenticated = false,
}: Props) {
  const [person, setPerson] = useState("");
  const [closure, setClosure] = useState("");
  const bounds = monthBounds(config.period.month);
  const staff = config.staff.find(s => s.staffId === person);
  const request = config.requests.find(r => r.staffId === person);
  const closedDateConflicts = config.requests.flatMap(r => {
    const member = config.staff.find(s => s.staffId === r.staffId)?.name ?? r.staffId;
    return r.days
      .filter(d => config.period.closedDates.includes(d.date))
      .map(d => `${member}（${d.date}）`);
  });

  function record(days: LeaveDay[], submitted: boolean) {
    change({
      ...config,
      requests: [
        ...config.requests.filter(r => r.staffId !== person),
        {staffId: person, submissionState: submitted ? "SUBMITTED" : "NOT_SUBMITTED", days},
      ],
    });
  }

  function setDay(date: string, value?: LeaveDay) {
    const remaining = request?.days.filter(d => d.date !== date) ?? [];
    const nextDays = value ? [...remaining, value].sort((a, b) => a.date.localeCompare(b.date)) : remaining;
    record(nextDays, true);
  }

  const ftStaff = config.staff.filter(s => s.employmentType === "FT");

  return (
    <section>
      <h2>當月排休</h2>
      {isAuthenticated && (
        <p className="fixed-empty-hint">
          {monthHasSavedRecord
            ? "已載入本月已儲存的當月排休（可直接編輯，按下「開始排班」時將自動覆寫變更）。"
            : "本月尚未有已儲存的排休紀錄，預設為空白；填寫後按下「開始排班」即自動儲存並套用排班。"}
        </p>
      )}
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
            <LeaveCalendar key={person} config={config} staff={staff} days={request?.days ?? []}
              onDayChange={setDay} />
            {onSave && (
              <div className="action-bar">
                <button type="button" onClick={onSave}>儲存排休</button>
                <small>直接覆寫本月排休設定；按下「開始排班」時也會自動儲存。</small>
              </div>
            )}
          </>
        )}
        {saveMessage !== undefined && <p role="status">{saveMessage}</p>}
      </fieldset>
    </section>
  );
}
