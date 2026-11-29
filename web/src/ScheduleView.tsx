import {useEffect, useMemo, useRef, useState} from "react";
import {
  jobStateLabel,
  outcomeLabel,
  type RunSummary,
  type RunView,
} from "./runs";
import {buildScheduleViewModel} from "./scheduleModel";

type RunListEnvelope = {
  data?: {
    items: RunSummary[];
    page: number;
    pageSize: number;
    total: number;
  };
  error?: {code?: string; message?: string};
};

type RunDetailEnvelope = {
  data?: RunView;
  error?: {code?: string; message?: string};
};

type Props = {
  initialRunId: string | null;
  urlMonth: string | null;
  onNavigate: (path: string) => void;
};

const PAGE_SIZE = 20;

function formatCreatedAt(iso: string): string {
  try {
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return iso;
    return dt.toLocaleString("zh-TW", {hour12: false});
  } catch {
    return iso;
  }
}

export function ScheduleView({initialRunId, urlMonth, onNavigate}: Props) {
  const [month, setMonth] = useState(() => urlMonth ?? "");
  const [page, setPage] = useState(1);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(initialRunId);
  const [versions, setVersions] = useState<RunSummary[]>([]);
  const [totalVersions, setTotalVersions] = useState(0);
  const [versionsLoading, setVersionsLoading] = useState(false);
  const [versionsError, setVersionsError] = useState("");
  const [runDetail, setRunDetail] = useState<RunView | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState("");
  const initialRunIdRef = useRef(initialRunId);
  initialRunIdRef.current = initialRunId;

  // Sync URL navigation / Back-Forward changes cleanly
  useEffect(() => {
    setSelectedRunId(initialRunId);
    if (urlMonth !== null) {
      setMonth(prev => {
        if (prev !== urlMonth) setPage(1);
        return urlMonth;
      });
    } else if (!initialRunId) {
      setMonth("");
      setPage(1);
    }
  }, [initialRunId, urlMonth]);

  // Fetch version list whenever month or page changes (never re-fetch just for clicking a version in same month!)
  useEffect(() => {
    if (!month) {
      setVersions([]);
      setTotalVersions(0);
      setVersionsError("");
      setVersionsLoading(false);
      return;
    }
    const abort = new AbortController();
    setVersionsLoading(true);
    setVersionsError("");

    fetch(`/api/runs?month=${encodeURIComponent(month)}&page=${page}&pageSize=${PAGE_SIZE}`, {signal: abort.signal})
      .then(async response => {
        let body: RunListEnvelope | null = null;
        try {
          body = (await response.json()) as RunListEnvelope;
        } catch {
          body = null;
        }
        if (abort.signal.aborted) return;
        if (!response.ok || !body?.data) {
          setVersions([]);
          setTotalVersions(0);
          setVersionsError(body?.error?.message ?? "無法載入此月份的排班版本列表");
          return;
        }
        const items = body.data.items;
        setVersions(items);
        setTotalVersions(body.data.total);
        setVersionsError("");

        // Auto-select a version ONLY when no explicit URL runId is being preserved and nothing is selected
        setSelectedRunId(prev => {
          if (prev && prev === initialRunIdRef.current) return prev;
          if (prev && items.some(item => item.runId === prev)) return prev;
          const preferred = items.find(item => item.hasFinalSolution) ?? items[0] ?? null;
          return preferred ? preferred.runId : prev;
        });
      })
      .catch(() => {
        if (!abort.signal.aborted) {
          setVersionsError("載入版本列表失敗，請重試");
        }
      })
      .finally(() => {
        if (!abort.signal.aborted) {
          setVersionsLoading(false);
        }
      });

    return () => abort.abort();
  }, [month, page]);

  // Fetch selected run detail (always from that runId's immutable snapshot!)
  useEffect(() => {
    if (!selectedRunId) {
      setRunDetail(null);
      setDetailError("");
      setDetailLoading(false);
      return;
    }
    const abort = new AbortController();
    setDetailLoading(true);
    setDetailError("");

    fetch(`/api/runs/${encodeURIComponent(selectedRunId)}`, {signal: abort.signal})
      .then(async response => {
        let body: RunDetailEnvelope | null = null;
        try {
          body = (await response.json()) as RunDetailEnvelope;
        } catch {
          body = null;
        }
        if (abort.signal.aborted) return;
        if (!response.ok || !body?.data) {
          setRunDetail(null);
          setDetailError(
            response.status === 404
              ? `找不到此排班版本（${selectedRunId}）`
              : body?.error?.message ?? "讀取排班版本失敗",
          );
          return;
        }
        const detail = body.data;
        setRunDetail(detail);
        setDetailError("");
        setMonth(prev => (prev !== detail.month ? detail.month : prev));
      })
      .catch(() => {
        if (!abort.signal.aborted) {
          setRunDetail(null);
          setDetailError("讀取排班版本時連線失敗，請重試");
        }
      })
      .finally(() => {
        if (!abort.signal.aborted) {
          setDetailLoading(false);
        }
      });

    return () => abort.abort();
  }, [selectedRunId]);

  // Strictly gate detail display against selectedRunId so stale cross-version snapshots never flash!
  const activeDetail = runDetail && runDetail.runId === selectedRunId ? runDetail : null;
  const model = useMemo(() => (activeDetail ? buildScheduleViewModel(activeDetail) : null), [activeDetail]);
  const totalPages = Math.max(1, Math.ceil(totalVersions / PAGE_SIZE));

  function handleMonthChange(nextMonth: string) {
    setMonth(nextMonth);
    setPage(1);
    setSelectedRunId(null);
    setRunDetail(null);
    const target = nextMonth ? `/schedules?month=${encodeURIComponent(nextMonth)}` : "/schedules";
    onNavigate(target);
  }

  function handleSelectVersion(runId: string, runMonth: string) {
    setSelectedRunId(runId);
    onNavigate(`/schedules/${encodeURIComponent(runId)}?month=${encodeURIComponent(runMonth)}`);
  }

  return (
    <section className="schedule-page" aria-label="歷次月班表檢視">
      <h1>歷次月班表</h1>

      <div className="schedule-toolbar">
        <label>
          查詢月份{" "}
          <input
            type="month"
            value={month}
            onChange={event => handleMonthChange(event.target.value)}
          />
        </label>
        {month && (
          <a
            href={`/settings?month=${encodeURIComponent(month)}`}
            onClick={event => {
              event.preventDefault();
              onNavigate(`/settings?month=${encodeURIComponent(month)}`);
            }}
          >
            前往 {month} 排班設定
          </a>
        )}
      </div>

      {versionsError && (
        <p role="alert" className="error-summary">
          {versionsError}
        </p>
      )}

      {month && (
        <section className="version-picker" aria-label="同月排班版本">
          <h2>
            {month} 排班版本列表（共 {totalVersions} 筆）
          </h2>
          {versionsLoading && <p role="status">正在載入版本列表…</p>}
          {!versionsLoading && versions.length === 0 && !versionsError && (
            <p>此月份尚無排班工作紀錄。</p>
          )}
          {versions.length > 0 && (
            <ul className="version-list">
              {versions.map((item, idx) => {
                const versionNumber = Math.max(1, totalVersions - ((page - 1) * PAGE_SIZE + idx));
                const isSelected = item.runId === selectedRunId;
                return (
                  <li key={item.runId}>
                    <button
                      type="button"
                      className={isSelected ? "version-btn version-btn-active" : "version-btn"}
                      aria-pressed={isSelected}
                      data-run-id={item.runId}
                      onClick={() => handleSelectVersion(item.runId, item.month)}
                    >
                      <strong>第 {versionNumber} 版</strong>（{item.runId.slice(0, 8)}） ·{" "}
                      {item.hasFinalSolution ? "已發布班表" : jobStateLabel(item.jobState)} ·{" "}
                      {outcomeLabel(item.outcome, item.solverInfo?.status)} ·{" "}
                      <span className="version-time">{formatCreatedAt(item.createdAt)}</span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
          {totalVersions > PAGE_SIZE && (
            <nav className="action-bar" aria-label="版本分頁">
              <button type="button" disabled={page <= 1 || versionsLoading} onClick={() => setPage(p => Math.max(1, p - 1))}>
                上一頁
              </button>
              <span>
                第 {page} / {totalPages} 頁
              </span>
              <button
                type="button"
                disabled={page >= totalPages || versionsLoading}
                onClick={() => setPage(p => Math.min(totalPages, p + 1))}
              >
                下一頁
              </button>
            </nav>
          )}
        </section>
      )}

      {detailLoading && !activeDetail && <p role="status">正在載入選定版本班表…</p>}
      {detailError && (
        <p role="alert" className="error-summary">
          {detailError}
        </p>
      )}

      {activeDetail && !activeDetail.hasFinalSolution && (
        <section className="run-card" aria-label="未發布版本狀態">
          <h2>
            {activeDetail.month} — 版本 {activeDetail.runId.slice(0, 8)}（尚無已發布最終班表）
          </h2>
          <p role="status" className="run-headline">
            工作狀態：<strong>{jobStateLabel(activeDetail.jobState)}</strong> · 求解結果：
            <strong>{outcomeLabel(activeDetail.outcome, activeDetail.solverInfo?.status)}</strong>
          </p>
          <p>
            停止原因：{activeDetail.stopReason ?? "—"} · 設定版本：{activeDetail.configurationId}
          </p>
          {activeDetail.hasNormalCheckpoint && (
            <p className="warning-banner">
              此版本僅保留正常班檢查點供診斷，尚未通過最終驗證發布，無法作為正式月班表。
            </p>
          )}
          {activeDetail.error && (
            <div role="alert" className="error-summary">
              <strong>錯誤（{activeDetail.error.code ?? "ERROR"}）</strong>：{activeDetail.error.message}
            </div>
          )}
          {activeDetail.diagnostics.length > 0 && (
            <ul>
              {activeDetail.diagnostics.map((d, i) => (
                <li key={i}>{[d.code, d.ruleId, d.date, d.message].filter(Boolean).join(" · ")}</li>
              ))}
            </ul>
          )}
          <p>
            <a
              href={`/runs/${encodeURIComponent(activeDetail.runId)}`}
              onClick={event => {
                event.preventDefault();
                onNavigate(`/runs/${encodeURIComponent(activeDetail.runId)}`);
              }}
            >
              前往工作進度頁查看詳情
            </a>
          </p>
        </section>
      )}

      {activeDetail && model && (
        <section className="schedule-result" aria-label={`${model.month} 月班表結果`}>
          <div className="schedule-header-card">
            <h2>{model.month} 月班表</h2>
            <p className="schedule-meta">
              版本：<code>{activeDetail.runId}</code> · 設定版本：<code>{activeDetail.configurationId}</code> ·{" "}
              {outcomeLabel(activeDetail.outcome, activeDetail.solverInfo?.status)}（已證明前綴{" "}
              {activeDetail.provenPrefixLength} / 19） · 日期範圍：{model.firstDate} 至 {model.lastDate}（共{" "}
              {model.rows.length} 天）
            </p>
            <p className="readonly-notice">
              第一版班表為唯讀檢視，兼職欄保留空白並於下方列出待兼職補足名額，不提供人工改班或覆寫。
            </p>
            <div className="schedule-legend" aria-label="圖例說明">
              <span className="legend-item">
                <span className="legend-swatch" aria-hidden="true" style={{backgroundColor: model.sourceTints.personal}} />
                個人意願（淺藍）
              </span>
              {model.sourceTints.extra === model.sourceTints.systemRest ? (
                <span className="legend-item">
                  <span className="legend-swatch" aria-hidden="true" style={{backgroundColor: model.sourceTints.systemRest}} />
                  系統預排休／回補（淺綠）
                </span>
              ) : (
                <>
                  <span className="legend-item">
                    <span className="legend-swatch" aria-hidden="true" style={{backgroundColor: model.sourceTints.systemRest}} />
                    系統預排休
                  </span>
                  <span className="legend-item">
                    <span className="legend-swatch" aria-hidden="true" style={{backgroundColor: model.sourceTints.extra}} />
                    系統回補
                  </span>
                </>
              )}
              <span className="legend-item">
                <span className="legend-swatch" aria-hidden="true" style={{backgroundColor: model.sourceTints.roleClosure}} />
                職務停開（淺紅）
              </span>
              <span className="legend-item">
                <span className="legend-swatch" aria-hidden="true" style={{backgroundColor: model.sourceTints.clinicClosure}} />
                週日／休診（灰底）
              </span>
              <span className="legend-item">
                <strong>班別字色：預設黑色</strong>
                {model.coloredRoles.length > 0 && (
                  <>
                    {" "}（區分職務：
                    {model.coloredRoles.map((role, i) => (
                      <span key={role.roleId}>
                        {i > 0 ? "、" : ""}
                        <strong style={{color: role.color}}>{role.name}</strong>
                      </span>
                    ))}
                    ）
                  </>
                )}
              </span>
            </div>
          </div>

          <div
            className="schedule-table-wrap"
            role="region"
            aria-label={`${model.month} 月班表捲動區`}
            tabIndex={0}
          >
            <table className="schedule-table">
              <thead>
                <tr className="schedule-group-row">
                  <th colSpan={2} className="sticky-corner" scope="colgroup">
                    {model.month}
                  </th>
                  {model.ftStaff.length > 0 && (
                    <th colSpan={model.ftStaff.length} scope="colgroup" className="group-ft">
                      正職（FT）
                    </th>
                  )}
                  {model.ptStaff.length > 0 && (
                    <th colSpan={model.ptStaff.length} scope="colgroup" className="group-pt group-divider">
                      兼職（PT，唯讀）
                    </th>
                  )}
                </tr>
                <tr className="schedule-staff-row">
                  <th scope="col" className="sticky-col-date sticky-corner-sub">
                    日期
                  </th>
                  <th scope="col" className="sticky-col-weekday sticky-corner-sub">
                    星期
                  </th>
                  {model.ftStaff.map(person => (
                    <th
                      key={person.staffId}
                      scope="col"
                      className="staff-col-header"
                      data-staff-id={person.staffId}
                      data-employment="FT"
                    >
                      {person.employeeNumber !== null ? `#${person.employeeNumber} ` : ""}
                      {person.name}
                    </th>
                  ))}
                  {model.ptStaff.map((person, ptIdx) => (
                    <th
                      key={person.staffId}
                      scope="col"
                      className={
                        ptIdx === 0
                          ? "staff-col-header pt-col-header group-divider"
                          : "staff-col-header pt-col-header"
                      }
                      data-staff-id={person.staffId}
                      data-employment="PT"
                    >
                      {person.employeeNumber !== null ? `#${person.employeeNumber} ` : ""}
                      {person.name}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {model.rows.map(row => {
                  const rowClasses = [
                    row.isSunday ? "row-sunday" : "",
                    row.isClosed ? "row-closed" : "",
                  ]
                    .filter(Boolean)
                    .join(" ");
                  const stickyClosedStyle = row.isClosed
                    ? {backgroundColor: model.sourceTints.clinicClosure}
                    : undefined;
                  return (
                    <tr key={row.date} data-date={row.date} className={rowClasses || undefined}>
                      <th scope="row" className="sticky-col-date" style={stickyClosedStyle}>
                        {row.shortDate}
                      </th>
                      <td className="sticky-col-weekday" style={stickyClosedStyle}>
                        {row.weekdayLabel}
                      </td>
                      {row.cells.map((cell, idx) => {
                        const isFirstPt = model.ptStaff.length > 0 && idx === model.ftStaff.length;
                        const cellClasses = [
                          "schedule-cell",
                          isFirstPt ? "group-divider" : "",
                          cell.sourceKind === "pt-readonly" ? "pt-cell" : "",
                        ]
                          .filter(Boolean)
                          .join(" ");
                        const textSummary = cell.tokens.map(t => t.text).join("") || "空白";
                        return (
                          <td
                            key={cell.staffId}
                            className={cellClasses}
                            data-date={cell.date}
                            data-staff-id={cell.staffId}
                            data-source={cell.sourceKind}
                            title={cell.title}
                            aria-label={`${textSummary}：${cell.title}`}
                            style={cell.backgroundColor ? {backgroundColor: cell.backgroundColor} : undefined}
                          >
                            {cell.tokens.map((token, tIdx) => (
                              <span
                                key={tIdx}
                                className={`shift-token token-${token.kind}`}
                                style={token.color ? {color: token.color} : undefined}
                                title={token.detail}
                              >
                                {token.text}
                              </span>
                            ))}
                          </td>
                        );
                      })}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <section className="shortfalls-section" aria-label="剩餘名額">
            <h3>待兼職補足剩餘名額（共 {model.shortfalls.length} 筆）</h3>
            {model.shortfalls.length === 0 ? (
              <p>本月所有營業時段皆已滿足目標人數，無剩餘缺額。</p>
            ) : (
              <div className="matrix-wrap">
                <table>
                  <thead>
                    <tr>
                      <th scope="col">日期</th>
                      <th scope="col">星期</th>
                      <th scope="col">班別</th>
                      <th scope="col">職務／計數模式</th>
                      <th scope="col">目標人數</th>
                      <th scope="col">已排正職</th>
                      <th scope="col">剩餘缺額</th>
                      <th scope="col">備註</th>
                    </tr>
                  </thead>
                  <tbody>
                    {model.shortfalls.map((sf, i) => (
                      <tr key={`${sf.date}-${sf.shiftLabel}-${sf.roleLabel}-${i}`}>
                        <td>{sf.date}</td>
                        <td>{sf.weekdayLabel}</td>
                        <td>{sf.shiftLabel}</td>
                        <td>{sf.roleLabel}</td>
                        <td>{sf.targetCount}</td>
                        <td>{sf.assignedCount}</td>
                        <td>
                          <strong>{sf.shortfall}</strong>
                        </td>
                        <td>{sf.closedRoleNames.length > 0 ? `停開職務：${sf.closedRoleNames.join("、")}` : "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {model.weeklyStats.length > 0 && (
            <section className="weekly-stats-section" aria-label="完整週班型統計">
              <h3>完整週班型統計（正常快照口徑）</h3>
              <p className="schedule-meta">
                週班型目標與實際值依完整週邊界計算
                {model.virtualBoundaryDayCount > 0
                  ? `（本版含 ${model.virtualBoundaryDayCount} 天月外邊界補齊日用於週指標計算，不列為當月出勤列）。`
                  : "。"}
              </p>
              <div className="matrix-wrap">
                <table>
                  <thead>
                    <tr>
                      <th scope="col">正職員工</th>
                      {model.weekNumbers.map(wn => (
                        <th key={wn} scope="col">
                          第 {wn} 週（晚／AC／早／單節）
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {model.weeklyStats.map(stat => (
                      <tr key={stat.staffId}>
                        <th scope="row">{stat.staffLabel}</th>
                        {stat.weeks.map(w => (
                          <td key={w.weekNumber}>
                            晚 {w.lateActual}/{w.lateTarget} · AC {w.acActual}/{w.acTarget} · 早{" "}
                            {w.earlyActual}/{w.earlyTarget} · 單 {w.weeklySingles}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </section>
      )}
    </section>
  );
}
