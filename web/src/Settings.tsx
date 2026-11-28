import {useEffect, useRef, useState} from "react";
import {BusinessSettings} from "./BusinessSettings";
import {RoleSettings} from "./RoleSettings";
import {StaffSettings} from "./StaffSettings";
import {MonthlyRequests} from "./MonthlyRequests";
import {ModeSettings} from "./ModeSettings";
import {
  formatApiErrors,
  validateDraft,
  type ApiErrorDetail,
  type Configuration,
  type EffectivePolicy,
  type FormattedError,
} from "./configuration";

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

const SECTIONS = [
  ["section-business", "營業設定"],
  ["section-roles", "職務與需求"],
  ["section-staff", "員工設定"],
  ["section-fixed", "每週固定班"],
  ["section-bindings", "職務用途"],
  ["section-requests", "每月排休"],
  ["section-mode", "排班模式"],
] as const;

export function Settings() {
  const [month, setMonth] = useState(new URLSearchParams(location.search).get("month") ?? "");
  const [reloadToken, setReloadToken] = useState(0);
  const [saved, setSaved] = useState<Saved | null>(null);
  const [draft, setDraft] = useState<Configuration | null>(null);
  const [status, setStatus] = useState("");
  const [loadFailed, setLoadFailed] = useState(false);
  const [errors, setErrors] = useState<FormattedError[]>([]);
  const [conflictDetected, setConflictDetected] = useState(false);
  const [busy, setBusy] = useState(false);
  const requestKey = useRef("");
  const loadedMonthRef = useRef("");
  const errorSummaryRef = useRef<HTMLDivElement>(null);
  const dirty = draft !== saved?.configuration && draft !== null;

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
      setErrors([]);
      setConflictDetected(false);
    }
    setLoadFailed(false);
    requestKey.current = "";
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

  function edit(next: Configuration) {
    requestKey.current = "";
    setStatus("有未儲存的變更");
    setErrors([]);
    setConflictDetected(false);
    setDraft(next);
  }

  async function save() {
    if (!draft || !saved || busy) return;
    const issues = validateDraft(draft);
    if (issues.length) {
      setErrors(issues);
      setStatus(issues.map(i => i.message).join(" · "));
      return;
    }
    setBusy(true);
    setErrors([]);
    setConflictDetected(false);
    requestKey.current ||= crypto.randomUUID();
    try {
      const response = await fetch("/api/configuration", {
        method: "PUT",
        headers: {"Content-Type": "application/json", "Idempotency-Key": requestKey.current},
        body: JSON.stringify({baseConfigurationId: saved.configurationId, configuration: draft}),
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
      requestKey.current = "";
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

  const policy = saved?.effectivePolicy;
  const formKey = `${month}-${reloadToken}`;

  return (
    <>
      <h1>排班設定</h1>
      <label>
        排班月份{" "}
        <input
          type="month"
          value={month}
          disabled={busy}
          onChange={event => {
            if (dirty && !confirm("放棄未儲存的設定並切換月份？")) return;
            const next = event.target.value;
            history.replaceState(null, "", "/settings" + (next ? "?month=" + encodeURIComponent(next) : ""));
            setMonth(next);
            setStatus("");
            setErrors([]);
            setConflictDetected(false);
            requestKey.current = "";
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
      {draft && (
        <>
          <nav className="section-nav" aria-label="設定段落">
            {SECTIONS.map(([id, label]) => (
              <a key={id} href={"#" + id}>
                {label}
              </a>
            ))}
          </nav>
          {errors.length > 0 && (
            <div
              ref={errorSummaryRef}
              tabIndex={-1}
              className="error-summary"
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
          <fieldset disabled={busy}>
            <legend>排班設定</legend>
            <BusinessSettings key={formKey} config={draft} change={edit} />
            <RoleSettings config={draft} change={edit} />
            <StaffSettings config={draft} change={edit} />
            <section id="section-bindings" aria-label="職務用途">
              <h2>職務用途</h2>
              <label>
                週六同分配對職務{" "}
                <select
                  value={draft.roleBindings.specialPairRoleId ?? ""}
                  onChange={event =>
                    edit({
                      ...draft,
                      roleBindings: {...draft.roleBindings, specialPairRoleId: event.target.value || null},
                    })
                  }
                >
                  <option value="">未指定</option>
                  {draft.roles.map(role => (
                    <option key={role.roleId} value={role.roleId}>
                      {role.name}
                    </option>
                  ))}
                </select>
              </label>
              <fieldset>
                <legend>允許回補的職務</legend>
                {draft.roles.map(role => (
                  <label key={role.roleId}>
                    <input
                      type="checkbox"
                      checked={draft.roleBindings.extraRoleIds.includes(role.roleId)}
                      onChange={event => {
                        const ids = new Set(draft.roleBindings.extraRoleIds);
                        if (event.target.checked) ids.add(role.roleId);
                        else ids.delete(role.roleId);
                        edit({...draft, roleBindings: {...draft.roleBindings, extraRoleIds: [...ids]}});
                      }}
                    />
                    {role.name}
                  </label>
                ))}
              </fieldset>
            </section>
            <div id="section-requests">
              <MonthlyRequests key={formKey} config={draft} change={edit} />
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
            <button type="button" onClick={save}>
              儲存全部設定
            </button>
          </fieldset>
        </>
      )}
      <p role="status">{status}</p>
    </>
  );
}
