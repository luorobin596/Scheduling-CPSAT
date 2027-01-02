import {guestRuns, guestStorageFull} from "./guestStorage";
import {useEffect, useMemo, useRef, useState} from "react";
import {notifyIfUnauthorized, useAuth} from "./auth";
import {ReportDeliveryPanel} from "./ReportDeliveryPanel";
import {
  artifactStateLabel,
  jobStateLabel,
  outcomeLabel,
  parseRetryAfterMs,
  type ReportSummary,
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

type ReportEnvelope = {
  data?: ReportSummary;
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
  const {status: authStatus, guestSyncMode, emailDeliveryEnabled, requestHeaders} = useAuth();
  const isAuthenticated = authStatus === "authenticated";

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
  const [reportBusy, setReportBusy] = useState(false);
  const [reportError, setReportError] = useState("");
  const initialRunIdRef = useRef(initialRunId);
  initialRunIdRef.current = initialRunId;
  const selectedRunIdRef = useRef<string | null>(selectedRunId);
  selectedRunIdRef.current = selectedRunId;
  const actionAbortRef = useRef<AbortController | null>(null);
  const autoRequestedRunsRef = useRef<Set<string>>(new Set());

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

  // Abort any in-flight report action and reset transient error when switching versions or unmounting
  useEffect(() => {
    actionAbortRef.current?.abort();
    actionAbortRef.current = null;
    setReportError("");
    setReportBusy(false);
    return () => {
      actionAbortRef.current?.abort();
      actionAbortRef.current = null;
    };
  }, [selectedRunId]);

  // Fetch version list whenever month or page changes (never re-fetch just for clicking a version in same month!)
  useEffect(() => {
    if (authStatus === "loading") return;
    if (!month) {
      setVersions([]);
      setTotalVersions(0);
      setVersionsError("");
      setVersionsLoading(false);
      return;
    }
    const abort = new AbortController();
    if (!isAuthenticated && guestSyncMode) {
      const items = guestRuns().map(row => row.runView).filter(run => run.month === month);
      setVersions(items);
      setTotalVersions(items.length);
      setVersionsLoading(false);
      setSelectedRunId(prev => prev ?? items[0]?.runId ?? null);
      return;
    }
    setVersionsLoading(true);
    setVersionsError("");

    fetch(`/api/runs?month=${encodeURIComponent(month)}&page=${page}&pageSize=${PAGE_SIZE}`, {
      headers: requestHeaders(),
      signal: abort.signal,
    })
      .then(async response => {
        if (notifyIfUnauthorized(response)) return;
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
  }, [authStatus, guestSyncMode, month, page, requestHeaders]);

  // Fetch selected run detail (always from that runId's immutable snapshot!)
  useEffect(() => {
    if (authStatus === "loading") return;
    if (!selectedRunId) {
      setRunDetail(null);
      setDetailError("");
      setDetailLoading(false);
      return;
    }
    const abort = new AbortController();
    if (!isAuthenticated && guestSyncMode) {
      const local = guestRuns().find(row => row.runView.runId === selectedRunId);
      setRunDetail(local?.runView ?? null);
      setDetailError(local ? "" : "此分頁已無該訪客班表，請重新排班");
      if (local) setMonth(local.runView.month);
      setDetailLoading(false);
      return;
    }
    setDetailLoading(true);
    setDetailError("");

    fetch(`/api/runs/${encodeURIComponent(selectedRunId)}`, {
      headers: requestHeaders(),
      signal: abort.signal,
    })
      .then(async response => {
        if (notifyIfUnauthorized(response)) return;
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
  }, [authStatus, guestSyncMode, requestHeaders, selectedRunId]);

  // Strictly gate detail display against selectedRunId so stale cross-version snapshots never flash!
  const activeDetail = runDetail && runDetail.runId === selectedRunId ? runDetail : null;
  const model = useMemo(
    () => (activeDetail ? buildScheduleViewModel(activeDetail) : null),
    [activeDetail?.runId, activeDetail?.hasFinalSolution, activeDetail?.solution, activeDetail?.inputSnapshot],
  );
  const totalPages = Math.max(1, Math.ceil(totalVersions / PAGE_SIZE));

  // Detect whether the selected version has a missing report or a post-restart resumable PENDING HTML artifact
  const hasResumablePendingReport = Boolean(
    activeDetail?.hasFinalSolution &&
      activeDetail.report &&
      activeDetail.report.htmlState === "PENDING",
  );

  // Auto-ensure or auto-resume report once for a published version with missing or post-restart PENDING artifacts
  useEffect(() => {
    if (!activeDetail || !activeDetail.hasFinalSolution) {
      return;
    }
    if (activeDetail.report !== null && !hasResumablePendingReport) {
      return;
    }
    const targetRunId = activeDetail.runId;
    if (autoRequestedRunsRef.current.has(targetRunId)) {
      return;
    }
    autoRequestedRunsRef.current.add(targetRunId);
    const abort = new AbortController();
    setReportBusy(true);
    setReportError("");

    fetch(`/api/runs/${encodeURIComponent(targetRunId)}/report`, {
      method: "POST",
      headers: requestHeaders(),
      signal: abort.signal,
    })
      .then(async response => {
        if (notifyIfUnauthorized(response)) return;
        let body: ReportEnvelope | null = null;
        try {
          body = (await response.json()) as ReportEnvelope;
        } catch {
          body = null;
        }
        if (abort.signal.aborted || selectedRunIdRef.current !== targetRunId) return;
        if (!response.ok || !body?.data) {
          setReportError(body?.error?.message ?? "建立本版報告失敗，請手動重試");
          return;
        }
        const report = body.data;
        setRunDetail(prev => (prev && prev.runId === targetRunId ? {...prev, report} : prev));
      })
      .catch(() => {
        if (!abort.signal.aborted && selectedRunIdRef.current === targetRunId) {
          setReportError("建立本版報告時連線失敗，請手動重試");
        }
      })
      .finally(() => {
        if (!abort.signal.aborted && selectedRunIdRef.current === targetRunId) {
          setReportBusy(false);
        }
      });

    return () => abort.abort();
  }, [activeDetail?.runId, activeDetail?.hasFinalSolution, activeDetail?.report, hasResumablePendingReport, requestHeaders]);

  // Poll selected version's report state ONLY while actively BUILDING (never loop forever on FAILED HTML or idle PENDING)
  const reportInProgress = Boolean(
    activeDetail?.hasFinalSolution &&
      activeDetail.report &&
      activeDetail.report.htmlState === "BUILDING",
  );

  useEffect(() => {
    if (!reportInProgress || !activeDetail) {
      return;
    }
    const targetRunId = activeDetail.runId;
    let active = true;
    let timer: number | undefined;
    let currentAbort: AbortController | null = null;

    const scheduleNext = (delayMs = 1500) => {
      if (!active) return;
      timer = window.setTimeout(() => {
        if (!active) return;
        currentAbort = new AbortController();
        fetch(`/api/runs/${encodeURIComponent(targetRunId)}`, {
          headers: requestHeaders(),
          signal: currentAbort.signal,
        })
          .then(async response => {
            if (!active) return;
            if (notifyIfUnauthorized(response)) return;
            if (response.status === 404) return;
            if (response.status === 429 || response.status === 503) {
              scheduleNext(parseRetryAfterMs(response, 2000));
              return;
            }
            if (!response.ok) {
              scheduleNext(2000);
              return;
            }
            let body: RunDetailEnvelope | null = null;
            try {
              body = (await response.json()) as RunDetailEnvelope;
            } catch {
              body = null;
            }
            if (!active || !body?.data) {
              if (active) scheduleNext();
              return;
            }
            const nextReport = body.data.report;
            setRunDetail(prev => (prev && prev.runId === targetRunId ? {...prev, report: nextReport} : prev));
            const stillRunning = Boolean(nextReport && nextReport.htmlState === "BUILDING");
            if (stillRunning) {
              scheduleNext();
            }
          })
          .catch(() => {
            if (active) {
              scheduleNext(2000);
            }
          });
      }, delayMs);
    };

    scheduleNext();

    return () => {
      active = false;
      if (timer !== undefined) window.clearTimeout(timer);
      currentAbort?.abort();
    };
  }, [reportInProgress, activeDetail?.runId, requestHeaders]);

  async function handleCreateReport() {
    if (!activeDetail) return;
    const targetRunId = activeDetail.runId;
    actionAbortRef.current?.abort();
    const abort = new AbortController();
    actionAbortRef.current = abort;
    setReportBusy(true);
    setReportError("");
    try {
      const response = await fetch(`/api/runs/${encodeURIComponent(targetRunId)}/report`, {
        method: "POST",
        headers: requestHeaders(),
        signal: abort.signal,
      });
      if (notifyIfUnauthorized(response)) return;
      const body = (await response.json().catch(() => null)) as ReportEnvelope | null;
      if (abort.signal.aborted || selectedRunIdRef.current !== targetRunId) return;
      if (!response.ok || !body?.data) {
        if (response.status === 429 || response.status === 503) {
          const waitSec = Math.ceil(parseRetryAfterMs(response, 2000) / 1000);
          setReportError(`${body?.error?.message ?? "操作過於頻繁或服務忙碌"}（建議 ${waitSec} 秒後再試）`);
        } else {
          setReportError(body?.error?.message ?? "建立本版報告失敗，請重試");
        }
        return;
      }
      const report = body.data;
      setRunDetail(prev => (prev && prev.runId === targetRunId ? {...prev, report} : prev));
    } catch {
      if (!abort.signal.aborted && selectedRunIdRef.current === targetRunId) {
        setReportError("建立本版報告時連線失敗，請重試");
      }
    } finally {
      if (!abort.signal.aborted && selectedRunIdRef.current === targetRunId) {
        setReportBusy(false);
      }
    }
  }

  async function handleRetryReport() {
    if (!activeDetail?.report) return;
    const targetRunId = activeDetail.runId;
    const targetReportId = activeDetail.report.reportId;
    actionAbortRef.current?.abort();
    const abort = new AbortController();
    actionAbortRef.current = abort;
    setReportBusy(true);
    setReportError("");
    try {
      const response = await fetch(`/api/reports/${encodeURIComponent(targetReportId)}/retry`, {
        method: "POST",
        headers: requestHeaders(),
        signal: abort.signal,
      });
      if (notifyIfUnauthorized(response)) return;
      const body = (await response.json().catch(() => null)) as ReportEnvelope | null;
      if (abort.signal.aborted || selectedRunIdRef.current !== targetRunId) return;
      if (!response.ok || !body?.data) {
        if (response.status === 429 || response.status === 503) {
          const waitSec = Math.ceil(parseRetryAfterMs(response, 2000) / 1000);
          setReportError(`${body?.error?.message ?? "操作過於頻繁或服務忙碌"}（建議 ${waitSec} 秒後再試）`);
        } else {
          setReportError(body?.error?.message ?? "重試產生本版報告失敗，請稍後再試");
        }
        return;
      }
      const report = body.data;
      setRunDetail(prev => (prev && prev.runId === targetRunId ? {...prev, report} : prev));
    } catch {
      if (!abort.signal.aborted && selectedRunIdRef.current === targetRunId) {
        setReportError("重試產生本版報告時連線失敗，請稍後再試");
      }
    } finally {
      if (!abort.signal.aborted && selectedRunIdRef.current === targetRunId) {
        setReportBusy(false);
      }
    }
  }

  async function openGuestReport(htmlUrl: string, autoPrint: boolean) {
    setReportError("");
    // Open synchronously on click to preserve Safari/iOS user gesture against popup blockers.
    const win = window.open("", "_blank");
    if (!win) {
      setReportError("瀏覽器封鎖了彈出視窗，請允許本網站開啟新分頁後再試");
      return;
    }
    try {
      const local = guestSyncMode && guestRuns().find(row => row.runView.runId === selectedRunId);
      if (local && local.reportHtml) {
        const parsed = new DOMParser().parseFromString(local.reportHtml, "text/html");
        parsed.querySelectorAll("script").forEach(node => node.remove());
        const blob = new Blob(["<!DOCTYPE html>", parsed.documentElement.outerHTML], {type: "text/html;charset=utf-8"});
        const url = URL.createObjectURL(blob);
        win.opener = null;
        win.location.replace(url);
        const timer = window.setInterval(() => {
          if (win.closed) return window.clearInterval(timer);
          if (win.location.href !== url || win.document.readyState !== "complete") return;
          window.clearInterval(timer);
          win.document.getElementById("print-report-btn")?.addEventListener("click", () => win.print());
          if (autoPrint) win.print();
        }, 50);
        window.setTimeout(() => {
          window.clearInterval(timer);
          URL.revokeObjectURL(url);
        }, 60000);
        return;
      }
      const response = await fetch(htmlUrl, {headers: requestHeaders()});
      if (notifyIfUnauthorized(response)) {
        win.close();
        return;
      }
      if (!response.ok) {
        win.close();
        setReportError("無法讀取訪客暫存網頁報告，請確認頁面未重新開啟或工作階段尚未逾時");
        return;
      }
      const html = await response.text();
      const parsed = new DOMParser().parseFromString(html, "text/html");
      // Remove inline <script> elements because the popup inherits main-site CSP (script-src 'self').
      for (const scriptEl of Array.from(parsed.querySelectorAll("script"))) {
        scriptEl.remove();
      }
      // Remove meta CSP so the popup cleanly inherits the main-site CSP without redundant meta warnings.
      for (const metaEl of Array.from(parsed.querySelectorAll('meta[http-equiv="Content-Security-Policy" i]'))) {
        metaEl.remove();
      }
      win.document.open();
      win.document.write(`<!DOCTYPE html>${parsed.documentElement.outerHTML}`);
      win.document.close();

      const btn = win.document.getElementById("print-report-btn");
      if (btn) {
        btn.addEventListener("click", () => {
          try {
            win.print();
          } catch {
            // Ignore print cancellation
          }
        });
      }
      if (autoPrint) {
        try {
          win.print();
        } catch {
          // Ignore print cancellation
        }
      }
    } catch {
      try {
        win.close();
      } catch {
        // Ignore if popup already closed
      }
      setReportError("讀取訪客網頁報告時連線失敗，請重試");
    }
  }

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

  const runProgressHref = activeDetail ? `/runs/${encodeURIComponent(activeDetail.runId)}` : null;

  return (
    <section className="schedule-page" aria-label="歷次月班表檢視">
      <h1>歷次月班表</h1>
      {!isAuthenticated && guestStorageFull() && <p role="alert">分頁空間不足，班表僅保留在記憶體中，請先列印另存。</p>}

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
          {runProgressHref && (
            <p>
              <a
                href={runProgressHref}
                onClick={event => {
                  event.preventDefault();
                  onNavigate(runProgressHref);
                }}
              >
                前往工作進度頁查看詳情
              </a>
            </p>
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
            停止原因：{activeDetail.stopReason ?? "—"} · 設定快照：
            {activeDetail.configurationId ?? activeDetail.inputHash.slice(0, 12)}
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
        </section>
      )}

      {activeDetail && model && (
        <section className="schedule-result" aria-label={`${model.month} 月班表結果`}>
          <div className="schedule-header-card">
            <h2>{model.month} 月班表</h2>
            <p className="schedule-meta">
              版本：<code>{activeDetail.runId}</code> · 設定快照：
              <code>{activeDetail.configurationId ?? activeDetail.inputHash.slice(0, 12)}</code> ·{" "}
              {outcomeLabel(activeDetail.outcome, activeDetail.solverInfo?.status)}（已證明前綴{" "}
              {activeDetail.provenPrefixLength} / {activeDetail.inputSnapshot?.modelVersion === "comfort-cpsat-v3" ? 17 : 19}） · 日期範圍：{model.firstDate} 至 {model.lastDate}（共{" "}
              {model.rows.length} 天）
            </p>
            {activeDetail.solverInfo?.backfill && (
              <p className="schedule-meta">
                回補最佳化 · {({
                  OPTIMAL: "已在正常班與個人保障條件下證明最優",
                  PARTIAL: "未完成全部證明，保留可行結果",
                  SKIPPED: "未進入聯合回補，採用快速回補",
                  NOT_APPLICABLE: "本月無系統預排休",
                } as Record<string, string>)[activeDetail.solverInfo.backfill.status]}
              </p>
            )}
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

          <section className="report-panel" aria-label="本版報告與列印">
            <h3>本版報告與列印</h3>
            {activeDetail.report ? (
              <>
                <p className="schedule-meta">
                  對應結果：<code>{activeDetail.report.resultId.slice(0, 8)}</code> · 範本版本：
                  <code>{activeDetail.report.templateVersion}</code>
                </p>
                <div className="report-status-row" role="status">
                  <span>
                    網頁報告：{" "}
                    <span className={`report-badge report-badge-${activeDetail.report.htmlState}`}>
                      {artifactStateLabel(activeDetail.report.htmlState)}
                    </span>
                  </span>
                </div>
                {activeDetail.report.htmlState === "FAILED" && (
                  <div role="alert" className="error-summary">
                    <strong>本版網頁報告產生失敗</strong>：
                    {activeDetail.report.error?.html?.message ?? "網頁報告產生失敗"}
                    。可從本版凍結快照直接重試，不會重新排班。
                  </div>
                )}
                <div className="action-bar">
                  {activeDetail.report.htmlState === "READY" &&
                    (isAuthenticated ? (
                      <>
                        <a
                          className="btn-link"
                          href={activeDetail.report.htmlUrl}
                          target="_blank"
                          rel="noopener noreferrer"
                        >
                          開啟本版網頁報告
                        </a>
                        <a
                          className="btn-link"
                          href={activeDetail.report.printUrl ?? `${activeDetail.report.htmlUrl}?print=1`}
                          target="_blank"
                          rel="noopener noreferrer"
                        >
                          列印／另存 PDF
                        </a>
                      </>
                    ) : (
                      <>
                        <button
                          type="button"
                          className="btn-link"
                          onClick={() => void openGuestReport(activeDetail.report!.htmlUrl, false)}
                        >
                          開啟本版網頁報告
                        </button>
                        <button
                          type="button"
                          className="btn-link"
                          onClick={() => void openGuestReport(activeDetail.report!.htmlUrl, true)}
                        >
                          列印／另存 PDF
                        </button>
                      </>
                    ))}
                  {activeDetail.report.htmlState === "FAILED" && (
                    <button type="button" onClick={handleRetryReport} disabled={reportBusy}>
                      {reportBusy ? "正在重試本版報告…" : "重試產生本版報告"}
                    </button>
                  )}
                  {hasResumablePendingReport && (
                    <button type="button" onClick={handleCreateReport} disabled={reportBusy}>
                      {reportBusy ? "正在繼續產生本版報告…" : "繼續產生本版報告"}
                    </button>
                  )}
                </div>

                {isAuthenticated ? (
                  emailDeliveryEnabled ? (
                    <ReportDeliveryPanel
                      key={activeDetail.report.reportId}
                      report={activeDetail.report}
                      formatCreatedAt={formatCreatedAt}
                    />
                  ) : null
                ) : (
                  <p className="guest-mode-banner" role="note">
                    {emailDeliveryEnabled
                      ? "目前為未登入訪客模式：可完整檢視月班表與網頁報告（含列印／另存 PDF），關閉網頁後資料將清除。登入 Google 帳號後可使用歷史保存與寄送功能。"
                      : "目前為未登入訪客模式：可完整檢視月班表與網頁報告（含列印／另存 PDF），關閉網頁後資料將清除。登入 Google 帳號後可使用歷史保存功能。"}
                  </p>
                )}
              </>
            ) : (
              <div className="action-bar">
                <span role="status">
                  {reportBusy ? "正在從本版凍結快照產生報告…" : "此版本尚未產生報告檔案。"}
                </span>
                <button type="button" onClick={handleCreateReport} disabled={reportBusy}>
                  {reportBusy ? "產生中…" : "產生本版報告"}
                </button>
              </div>
            )}
            {reportError && (
              <p role="alert" className="error-summary">
                {reportError}
              </p>
            )}
          </section>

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
