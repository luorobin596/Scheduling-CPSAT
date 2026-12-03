import {useEffect, useState} from "react";
import {DAYS, FIXED_SHIFT_MINUTES, type Configuration} from "./configuration";
import guideData from "./staffingGuideData.json";

interface GuideRow {
  demandPerShift: number;
  saturdayTotalSlots: number;
  weeklyTargetHours: number;
  theoreticalStaff: number;
  guaranteedMaxStaff: number;
  recommendedStaff: number[];
  note: string;
}

interface ClinicEstimate {
  month: string;
  ftCount: number;
  hardMaxFt: number;
  tightestWeekday: number;
  weeklyTargetHours: number;
  recommendedMin: number;
  recommendedMax: number;
  status: "OVER_LIMIT" | "UNDER_RECOMMENDED" | "OK";
}

function estimateFromConfig(config: Configuration): ClinicEstimate | null {
  const openMap = new Map<number, Set<string>>();
  for (const row of config.calendar.weeklyOpen) {
    if (row.shiftIds.length > 0) openMap.set(row.weekday, new Set(row.shiftIds));
  }
  if (openMap.size === 0 || config.coverage.slots.length === 0) return null;

  const dayMaxSlots = new Map<number, number>();
  let weeklyTargetShifts = 0;

  for (const [wd, openShifts] of openMap.entries()) {
    let totalMax = 0;
    for (const slot of config.coverage.slots) {
      if (slot.weekday !== wd || !openShifts.has(slot.shiftId)) continue;
      totalMax += slot.maximumCount;
      weeklyTargetShifts += slot.targetCount;
    }
    if (totalMax > 0) dayMaxSlots.set(wd, totalMax);
  }
  if (dayMaxSlots.size === 0) return null;

  let tightestWeekday = -1;
  let hardMaxFt = Number.POSITIVE_INFINITY;
  for (const [wd, cap] of dayMaxSlots.entries()) {
    if (cap < hardMaxFt) {
      hardMaxFt = cap;
      tightestWeekday = wd;
    }
  }

  const weeklyTargetHours = Math.round((weeklyTargetShifts * FIXED_SHIFT_MINUTES) / 60);
  const theoretical = weeklyTargetHours / 40;
  const recommendedMin = Math.max(2, Math.floor(theoretical * 0.8));
  const recommendedMax = Math.max(recommendedMin, Math.min(hardMaxFt, Math.ceil(theoretical)));
  const ftCount = config.staff.filter(s => s.employmentType === "FT").length;

  let status: ClinicEstimate["status"] = "OK";
  if (ftCount > hardMaxFt) status = "OVER_LIMIT";
  else if (ftCount < recommendedMin) status = "UNDER_RECOMMENDED";

  return {
    month: config.period.month,
    ftCount,
    hardMaxFt,
    tightestWeekday,
    weeklyTargetHours,
    recommendedMin,
    recommendedMax,
    status,
  };
}

function formatRecommended(list: number[]): string {
  if (list.length === 1) return `${list[0]} 位`;
  return `${list[0]}～${list[list.length - 1]} 位`;
}

function formatMaxLeave(list: number[]): string {
  return list.map(p => `${p} 人最多 ${Math.max(0, p - 2)} 人`).join("；");
}

export function StaffingGuide({
  urlMonth,
  onNavigate,
}: {
  urlMonth?: string | null;
  onNavigate: (to: string) => void;
}) {
  const [estimate, setEstimate] = useState<ClinicEstimate | null>(null);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    let cancelled = false;
    const query = urlMonth ? `?month=${encodeURIComponent(urlMonth)}` : "";
    fetch(`/api/configuration${query}`, {cache: "no-store"})
      .then(res => (res.ok ? res.json() : null))
      .then(body => {
        if (cancelled) return;
        const cfg: Configuration | undefined = body?.data?.configuration;
        setEstimate(cfg ? estimateFromConfig(cfg) : null);
        setLoaded(true);
      })
      .catch(() => {
        if (!cancelled) setLoaded(true);
      });
    return () => {
      cancelled = true;
    };
  }, [urlMonth]);

  const rows: GuideRow[] = guideData.rows;

  return (
    <section aria-label="建議人數對照表">
      <h1>建議正職人數對照表</h1>
      <p>
        本表提供「每班需求人數（N）」與「建議正職員工人數」之對應參考。表內所有建議組合皆已通過自動化兩階段排班驗證，在下方適用前提內保證可排出合法月班表。
      </p>

      <section aria-label="標準診所建議對照表">
        <h2>標準診所對照表（N = 2～6）</h2>
        <table>
          <thead>
            <tr>
              <th>每節需求人數 N</th>
              <th>週六總名額（2N−1）</th>
              <th>每週需求工時</th>
              <th>保證可排人數上限</th>
              <th>建議正職人數（80%～100%）</th>
              <th>單日最大同時全休上限</th>
              <th>說明</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(row => (
              <tr key={row.demandPerShift}>
                <td>{row.demandPerShift} 人</td>
                <td>{row.saturdayTotalSlots} 人次</td>
                <td>{row.weeklyTargetHours} 小時</td>
                <td>{row.guaranteedMaxStaff} 位</td>
                <td>
                  <strong>{formatRecommended(row.recommendedStaff)}</strong>
                </td>
                <td>{formatMaxLeave(row.recommendedStaff)}</td>
                <td>{row.note}</td>
              </tr>
            ))}
          </tbody>
        </table>

        <h3>適用與保證前提</h3>
        <ul>
          {guideData.assumptions.map((text, idx) => (
            <li key={idx}>{text}</li>
          ))}
        </ul>
      </section>

      <section aria-label="依目前診所設定試算">
        <h2>依目前診所設定即時試算</h2>
        {!loaded ? (
          <p>正在讀取目前診所設定…</p>
        ) : !estimate ? (
          <p>
            目前工作空間尚未保存營業與需求設定。請先前往{" "}
            <a
              href="/settings"
              onClick={event => {
                event.preventDefault();
                onNavigate("/settings");
              }}
            >
              排班設定頁
            </a>{" "}
            建立設定後即可自動試算。
          </p>
        ) : (
          <div>
            <ul>
              <li>
                參考月份：<strong>{estimate.month}</strong>
              </li>
              <li>
                目前設定正職人數：<strong>{estimate.ftCount} 位</strong>
              </li>
              <li>
                最緊營業日（{DAYS[estimate.tightestWeekday]}）名額硬上限：<strong>{estimate.hardMaxFt} 位</strong>
              </li>
              <li>
                每週需求總工時：<strong>{estimate.weeklyTargetHours} 小時</strong>（建議正職區間：
                <strong>
                  {estimate.recommendedMin === estimate.recommendedMax
                    ? `${estimate.recommendedMin} 位`
                    : `${estimate.recommendedMin}～${estimate.recommendedMax} 位`}
                </strong>
                ）
              </li>
            </ul>
            {estimate.status === "OVER_LIMIT" && (
              <p role="alert">
                目前正職人數（{estimate.ftCount} 位）已超過最緊營業日（{DAYS[estimate.tightestWeekday]}
                ）總名額上限（{estimate.hardMaxFt} 位）。若該日沒有足夠人員休假或預排休，排班將因名額超額而無法排出，建議調整人數上限或減少正職人數至{" "}
                {estimate.hardMaxFt} 位以下。
              </p>
            )}
            {estimate.status === "UNDER_RECOMMENDED" && (
              <p role="status">
                目前正職人數（{estimate.ftCount} 位）低於建議區間下限（{estimate.recommendedMin}
                位），排班仍可能可行但預期缺班較多，需搭配較多兼職補班並留意避免同日多人休假撞期。
              </p>
            )}
            {estimate.status === "OK" && (
              <p role="status">
                目前正職人數（{estimate.ftCount} 位）落在安全可排與建議範圍內（上限 {estimate.hardMaxFt} 位）。
              </p>
            )}
          </div>
        )}
      </section>
    </section>
  );
}
