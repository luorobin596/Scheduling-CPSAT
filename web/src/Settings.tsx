import {useEffect, useMemo, useRef, useState} from "react";
import {AdvancedSettings} from "./AdvancedSettings";
import {GUEST_DRAFT_KEY, getDefaultNextMonth, notifyIfUnauthorized, useAuth} from "./auth";
import {BusinessSettings} from "./BusinessSettings";
import {
  createEmptyConfiguration,
  extractClinicSettings,
  extractCompleteFixedAssignments,
  extractMonthlyLeave,
  fixedToDraftRows,
  formatApiErrors,
  validateClinicOnlyDraft,
  validateDraft,
  validateFixedDraftRows,
  type ApiErrorDetail,
  type ClinicSettings,
  type Configuration,
  type EffectivePolicy,
  type FixedDraftRow,
  type FormattedError,
  type StaffRequest,
} from "./configuration";
import {ModeSettings} from "./ModeSettings";
import {MonthlyRequests} from "./MonthlyRequests";
import {RoleSettings} from "./RoleSettings";
import type {CreateRunAccepted, MissingConfirmationDetail} from "./runs";
import {StaffSettings} from "./StaffSettings";

type ClinicSettingsApiResponse = {
  data?: {
    exists: boolean;
    clinicSettings: ClinicSettings;
    effectivePolicy: EffectivePolicy | null;
    updatedAt: string | null;
  };
  error?: {
    code?: string;
    message?: string;
    details?: ApiErrorDetail[];
  };
};

type MonthlyLeaveApiResponse = {
  data?: {
    exists: boolean;
    month: string;
    closedDates: string[];
    requests: StaffRequest[];
    updatedAt: string | null;
  };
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
  ["section-mode", "排班模式"],
  ["section-requests", "當月排休"],
] as const;

function loadGuestDraftFromSession(targetMonth: string): Configuration {
  try {
    const raw = window.sessionStorage.getItem(GUEST_DRAFT_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Configuration;
      if (parsed && typeof parsed === "object" && parsed.calendar && parsed.coverage && parsed.comfortPolicy) {
        const sameMonth = parsed.period?.month === targetMonth;
        return {
          ...parsed,
          period: {
            month: targetMonth,
            closedDates: sameMonth && Array.isArray(parsed.period?.closedDates) ? parsed.period.closedDates : [],
          },
          requests: sameMonth && Array.isArray(parsed.requests) ? parsed.requests : [],
        };
      }
    }
  } catch {
    // Ignore malformed sessionStorage draft
  }
  return createEmptyConfiguration(targetMonth);
}

function saveGuestDraftToSession(config: Configuration) {
  try {
    window.sessionStorage.setItem(GUEST_DRAFT_KEY, JSON.stringify(config));
  } catch {
    // Ignore sessionStorage quota / privacy mode errors
  }
}

export function Settings({onNavigate = path => location.assign(path)}: Props) {
  const {status: authStatus, requestHeaders} = useAuth();
  const isAuthenticated = authStatus === "authenticated";

  const [month, setMonth] = useState<string>(
    () => new URLSearchParams(location.search).get("month") || getDefaultNextMonth(),
  );
  const [reloadToken, setReloadToken] = useState(0);
  const [draft, setDraft] = useState<Configuration | null>(null);
  const [fixedRows, setFixedRows] = useState<FixedDraftRow[]>([]);
  const [effectivePolicy, setEffectivePolicy] = useState<EffectivePolicy | null>(null);
  const [clinicExists, setClinicExists] = useState(false);
  const [leaveExists, setLeaveExists] = useState(false);
  const [savedClinicJson, setSavedClinicJson] = useState("");
  const [savedLeaveJson, setSavedLeaveJson] = useState("");
  const [isEditingClinic, setIsEditingClinic] = useState(true);
  const [status, setStatus] = useState("");
  const [statusInRequests, setStatusInRequests] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);
  const [errors, setErrors] = useState<FormattedError[]>([]);
  const [busy, setBusy] = useState(false);
  const [launching, setLaunching] = useState(false);
  const [runError, setRunError] = useState("");
  const [pendingMissing, setPendingMissing] = useState<MissingConfirmationDetail | null>(null);

  const runRequestKey = useRef("");
  const confirmedRunKey = useRef("");
  const hasLoadedClinicRef = useRef(false);
  const hasAutoJumpedRef = useRef(false);
  const errorSummaryRef = useRef<HTMLDivElement>(null);
  const missingDialogRef = useRef<HTMLDivElement>(null);

  const fixedRowIssues = useMemo(() => validateFixedDraftRows(fixedRows, draft ?? undefined), [fixedRows, draft]);
  const currentClinicJson = useMemo(() => (draft ? JSON.stringify(extractClinicSettings(draft)) : ""), [draft]);
  const currentLeaveJson = useMemo(() => (draft ? JSON.stringify(extractMonthlyLeave(draft)) : ""), [draft]);
  const clinicDirty =
    isAuthenticated && draft !== null && (!clinicExists || currentClinicJson !== savedClinicJson || fixedRowIssues.length > 0);
  const leaveDirty = isAuthenticated && draft !== null && currentLeaveJson !== savedLeaveJson;
  const anyDirty = isAuthenticated && (clinicDirty || leaveDirty);

  useEffect(() => {
    const guard = (event: BeforeUnloadEvent) => {
      if (anyDirty) event.preventDefault();
    };
    window.addEventListener("beforeunload", guard);
    return () => window.removeEventListener("beforeunload", guard);
  }, [anyDirty]);

  // Reset refs when switching auth mode
  useEffect(() => {
    hasLoadedClinicRef.current = false;
    hasAutoJumpedRef.current = false;
    setDraft(null);
    setFixedRows([]);
    setErrors([]);
    setPendingMissing(null);
    setRunError("");
    setStatus("");
    setLoadFailed(false);
  }, [authStatus]);

  // Load settings according to auth mode and selected month
  useEffect(() => {
    if (authStatus === "loading") return;
    const abort = new AbortController();
    runRequestKey.current = "";
    confirmedRunKey.current = "";
    setPendingMissing(null);
    setRunError("");
    setErrors([]);
    setLoadFailed(false);

    if (!month) {
      setDraft(null);
      setFixedRows([]);
      return () => abort.abort();
    }

    if (!isAuthenticated) {
      const guestDraft = loadGuestDraftFromSession(month);
      setDraft(guestDraft);
      setFixedRows(fixedToDraftRows(guestDraft.fixedAssignments));
      setEffectivePolicy(null);
      setClinicExists(false);
      setLeaveExists(false);
      setSavedClinicJson("");
      setSavedLeaveJson("");
      setIsEditingClinic(true);
      return () => abort.abort();
    }

    // Authenticated mode: load clinic settings once (or on explicit reload), and monthly leave per month
    const needClinicLoad = !hasLoadedClinicRef.current || reloadToken > 0;
    const clinicPromise: Promise<ClinicSettingsApiResponse | null> = needClinicLoad
      ? fetch("/api/clinic-settings", {signal: abort.signal, cache: "no-store"}).then(async res => {
          if (notifyIfUnauthorized(res)) throw Error("AUTH_REQUIRED");
          if (!res.ok) throw Error("讀取診所設定失敗");
          return (await res.json()) as ClinicSettingsApiResponse;
        })
      : Promise.resolve(null);

    const leavePromise: Promise<MonthlyLeaveApiResponse> = fetch(
      `/api/monthly-leaves?month=${encodeURIComponent(month)}`,
      {signal: abort.signal, cache: "no-store"},
    ).then(async res => {
      if (notifyIfUnauthorized(res)) throw Error("AUTH_REQUIRED");
      if (!res.ok) throw Error("讀取當月排休失敗");
      return (await res.json()) as MonthlyLeaveApiResponse;
    });

    Promise.all([clinicPromise, leavePromise])
      .then(([clinicResp, leaveResp]) => {
        if (abort.signal.aborted) return;
        if (!leaveResp?.data) throw Error("讀取當月排休失敗");

        const leaveData = leaveResp.data;
        const leavePayload = {
          month: leaveData.month,
          closedDates: leaveData.closedDates,
          requests: leaveData.requests,
        };

        if (clinicResp?.data) {
          const clinicData = clinicResp.data;
          const merged: Configuration = {
            ...clinicData.clinicSettings,
            period: {month: leaveData.month, closedDates: leaveData.closedDates},
            requests: leaveData.requests,
          };
          hasLoadedClinicRef.current = true;
          setClinicExists(clinicData.exists);
          setEffectivePolicy(clinicData.effectivePolicy);
          setSavedClinicJson(clinicData.exists ? JSON.stringify(extractClinicSettings(merged)) : "");
          setIsEditingClinic(!clinicData.exists);
          setLeaveExists(leaveData.exists);
          setSavedLeaveJson(JSON.stringify(leavePayload));
          setDraft(merged);
          setFixedRows(fixedToDraftRows(merged.fixedAssignments));
          setLoadFailed(false);
        } else {
          setLeaveExists(leaveData.exists);
          setSavedLeaveJson(JSON.stringify(leavePayload));
          setDraft(prev =>
            prev
              ? {
                  ...prev,
                  period: {month: leaveData.month, closedDates: leaveData.closedDates},
                  requests: leaveData.requests,
                }
              : null,
          );
          setLoadFailed(false);
        }
      })
      .catch(() => {
        if (!abort.signal.aborted) {
          setLoadFailed(true);
          setStatus("讀取設定失敗，請重試");
        }
      });

    return () => abort.abort();
  }, [authStatus, isAuthenticated, month, reloadToken]);

  useEffect(() => {
    if (!isAuthenticated || !clinicExists || !draft || hasAutoJumpedRef.current) return;
    hasAutoJumpedRef.current = true;
    const section = document.getElementById("section-requests");
    section?.scrollIntoView({behavior: "auto", block: "start"});
    section?.focus({preventScroll: true});
  }, [isAuthenticated, clinicExists, draft]);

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
    runRequestKey.current = "";
    confirmedRunKey.current = "";
    setStatusInRequests(false);
    setStatus(isAuthenticated ? "有未儲存的變更" : "");
    setErrors([]);
    setPendingMissing(null);
    setRunError("");
    setDraft(next);
    if (!isAuthenticated) {
      saveGuestDraftToSession(next);
    }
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

  async function persistClinicSettings(target: Configuration): Promise<Configuration | null> {
    const issues = [...validateClinicOnlyDraft(target), ...validateFixedDraftRows(fixedRows, target)];
    if (issues.length) {
      setErrors(issues);
      setStatus(issues.map(i => i.message).join(" · "));
      return null;
    }

    const response = await fetch("/api/clinic-settings", {
      method: "PUT",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({clinicSettings: extractClinicSettings(target)}),
    });
    if (notifyIfUnauthorized(response)) return null;
    const result = (await response.json().catch(() => null)) as ClinicSettingsApiResponse | null;
    if (!response.ok || !result?.data) {
      const fallback = result?.error?.message ?? "儲存診所設定失敗，請重試";
      const details = Array.isArray(result?.error?.details) ? result.error.details : [];
      const formatted = formatApiErrors(target, fallback, details);
      setErrors(formatted);
      setStatus(details.length > 0 ? [fallback, ...formatted.map(e => e.message)].join(" · ") : fallback);
      return null;
    }

    const merged: Configuration = {
      ...result.data.clinicSettings,
      period: target.period,
      requests: target.requests,
    };
    setClinicExists(true);
    setEffectivePolicy(result.data.effectivePolicy);
    setSavedClinicJson(JSON.stringify(extractClinicSettings(merged)));
    setDraft(merged);
    setFixedRows(fixedToDraftRows(merged.fixedAssignments));
    setIsEditingClinic(false);
    setErrors([]);
    return merged;
  }

  async function persistMonthlyLeave(target: Configuration): Promise<boolean> {
    const issues = validateDraft(target);
    if (issues.length) {
      setErrors(issues);
      setStatus(issues.map(i => i.message).join(" · "));
      return false;
    }
    const leavePayload = extractMonthlyLeave(target);
    const response = await fetch("/api/monthly-leaves", {
      method: "PUT",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({monthlyLeave: leavePayload}),
    });
    if (notifyIfUnauthorized(response)) return false;
    const result = (await response.json().catch(() => null)) as MonthlyLeaveApiResponse | null;
    if (!response.ok || !result?.data) {
      const fallback = result?.error?.message ?? "儲存當月排休失敗，請重試";
      const details = Array.isArray(result?.error?.details) ? result.error.details : [];
      const formatted = formatApiErrors(target, fallback, details);
      setErrors(formatted);
      setStatus(details.length > 0 ? [fallback, ...formatted.map(e => e.message)].join(" · ") : fallback);
      return false;
    }
    const savedLeave = {
      month: result.data.month,
      closedDates: result.data.closedDates,
      requests: result.data.requests,
    };
    setLeaveExists(true);
    setSavedLeaveJson(JSON.stringify(savedLeave));
    setErrors([]);
    return true;
  }

  async function handleFinishClinicEdit() {
    if (!draft || busy || launching || !isAuthenticated) return;
    setStatusInRequests(false);
    setStatus("正在儲存診所設定…");
    setBusy(true);
    setErrors([]);
    setRunError("");
    try {
      const saved = await persistClinicSettings(draft);
      if (saved) {
        setStatus("已完成編輯並覆寫儲存診所設定參數");
      }
    } catch {
      const msg = "儲存診所設定失敗，請重試";
      setStatus(msg);
      setErrors([{sectionId: "section-business", sectionLabel: "排班設定", message: msg}]);
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveMonthlyLeaveOnly() {
    if (!draft || busy || launching || !isAuthenticated) return;
    setStatusInRequests(true);
    setStatus("正在儲存當月排休…");
    setBusy(true);
    setErrors([]);
    setRunError("");
    try {
      let working = draft;
      if (isEditingClinic || !clinicExists || clinicDirty) {
        const saved = await persistClinicSettings(working);
        if (!saved) return;
        working = saved;
      }
      const ok = await persistMonthlyLeave(working);
      if (ok) {
        setStatus("已覆寫儲存當月排休設定");
      }
    } catch {
      const msg = "儲存當月排休失敗，請重試";
      setStatus(msg);
      setErrors([{sectionId: "section-requests", sectionLabel: "當月排休", message: msg}]);
    } finally {
      setBusy(false);
    }
  }

  async function handleStartScheduling(confirming: MissingConfirmationDetail | null) {
    if (!draft || busy || launching) return;
    setStatusInRequests(false);
    setLaunching(true);
    setRunError("");
    setErrors([]);

    const keyRef = confirming ? confirmedRunKey : runRequestKey;
    keyRef.current ||= crypto.randomUUID();

    try {
      let response: Response;
      let targetDraft = draft;

      if (isAuthenticated) {
        // 1. If clinic settings are still being edited or unsaved/dirty, save/overwrite clinic settings first
        if (confirming === null && (isEditingClinic || !clinicExists || clinicDirty)) {
          setStatus("正在儲存診所設定參數…");
          const savedClinic = await persistClinicSettings(targetDraft);
          if (!savedClinic) return;
          targetDraft = savedClinic;
        }
        // 2. If monthly leave changed (or has entries while not yet saved), overwrite monthly leave in DB
        const nextLeaveJson = JSON.stringify(extractMonthlyLeave(targetDraft));
        const hasLeaveEntries = targetDraft.period.closedDates.length > 0 || targetDraft.requests.length > 0;
        const shouldSaveLeave =
          confirming === null && (nextLeaveJson !== savedLeaveJson || (!leaveExists && hasLeaveEntries));
        if (shouldSaveLeave) {
          setStatus("正在儲存當月排休設定…");
          const ok = await persistMonthlyLeave(targetDraft);
          if (!ok) return;
        }
        // 3. Apply monthly leave & launch scheduling run (appends a new version)
        setStatus("正在套用當月排休並開始排班…");
        response = await fetch("/api/runs", {
          method: "POST",
          headers: {"Content-Type": "application/json", "Idempotency-Key": keyRef.current},
          body: JSON.stringify({
            month: confirming ? confirming.month : targetDraft.period.month,
            acceptMissingRequests: confirming !== null,
            confirmedMissingStaffIds: confirming ? confirming.missingStaffIds : [],
          }),
        });
      } else {
        // Guest ephemeral mode: zero DB writes, submit full draft directly to RAM-only endpoint
        const issues = [...validateDraft(targetDraft), ...validateFixedDraftRows(fixedRows, targetDraft)];
        if (issues.length) {
          setErrors(issues);
          setStatus(issues.map(i => i.message).join(" · "));
          return;
        }
        saveGuestDraftToSession(targetDraft);
        setStatus("正在以未登入訪客模式開始排班（不儲存至資料庫）…");
        response = await fetch("/api/guest/runs", {
          method: "POST",
          headers: requestHeaders({"Content-Type": "application/json", "Idempotency-Key": keyRef.current}),
          body: JSON.stringify({
            configuration: {...targetDraft, coverage: {...targetDraft.coverage, dailyDistinctMinimums: null}},
            acceptMissingRequests: confirming !== null,
            confirmedMissingStaffIds: confirming ? confirming.missingStaffIds : [],
          }),
        });
      }

      if (notifyIfUnauthorized(response)) return;
      const result = (await response.json().catch(() => null)) as CreateRunResponse | null;

      if (response.status === 409 && result?.error?.code === "MISSING_REQUESTS_CONFIRMATION_REQUIRED") {
        runRequestKey.current = "";
        confirmedRunKey.current = "";
        const raw = result.error.details?.[0] as MissingConfirmationDetail | undefined;
        if (raw && Array.isArray(raw.missingStaffIds)) {
          if (raw.missingStaffIds.length === 0) {
            setPendingMissing(null);
            const msg = "目前所有正職人員皆已提交排休，無須缺漏確認；請重新點選「開始排班」。";
            setRunError(msg);
            setStatus(msg);
          } else {
            setPendingMissing({
              configurationId: raw.configurationId ?? null,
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
        const fallback = result?.error?.message ?? "發起排班失敗，請重試";
        const details = Array.isArray(result?.error?.details) ? (result.error.details as ApiErrorDetail[]) : [];
        if (response.status === 422 && details.length > 0) {
          const formatted = formatApiErrors(targetDraft, fallback, details);
          setErrors(formatted);
          setStatus(formatted.map(e => e.message).join(" · "));
        } else {
          setRunError(fallback);
          setStatus(fallback);
        }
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
    setStatus("已返回當月排休補填，未建立排班工作");
    const section = document.getElementById("section-requests");
    section?.scrollIntoView({behavior: "smooth"});
    section?.focus();
  }

  const formKey = `${authStatus}-${month}-${reloadToken}`;
  const clinicLocked = (isAuthenticated && !isEditingClinic) || busy || launching;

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
              if (leaveDirty && !confirm("放棄未儲存的當月排休變更並切換月份？")) return;
              const next = event.target.value;
              history.replaceState(null, "", "/settings" + (next ? "?month=" + encodeURIComponent(next) : ""));
              setMonth(next);
              setStatusInRequests(false);
              setStatus("");
              setErrors([]);
              setPendingMissing(null);
              setRunError("");
              runRequestKey.current = "";
              confirmedRunKey.current = "";
            }}
          />
        </label>
        {authStatus === "loading" && <p role="status">正在載入帳號與排班設定…</p>}
        {authStatus === "guest" && (
          <p className="guest-mode-banner" role="note">
            目前為未登入訪客模式：系統不會儲存診所參數、當月排休或班表至資料庫；排班完成後仍可檢視完整班表與報告，關閉網頁後將自動清除。
          </p>
        )}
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
          <>
            {isAuthenticated && (
              <div className="clinic-settings-toolbar" role="region" aria-label="診所設定編輯控制">
                <span>
                  {isEditingClinic
                    ? clinicExists
                      ? "診所設定目前為編輯狀態：修改後可點選「完成編輯」直接覆寫資料庫，或直接按「開始排班」自動儲存。"
                      : "首次使用：請填寫診所常態設定，點選「完成編輯」或直接「開始排班」即保存為本帳號唯一診所設定。"
                    : "已自動導入診所設定參數（目前凍結保護中，避免誤改）。"}
                </span>
                {isEditingClinic ? (
                  <button
                    type="button"
                    disabled={busy || launching}
                    onClick={() => void handleFinishClinicEdit()}
                  >
                    完成編輯
                  </button>
                ) : (
                  <button
                    type="button"
                    disabled={busy || launching}
                    onClick={() => {
                      setIsEditingClinic(true);
                      setStatus("已解鎖診所設定輸入框，修改完請點擊「完成編輯」或直接「開始排班」");
                    }}
                  >
                    編輯設定
                  </button>
                )}
              </div>
            )}

            <fieldset
              className="clinic-settings-fieldset"
              aria-label="診所設定參數"
              disabled={clinicLocked}
            >
              <BusinessSettings key={`business-${formKey}`} config={draft} change={edit} />
              <RoleSettings config={draft} change={edit} />
              <StaffSettings
                config={draft}
                fixedRows={fixedRows}
                change={edit}
                onFixedRowsChange={updateFixedRows}
              />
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
                  <li>每日跨職務最多班數：{effectivePolicy?.dailyRules.maxShifts ?? 2} 節</li>
                  <li>
                    每日正常容量制度基準／整日休假單位：
                    {(effectivePolicy?.dailyRules.capacityMinutes ?? 480) / 60} 小時
                  </li>
                  <li>
                    個人半日休扣除單位：
                    {(effectivePolicy?.dailyRules.halfDayLeaveMinutes ?? 240) / 60} 小時
                  </li>
                </ul>
              </section>
              <AdvancedSettings key={`advanced-${formKey}`} config={draft} change={edit} />
            </fieldset>

            <fieldset className="clinic-settings-fieldset" aria-label="當月排休設定" disabled={busy || launching}>
              <div id="section-requests" tabIndex={-1}>
                <MonthlyRequests
                  key={`requests-${formKey}`}
                  config={draft}
                  change={edit}
                  onSave={isAuthenticated ? () => void handleSaveMonthlyLeaveOnly() : undefined}
                  saveMessage={statusInRequests ? status : undefined}
                  monthHasSavedRecord={leaveExists}
                  isAuthenticated={isAuthenticated}
                />
              </div>
            </fieldset>

            <div className="action-bar">
              <button
                type="button"
                disabled={busy || launching}
                onClick={() => void handleStartScheduling(null)}
              >
                {launching ? "排班準備中…" : "開始排班"}
              </button>
              {isAuthenticated && isEditingClinic && (
                <span>未按「完成編輯」直接開始排班時，將依序先覆寫診所設定、再覆寫當月排休後開始排班。</span>
              )}
              {isAuthenticated && !isEditingClinic && (
                <span>按下「開始排班」將先覆寫有變更的當月排休，再產生新的當月排班版本。</span>
              )}
            </div>
          </>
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
              <button type="button" disabled={launching} onClick={() => void handleStartScheduling(pendingMissing)}>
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
