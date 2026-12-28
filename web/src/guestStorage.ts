import type {RunView} from "./runs";

const key = "clinic_guest_sync_runs_v1";
export type GuestResult = {runView: RunView; reportHtml: string | null};
let fallback: GuestResult[] | null = null;

export function guestStorageFull() { return fallback !== null; }

export function guestRuns(): GuestResult[] {
  if (fallback) return fallback;
  try {
    const rows = JSON.parse(sessionStorage.getItem(key) ?? "[]");
    return Array.isArray(rows) ? rows.filter(row => row?.runView?.runId).slice(0, 3) : [];
  } catch {
    return [];
  }
}

export function saveGuestResult({runView, reportHtml}: GuestResult) {
  const rows = [{runView, reportHtml}, ...guestRuns().filter(row => row.runView.runId !== runView.runId)].slice(0, 3);
  while (rows.length) {
    try {
      sessionStorage.setItem(key, JSON.stringify(rows));
      fallback = null;
      return;
    } catch {
      if (rows.length === 1) {
        fallback = rows;
        return;
      }
      rows.pop();
    }
  }
}

export function clearGuestResults() {
  fallback = null;
  try { sessionStorage.removeItem(key); } catch { /* Browser storage disabled */ }
}

window.addEventListener("pagehide", event => {
  if (!event.persisted) clearGuestResults();
});
