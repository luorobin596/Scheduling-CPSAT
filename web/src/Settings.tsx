import {useEffect, useRef, useState} from "react";
import {BusinessSettings} from "./BusinessSettings";
import {RoleSettings} from "./RoleSettings";
import {StaffSettings} from "./StaffSettings";
import {AdvancedSettings} from "./AdvancedSettings";
import {MonthlyRequests} from "./MonthlyRequests";
import {ModeSettings} from "./ModeSettings";
import {
  extractCompleteFixedAssignments,
  fixedToDraftRows,
  formatApiErrors,
  validateDraft,
  validateFixedDraftRows,
  type ApiErrorDetail,
  type Configuration,
  type EffectivePolicy,
  type FixedDraftRow,
  type FormattedError,
} from "./configuration";
import type {CreateRunAccepted, MissingConfirmationDetail} from "./runs";

type Saved = {
  configurationId: string | null;
  configuration: Configuration;
  effectivePolicy: EffectivePolicy | null;
};

type ApiResponse = {
  data?: Saved;
  error?: {
    code?: string;
    message?: string;
    details?: ApiErrorDetail[];
  };
};

type CreateRunResponse = {
  data?: CreateRunAccepted;
  error?: {
    code?: string;
    message?: string;
    details?: (ApiErrorDetail | MissingConfirmationDetail)[];
  };
};

type Props = {
  onNavigate?: (path: string) => void;
};

const SECTIONS = [
  ["section-business", "營業設定"],
  ["section-roles", "職務與需求"],
  ["section-staff", "員工設定"],
  ["section-fixed", "每週固定班"],
  ["section-requests", "每月排休"],
  ["section-mode", "排班模式"],
] as const;

export function Settings({onNavigate = path => location.assign(path)}: Props) {
  const [month, setMonth] = useState(new URLSearchParams(location.search).get("month") ?? "");
  const [reloadToken, setReloadToken] = useState(0);
  const [saved, setSaved] = useState<Saved | null>(null);
  const [draft, setDraft] = useState<Configuration | null>(null);
  const [fixedRows, setFixedRows] = useState<FixedDraftRow[]>([]);
  const [status, setStatus] = useState("");
  const [statusInRequests, setStatusInRequests] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);
  const [errors, setErrors] = useState<FormattedError[]>([]);
  const [conflictDetected, setConflictDetected] = useState(false);
  const [busy, setBusy] = useState(false);
  const [launching, setLaunching] = useState(false);
  const [runError, setRunError] = useState("");
  const [pendingMissing, setPendingMissing] = useState<MissingConfirmationDetail | null>(null);
  const requestKey = useRef("");
  const runRequestKey = useRef("");
  const confirmedRunKey = useRef("");
  const loadedMonthRef = useRef("");
  const errorSummaryRef = useRef<HTMLDivElement>(null);
  const missingDialogRef = useRef<HTMLDivElement>(null);
  const fixedRowIssues = validateFixedDraftRows(fixedRows, draft ?? undefined);
  const dirty = (draft !== saved?.configuration && draft !== null) || fixedRowIssues.length > 0;
  const usesLegacyDailyMinimums = saved?.configuration.coverage.dailyDistinctMinimums?.some(rule => rule.minimumCount > 0) ?? false;

  useEffect(() => {
    const guard = (event: BeforeUnloadEvent) => {
      if (dirty) event.preventDefault();
    };
    window.addEventListener("beforeunload", guard);
    return () => window.removeEventListener("beforeunload", guard);
  }, [dirty]);

  useEffect(() => {
    const abort = new AbortController();
    const switchingMonth = loadedMonthRef.current !== month;
    if (switchingMonth) {
      setSaved(null);
      setDraft(null);
      setFixedRows([]);
      setErrors([]);
      setConflictDetected(false);
      setPendingMissing(null);
      setRunError("");
    }
    setLoadFailed(false);
    requestKey.current = "";
    runRequestKey.current = "";
    confirmedRunKey.current = "";
    if (!month) {
      loadedMonthRef.current = "";
      return () => abort.abort();
    }
    fetch("/api/configuration?month=" + encodeURIComponent(month), {signal: abort.signal})
      .then(async response => {
        if (!response.ok) throw Error("讀取設定失敗");
        const body = (await response.json()) as ApiResponse;
        if (!body?.data) throw Error("讀取設定失敗");
        if (!abort.signal.aborted) {
          loadedMonthRef.current = month;
          setSaved(body.data);
          setDraft(body.data.configuration);
          setFixedRows(fixedToDraftRows(body.data.configuration.fixedAssignments));
          setErrors([]);
          setConflictDetected(false);
          setLoadFailed(false);
        }
      })
      .catch(error => {
        if (!abort.signal.aborted) {
          setLoadFailed(true);
          setStatus(error instanceof Error && error.message === "讀取設定失敗" ? "讀取設定失敗" : "讀取設定失敗，請重試");
        }
      });

    return () => abort.abort();
  }, [month, reloadToken]);

  useEffect(() => {
    if (errors.length > 0) {
      errorSummaryRef.current?.focus();
    }
  }, [errors]);

  useEffect(() => {
    if (pendingMissing !== null) {
      missingDialogRef.current?.focus();
    }
  }, [pendingMissing]);

  function edit(next: Configuration) {
    requestKey.current = "";
    runRequestKey.current = "";
    confirmedRunKey.current = "";
    setStatusInRequests(false);
    setStatus("有未儲存的變更");
    setErrors([]);
    setConflictDetected(false);
    setPendingMissing(null);
    setRunError("");
    setDraft(next);
  }

  function updateFixedRows(nextRows: FixedDraftRow[]) {
    setFixedRows(nextRows);
    if (!draft) return;
    const nextFixed = extractCompleteFixedAssignments(nextRows);
    const sameFixed = JSON.stringify(draft.fixedAssignments) === JSON.stringify(nextFixed);
    if (!sameFixed) {
      edit({...draft, fixedAssignments: nextFixed});
    } else {
      setErrors([]);
      setRunError("");
    }
  }

  async function save(fromRequests = false) {
    if (!draft || !saved || busy || launching) return;
    setStatusInRequests(fromRequests);
    const issues = [...validateDraft(draft), ...validateFixedDraftRows(fixedRows, draft)];
    if (issues.length) {
      setErrors(issues);
      setStatus(issues.map(i => i.message).join(" · "));
      return;
    }
    setStatus("儲存中…");
    setBusy(true);
    setErrors([]);
    setConflictDetected(false);
    setPendingMissing(null);
    setRunError("");
    requestKey.current ||= crypto.randomUUID();
    try {
      const response = await fetch("/api/configuration", {
        method: "PUT",
        headers: {"Content-Type": "application/json", "Idempotency-Key": requestKey.current},
        body: JSON.stringify({
          baseConfigurationId: saved.configurationId,
          configuration: {...draft, coverage: {...draft.coverage, dailyDistinctMinimums: null}},
        }),
      });
      let result: ApiResponse | null = null;
      try {
        result = (await response.json()) as ApiResponse;
      } catch {
        result = null;
      }
      if (!response.ok || !result?.data) {
        const code = result?.error?.code;
        if (response.status === 409 && code === "IDEMPOTENCY_CONFLICT") {
          requestKey.current = "";
        }
        setConflictDetected(response.status === 409 && code === "CONFIGURATION_CONFLICT");
        const fallback = result?.error?.message ?? "儲存失敗，請重試";
        const details = Array.isArray(result?.error?.details) ? result.error.details : [];
        const formatted = formatApiErrors(draft, fallback, details);
        setErrors(formatted);
        setStatus(details.length > 0 ? [fallback, ...formatted.map(e => e.message)].join(" · ") : fallback);
        return;
      }
      setSaved(result.data);
      setDraft(result.data.configuration);
      setFixedRows(fixedToDraftRows(result.data.configuration.fixedAssignments));
      requestKey.current = "";
      runRequestKey.current = "";
      confirmedRunKey.current = "";
      setErrors([]);
      setConflictDetected(false);
      setStatus("已儲存全部設定");
    } catch {
      const msg = "儲存失敗，請重試";
      setStatus(msg);
      setErrors([{sectionId: "section-business", sectionLabel: "排班設定", message: msg}]);
    } finally {
      setBusy(false);
    }
  }

  async function submitRun(confirming: MissingConfirmationDetail | null) {
    if (!saved?.configurationId || dirty || usesLegacyDailyMinimums || busy || launching) return;
    setStatusInRequests(false);
    setLaunching(true);
    setRunError("");
    const keyRef = confirming ? confirmedRunKey : runRequestKey;
    keyRef.current ||= crypto.randomUUID();

    try {
      const response = await fetch("/api/runs", {
        method: "POST",
        headers: {"Content-Type": "application/json", "Idempotency-Key": keyRef.current},
        body: JSON.stringify({
          configurationId: confirming ? confirming.configurationId : saved.configurationId,
          acceptMissingRequests: confirming !== null,
          confirmedMissingStaffIds: confirming ? confirming.missingStaffIds : [],
        }),
      });
      let result: CreateRunResponse | null = null;
      try {
        result = (await response.json()) as CreateRunResponse;
      } catch {
        result = null;
      }

      if (response.status === 409 && result?.error?.code === "MISSING_REQUESTS_CONFIRMATION_REQUIRED") {
        // Server returned the current authoritative missing list; require explicit new-intent confirmation.
        runRequestKey.current = "";
        confirmedRunKey.current = "";
        const raw = result.error.details?.[0] as MissingConfirmationDetail | undefined;
        if (raw && Array.isArray(raw.missingStaffIds)) {
          if (raw.missingStaffIds.length === 0) {
            setPendingMissing(null);
            const msg = "目前所有正職人員皆已提交排休，無須缺漏確認；請重新點選「執行排班」。";
            setRunError(msg);
            setStatus(msg);
          } else {
            setPendingMissing({
              configurationId: raw.configurationId ?? saved.configurationId,
              month: raw.month ?? month,
              missingStaffIds: raw.missingStaffIds,
              missingStaff: Array.isArray(raw.missingStaff)
                ? raw.missingStaff
                : raw.missingStaffIds.map(sid => ({staffId: sid, employeeNumber: null, name: sid})),
            });
            setStatus("本月尚有正職人員未填排休，請確認是否繼續或返回補填");
          }
        } else {
          setRunError(result.error.message ?? "尚有未填排休人員，請重新核對名單");
        }
        return;
      }

      if (!response.ok || !result?.data) {
        if (response.status === 409 && result?.error?.code === "IDEMPOTENCY_CONFLICT") {
          keyRef.current = "";
        }
        const msg = result?.error?.message ?? "發起排班失敗，請重試";
        setRunError(msg);
        setStatus(msg);
        return;
      }

      const created = result.data;
      runRequestKey.current = "";
      confirmedRunKey.current = "";
      setPendingMissing(null);
      setRunError("");
      setStatus(`已建立排班工作：${created.runId}`);
      onNavigate(`/runs/${encodeURIComponent(created.runId)}`);
    } catch {
      const msg = "發起排班時連線失敗，請重試（將沿用本次請求識別避免重複建立）";
      setRunError(msg);
      setStatus(msg);
    } finally {
      setLaunching(false);
    }
  }

  function cancelMissingConfirmation() {
    setPendingMissing(null);
    setRunError("");
    runRequestKey.current = "";
    confirmedRunKey.current = "";
    setStatus("已返回每月排休補填，未建立排班工作");
    const section = document.getElementById("section-requests");
    section?.scrollIntoView({behavior: "smooth"});
    section?.focus();
  }

  const policy = saved?.effectivePolicy;
  const formKey = `${month}-${reloadToken}`;
  const canLaunchRun = Boolean(saved?.configurationId) && !dirty && !usesLegacyDailyMinimums && !busy && !launching;

  return (
    <div className="settings-layout">
      <div className="settings-heading">
        <h1 id="settings-title">排班設定</h1>
        <label>
          排班月份{" "}
          <input
            type="month"
            value={month}
            disabled={busy || launching}
            onChange={event => {
              if (dirty && !confirm("放棄未儲存的設定並切換月份？")) return;
              const next = event.target.value;
              history.replaceState(null, "", "/settings" + (next ? "?month=" + encodeURIComponent(next) : ""));
              setMonth(next);
              setStatusInRequests(false);
              setStatus("");
              setErrors([]);
              setConflictDetected(false);
              setPendingMissing(null);
              setRunError("");
              requestKey.current = "";
              runRequestKey.current = "";
              confirmedRunKey.current = "";
            }}
          />
        </label>
        {saved && <p>目前設定版本：{saved.configurationId ?? "尚未儲存"}</p>}
        {month && loadFailed && !draft && (
          <p role="alert">
            無法載入此月份設定。{" "}
            <button
              type="button"
              onClick={() => {
                setStatus("");
                setReloadToken(t => t + 1);
              }}
            >
              重新載入
            </button>
          </p>
        )}
      </div>
      {draft && errors.length > 0 && (
        <div
          ref={errorSummaryRef}
          tabIndex={-1}
          className="error-summary settings-errors"
          role="alert"
          aria-label="設定錯誤摘要"
        >
          <strong>請修正以下設定問題：</strong>
          <ul>
            {errors.map((err, i) => (
              <li key={i}>
                <span>{err.message}</span>{" "}
                <a href={"#" + err.sectionId}>前往{err.sectionLabel}</a>
              </li>
            ))}
          </ul>
          {conflictDetected && (
            <p>
              此月份已有較新的已儲存版本；您的草稿已保留，可檢視後再決定是否載入最新版。{" "}
              <button
                type="button"
                onClick={() => {
                  setStatus("");
                  setReloadToken(t => t + 1);
                }}
              >
                重新載入最新版
              </button>
            </p>
          )}
        </div>
      )}
      {draft && (
        <nav className="section-nav" aria-label="設定段落">
          {SECTIONS.map(([id, label]) => (
            <a key={id} href={"#" + id}>
              {label}
            </a>
          ))}
        </nav>
      )}
      <div className="settings-content">
        {draft && (
          <fieldset aria-labelledby="settings-title" disabled={busy || launching}>
            <BusinessSettings key={formKey} config={draft} change={edit} />
            <RoleSettings config={draft} change={edit} />
            <StaffSettings
              config={draft}
              fixedRows={fixedRows}
              change={edit}
              onFixedRowsChange={updateFixedRows}
            />
            <div id="section-requests" tabIndex={-1}>
              <MonthlyRequests key={formKey} config={draft} change={edit} onSave={() => void save(true)}
                saveMessage={statusInRequests ? status : undefined} />
            </div>
            <div id="section-mode">
              <ModeSettings
                policy={draft.comfortPolicy}
                shifts={draft.shifts}
                change={next => edit({...draft, comfortPolicy: next})}
              />
            </div>
            <section className="policy-defaults" aria-label="暫固定運算預設">
              <h3>暫固定運算預設（第一版唯讀）</h3>
              <ul>
                <li>每日跨職務最多班數：{policy?.dailyRules.maxShifts ?? 2} 節</li>
                <li>每日正常容量制度基準／整日休假單位：{(policy?.dailyRules.capacityMinutes ?? 480) / 60} 小時</li>
                <li>個人半日休扣除單位：{(policy?.dailyRules.halfDayLeaveMinutes ?? 240) / 60} 小時</li>
              </ul>
            </section>
            <div className="action-bar">
              <button type="button" onClick={() => void save()}>
                儲存全部設定
              </button>
              <button
                type="button"
                disabled={!canLaunchRun}
                onClick={() => void submitRun(null)}
              >
                執行排班
              </button>
              {usesLegacyDailyMinimums ? (
                <span>請先儲存全部設定，這個月份就會改由系統推算每日最低正職人數。</span>
              ) : (!saved?.configurationId || dirty) && (
                <span>請先儲存全部設定後再執行排班。</span>
              )}
            </div>
            <AdvancedSettings key={formKey} config={draft} change={edit} />
          </fieldset>
        )}
        {pendingMissing && (
          <div
            ref={missingDialogRef}
            tabIndex={-1}
            role="alertdialog"
            aria-labelledby="missing-confirm-title"
            aria-describedby="missing-confirm-desc"
            className="confirm-panel"
            onKeyDown={event => {
              if (event.key === "Escape" && !launching) {
                event.preventDefault();
                cancelMissingConfirmation();
              }
            }}
          >
            <h2 id="missing-confirm-title">未填月排休確認（{pendingMissing.month}）</h2>
            <p id="missing-confirm-desc">
              以下 {pendingMissing.missingStaff.length} 位正職人員尚未提交 {pendingMissing.month}{" "}
              排休意願。若確認本次繼續，將依其常態可排時段、無額外個人排休計算，並保留其未提交狀態：
            </p>
            <ul>
              {pendingMissing.missingStaff.map(person => (
                <li key={person.staffId}>
                  {person.employeeNumber !== null ? `#${person.employeeNumber} ` : ""}
                  {person.name}
                </li>
              ))}
            </ul>
            <div className="action-bar">
              <button type="button" disabled={launching} onClick={cancelMissingConfirmation}>
                返回補填
              </button>
              <button type="button" disabled={launching} onClick={() => void submitRun(pendingMissing)}>
                確認本次繼續
              </button>
            </div>
          </div>
        )}
        {runError && (
          <p role="alert" className="error-summary">
            {runError}
          </p>
        )}
        {!statusInRequests && <p role="status">{status}</p>}
      </div>
    </div>
  );
}
