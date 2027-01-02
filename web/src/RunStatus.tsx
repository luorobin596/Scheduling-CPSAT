import {guestRuns} from "./guestStorage";
import {useEffect, useRef, useState} from "react";
import {notifyIfUnauthorized, useAuth} from "./auth";
import {
  formatElapsedMs,
  isTerminalJobState,
  jobStateLabel,
  outcomeLabel,
  parseRetryAfterMs,
  phaseLabel,
  type RunView,
} from "./runs";

type RunApiEnvelope = {
  data?: RunView;
  error?: {
    code?: string;
    message?: string;
  };
};

type Props = {
  runId: string;
  onNavigate: (path: string) => void;
};

const QUEUED_POLL_INTERVAL_MS = 2000;
const RUNNING_POLL_INTERVAL_MS = 1200;
const RETRY_INTERVAL_MS = 2000;

export function RunStatus({runId, onNavigate}: Props) {
  const {status: authStatus, guestSyncMode, requestHeaders} = useAuth();
  const [run, setRun] = useState<RunView | null>(null);
  const [terminalError, setTerminalError] = useState("");
  const [transientError, setTransientError] = useState("");
  const timerRef = useRef<number | null>(null);
  const pollNowRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    if (authStatus === "loading") return;
    if (authStatus === "guest" && guestSyncMode) {
      const local = guestRuns().find(row => row.runView.runId === runId);
      setRun(local?.runView ?? null);
      setTerminalError(local ? "" : "此分頁已無該訪客班表，請重新排班");
      return;
    }
    let active = true;
    let currentAbort: AbortController | null = null;
    setRun(null);
    setTerminalError("");
    setTransientError("");

    const clearTimer = () => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
        timerRef.current = null;
      }
    };

    const pollOnce = async () => {
      clearTimer();
      currentAbort?.abort();
      const abort = new AbortController();
      currentAbort = abort;

      try {
        const response = await fetch(`/api/runs/${encodeURIComponent(runId)}`, {
          headers: requestHeaders(),
          signal: abort.signal,
        });
        let body: RunApiEnvelope | null = null;
        try {
          body = (await response.json()) as RunApiEnvelope;
        } catch {
          body = null;
        }
        if (!active || abort.signal.aborted) return;

        if (notifyIfUnauthorized(response)) return;
        if (response.status === 404 || response.status === 400 || response.status === 422) {
          if (response.status === 404 && body?.error?.code === "GUEST_QUEUE_EXPIRED") {
            setTerminalError("排隊等待逾時，請返回設定頁重新開始排班。");
          } else {
            setTerminalError(
              response.status === 404
                ? `找不到排班工作：${runId}`
                : `無效的工作編號（${runId}），已停止查詢。`,
            );
          }
          setTransientError("");
          return;
        }
        if (response.status === 429 || response.status === 503) {
          const waitMs = parseRetryAfterMs(response, RETRY_INTERVAL_MS);
          const waitSeconds = Math.ceil(waitMs / 1000);
          setTransientError(
            `${body?.error?.message ?? "伺服器忙碌或查詢過於頻繁"}，將於 ${waitSeconds} 秒後自動重試…`,
          );
          timerRef.current = window.setTimeout(pollOnce, waitMs);
          return;
        }
        if (!response.ok || !body?.data) {
          setTransientError(body?.error?.message ?? "查詢進度暫時失敗，正在重試…");
          timerRef.current = window.setTimeout(pollOnce, RETRY_INTERVAL_MS);
          return;
        }

        const nextRun = body.data;
        setRun(nextRun);
        setTransientError("");
        setTerminalError("");

        if (!isTerminalJobState(nextRun.jobState)) {
          const nextDelay =
            nextRun.jobState === "QUEUED" ? QUEUED_POLL_INTERVAL_MS : RUNNING_POLL_INTERVAL_MS;
          timerRef.current = window.setTimeout(pollOnce, nextDelay);
        }
      } catch {
        if (!active || abort.signal.aborted) return;
        setTransientError("網路連線中斷或查詢暫時失敗，正在自動重試…");
        timerRef.current = window.setTimeout(pollOnce, RETRY_INTERVAL_MS);
      }
    };

    pollNowRef.current = () => {
      void pollOnce();
    };
    void pollOnce();

    return () => {
      active = false;
      pollNowRef.current = null;
      clearTimer();
      currentAbort?.abort();
    };
  }, [authStatus, guestSyncMode, requestHeaders, runId]);

  const settingsHref = run?.month ? `/settings?month=${encodeURIComponent(run.month)}` : "/settings";
  const terminal = run ? isTerminalJobState(run.jobState) : false;
  const isQueued = run?.jobState === "QUEUED";
  const isGuestQueue = run?.queueTier === "GUEST" || (run?.queueTier == null && authStatus === "guest");
  const queueAhead = typeof run?.queueAhead === "number" && run.queueAhead >= 0 ? run.queueAhead : 0;

  return (
    <section className="run-status-page" aria-label="排班工作進度">
      <h1>排班工作進度</h1>
      <nav aria-label="工作導覽">
        <a
          href={settingsHref}
          onClick={event => {
            event.preventDefault();
            onNavigate(settingsHref);
          }}
        >
          返回排班設定
        </a>
        {run?.hasFinalSolution && (
          <>
            {" "}
            <a
              href={`/schedules/${encodeURIComponent(run.runId)}?month=${encodeURIComponent(run.month)}`}
              onClick={event => {
                event.preventDefault();
                onNavigate(`/schedules/${encodeURIComponent(run.runId)}?month=${encodeURIComponent(run.month)}`);
              }}
            >
              查看本版月班表
            </a>
          </>
        )}
      </nav>

      {terminalError && (
        <div role="alert" className="error-summary">
          <p>{terminalError}</p>
        </div>
      )}

      {transientError && (
        <div role="alert" className="warning-banner">
          <span>{transientError}</span>{" "}
          <button type="button" onClick={() => pollNowRef.current?.()}>
            立即重試
          </button>
        </div>
      )}

      {!run && !terminalError && <p role="status">正在載入排班工作進度…</p>}

      {run && (
        <div className="run-card">
          {isQueued && (
            <div className="queue-waiting-banner" role="status" aria-live="polite">
              <p className="queue-waiting-title">
                <span>伺服器忙線等待中</span>
                <span className="waiting-dots" aria-hidden="true">
                  <span>.</span>
                  <span>.</span>
                  <span>.</span>
                </span>
              </p>
              <p className="queue-waiting-meta">
                前方尚有 <strong>{queueAhead}</strong> 筆待排程
                {isGuestQueue ? " · 已登入診所優先，順位可能調整" : ""}
              </p>
            </div>
          )}
          <p role="status" className="run-headline">
            工作狀態：<strong>{jobStateLabel(run.jobState)}</strong> · 求解結果：
            <strong>{outcomeLabel(run.outcome, run.solverInfo?.status)}</strong>
          </p>
          <p>
            {terminal
              ? "工作已達終態，已停止自動查詢。"
              : isQueued
                ? "已加入排隊，系統將自動為您開始計算…"
                : "工作執行中，正在自動更新進度…"}
          </p>

          <dl className="run-details">
            <dt>工作編號（runId）</dt>
            <dd>{run.runId}</dd>
            <dt>設定版本（configurationId）</dt>
            <dd>{run.configurationId}</dd>
            <dt>排班月份</dt>
            <dd>{run.month}</dd>
            <dt>工作狀態</dt>
            <dd>{jobStateLabel(run.jobState)}</dd>
            <dt>求解結果</dt>
            <dd>{outcomeLabel(run.outcome, run.solverInfo?.status)}</dd>
            <dt>目前階段</dt>
            <dd>{phaseLabel(run.phase)}</dd>
            <dt>已耗時</dt>
            <dd>{formatElapsedMs(run.elapsedMs)}</dd>
            <dt>預排休嘗試次數</dt>
            <dd>{run.attemptNumber}</dd>
            <dt>目前目標階段</dt>
            <dd>{run.objectiveStage ?? "—"}</dd>
            <dt>已證明公平性前綴</dt>
            <dd>{run.provenPrefixLength} / {run.inputSnapshot?.modelVersion === "comfort-cpsat-v3" ? 17 : 19}</dd>
            <dt>停止原因</dt>
            <dd>{run.stopReason ?? "—"}</dd>
            <dt>正常班檢查點</dt>
            <dd>{run.hasNormalCheckpoint ? "已保存" : "尚未保存"}</dd>
            <dt>最終驗證班表</dt>
            <dd>{run.hasFinalSolution ? "已驗證並發布" : "尚未發布"}</dd>
          </dl>

          {terminal && run.hasNormalCheckpoint && !run.hasFinalSolution && (
            <p role="note" className="warning-banner">
              僅保留正常班檢查點供診斷，尚未發布最終班表；請重新執行排班以取得可採用的最終版本。
            </p>
          )}

          {run.missingRequestsConfirmation && run.missingRequestsConfirmation.missingStaffIds.length > 0 && (
            <p className="confirm-note">
              本次已確認略過未填排休人數：{run.missingRequestsConfirmation.missingStaffIds.length}{" "}
              人（原始未提交狀態已保留）。
            </p>
          )}

          {run.error && (
            <div role="alert" className="error-summary">
              <strong>錯誤資訊（{run.error.code ?? "ERROR"}）</strong>
              <p>{run.error.message ?? "排班工作發生錯誤"}</p>
            </div>
          )}

          {run.diagnostics.length > 0 && (
            <section aria-label="求解診斷明細">
              <h2>求解診斷明細</h2>
              <ul>
                {run.diagnostics.map((d, i) => (
                  <li key={i}>
                    {[d.code, d.ruleId, d.date, d.message].filter(Boolean).join(" · ")}
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>
      )}
    </section>
  );
}
