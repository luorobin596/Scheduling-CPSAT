import {useEffect, useRef, useState} from "react";
import {BusinessSettings, businessError} from "./BusinessSettings";
import {RoleSettings} from "./RoleSettings";
import {StaffSettings} from "./StaffSettings";
import {MonthlyRequests, type Monthly} from "./MonthlyRequests";
import {ModeSettings, type Policy} from "./ModeSettings";

type Configuration = Monthly & {
  comfortPolicy: Policy,
  roleBindings: {extraRoleIds: string[], specialPairRoleId: string | null},
};
type Saved = {configurationId: string | null, configuration: Configuration};

export function Settings() {
  const [month, setMonth] = useState(new URLSearchParams(location.search).get("month") ?? "");
  const [saved, setSaved] = useState<Saved | null>(null);
  const [draft, setDraft] = useState<Configuration | null>(null);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const requestKey = useRef("");
  const dirty = draft !== saved?.configuration && draft !== null;

  useEffect(() => {
    const guard = (event: BeforeUnloadEvent) => { if (dirty) event.preventDefault(); };
    window.addEventListener("beforeunload", guard);
    return () => window.removeEventListener("beforeunload", guard);
  }, [dirty]);

  useEffect(() => {
    const abort = new AbortController();
    setSaved(null);
    setDraft(null);
    if (month) {
      fetch("/api/configuration?month=" + encodeURIComponent(month), {signal: abort.signal})
        .then(async response => {
          if (!response.ok) throw Error("讀取設定失敗");
          const {data} = await response.json();
          if (!abort.signal.aborted) { setSaved(data); setDraft(data.configuration); }
        }).catch(error => {if (!abort.signal.aborted) setStatus(error.message);});
    }
    return () => abort.abort();
  }, [month]);

  function edit(next: Configuration) {
    requestKey.current = "";
    setStatus("有未儲存的變更");
    setDraft(next);
  }

  async function save() {
    if (!draft || !saved || busy) return;
    const issue = businessError(draft);
    if (issue) { setStatus(issue); return; }
    setBusy(true);
    requestKey.current ||= crypto.randomUUID();
    try {
      const response = await fetch("/api/configuration", {
        method: "PUT", headers: {"Content-Type": "application/json", "Idempotency-Key": requestKey.current},
        body: JSON.stringify({baseConfigurationId: saved.configurationId, configuration: draft}),
      });
      const result = await response.json();
      if (!response.ok) {
        const details = result.error.details.map((d: {path: string, message: string}) => d.path + " " + d.message);
        throw Error([result.error.message, ...details].join(" · "));
      }
      setSaved(result.data);
      setDraft(result.data.configuration);
      requestKey.current = "";
      setStatus("已儲存全部設定");
    } catch (error) { setStatus(error instanceof Error ? error.message : "儲存失敗，請重試"); }
    finally { setBusy(false); }
  }

  return <>
    <h1>營業設定</h1>
    <label>排班月份 <input type="month" value={month} disabled={busy} onChange={event => {
      if (dirty && !confirm("放棄未儲存的設定並切換月份？")) return;
      const next = event.target.value;
      history.replaceState(null, "", "/settings" + (next ? "?month=" + next : ""));
      setMonth(next); setStatus(""); requestKey.current = "";
    }}/></label>
    {draft && <fieldset disabled={busy}>
      <legend>排班設定</legend>
      <BusinessSettings key={month} business={draft} change={next => edit({...draft,...next})}/>
      <RoleSettings config={draft} change={next => edit({...draft,...next})}/>
      <StaffSettings config={draft} change={next => edit({...draft,...next})}/>
      <h2>職務用途</h2>
      <label>週六同分配對職務 <select value={draft.roleBindings.specialPairRoleId ?? ""} onChange={event =>
        edit({...draft, roleBindings: {...draft.roleBindings, specialPairRoleId: event.target.value || null}})}>
        <option value="">未指定</option>
        {draft.roles.map(role => <option key={role.roleId} value={role.roleId}>{role.name}</option>)}
      </select></label>
      <fieldset><legend>允許回補的職務</legend>{draft.roles.map(role =>
        <label key={role.roleId}><input type="checkbox" checked={draft.roleBindings.extraRoleIds.includes(role.roleId)}
          onChange={event => {
            const ids = new Set(draft.roleBindings.extraRoleIds);
            if (event.target.checked) ids.add(role.roleId); else ids.delete(role.roleId);
            edit({...draft, roleBindings: {...draft.roleBindings, extraRoleIds: [...ids]}});
          }}/>{role.name}</label>)}</fieldset>
      <MonthlyRequests key={month} config={draft} change={next => edit({...draft,...next})}/>
      <ModeSettings policy={draft.comfortPolicy} change={next => edit({...draft,comfortPolicy:next})}/>
      <button type="button" onClick={save}>儲存全部設定</button>
    </fieldset>}
    <p role="status">{status}</p>
  </>;
}
