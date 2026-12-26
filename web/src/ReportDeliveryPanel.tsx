import {useEffect, useRef, useState, type FormEvent} from "react";
import {notifyIfUnauthorized} from "./auth";
import {deliveryStateLabel, type DeliveryItem, type ReportSummary} from "./runs";

type DeliveryEnvelope = {
  data?: DeliveryItem;
  error?: {code?: string; message?: string};
};

type DeliveryListEnvelope = {
  data?: {items: DeliveryItem[]};
  error?: {code?: string; message?: string};
};

type Props = {
  report: ReportSummary;
  formatCreatedAt: (iso: string) => string;
};

function makeIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `deliv-${crypto.randomUUID()}`;
  }
  return `deliv-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function mergeDeliveries(existing: DeliveryItem[], incoming: DeliveryItem[]): DeliveryItem[] {
  const byId = new Map<string, DeliveryItem>();
  for (const item of existing) byId.set(item.deliveryId, item);
  for (const item of incoming) byId.set(item.deliveryId, item);
  return Array.from(byId.values()).sort((a, b) =>
    a.createdAt === b.createdAt ? a.deliveryId.localeCompare(b.deliveryId) : a.createdAt.localeCompare(b.createdAt),
  );
}

/**
 * Isolated per-report delivery form & history panel.
 * Mount with key={report.reportId} so switching versions cleanly resets all transient delivery state
 * and avoids re-rendering the full monthly schedule table during typing or 500ms status polling.
 */
export function ReportDeliveryPanel({report, formatCreatedAt}: Props) {
  const reportId = report.reportId;
  const isReportReady = report.htmlState === "READY";

  const [deliveries, setDeliveries] = useState<DeliveryItem[]>([]);
  const [deliveriesLoading, setDeliveriesLoading] = useState(false);
  const [recipientInput, setRecipientInput] = useState("");
  const [deliveryBusy, setDeliveryBusy] = useState(false);
  const [deliveryError, setDeliveryError] = useState("");
  const [deliveryNotice, setDeliveryNotice] = useState("");

  const mountedRef = useRef(true);
  const deliveryInFlightRef = useRef(false);
  const historyAbortRef = useRef<AbortController | null>(null);
  const actionAbortRef = useRef<AbortController | null>(null);
  const pendingKeyRef = useRef<{reportId: string; recipient: string; key: string} | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      historyAbortRef.current?.abort();
      actionAbortRef.current?.abort();
    };
  }, []);

  // Fetch read-only delivery history for this reportId (never creates delivery intents!)
  useEffect(() => {
    const abort = new AbortController();
    historyAbortRef.current = abort;
    setDeliveriesLoading(true);
    fetch(`/api/reports/${encodeURIComponent(reportId)}/deliveries`, {signal: abort.signal})
      .then(async response => {
        if (notifyIfUnauthorized(response)) return;
        const body = (await response.json().catch(() => null)) as DeliveryListEnvelope | null;
        if (abort.signal.aborted || !mountedRef.current) return;
        if (response.ok && body?.data) {
          // Merge by deliveryId so an in-flight initial GET never clobbers a freshly accepted delivery!
          setDeliveries(prev => mergeDeliveries(prev, body.data!.items));
        }
      })
      .catch(() => {
        // Ignore transient initial fetch error
      })
      .finally(() => {
        if (!abort.signal.aborted && mountedRef.current) {
          setDeliveriesLoading(false);
        }
      });
    return () => abort.abort();
  }, [reportId]);

  // Poll delivery history ONLY while at least one delivery for this report is QUEUED or SENDING
  const hasPendingDelivery = deliveries.some(
    d => d.reportId === reportId && (d.state === "QUEUED" || d.state === "SENDING"),
  );

  useEffect(() => {
    if (!hasPendingDelivery) {
      return;
    }
    let active = true;
    let timer: number | undefined;
    let currentAbort: AbortController | null = null;

    const scheduleNext = () => {
      if (!active || !mountedRef.current) return;
      timer = window.setTimeout(() => {
        if (!active || !mountedRef.current) return;
        currentAbort = new AbortController();
        fetch(`/api/reports/${encodeURIComponent(reportId)}/deliveries`, {signal: currentAbort.signal})
          .then(async response => {
            if (!active || !mountedRef.current) return;
            if (notifyIfUnauthorized(response)) return;
            if (response.status === 404 || response.status === 403) return;
            if (!response.ok) {
              scheduleNext();
              return;
            }
            const body = (await response.json().catch(() => null)) as DeliveryListEnvelope | null;
            if (!active || !mountedRef.current || !body?.data) {
              if (active && mountedRef.current) scheduleNext();
              return;
            }
            const items = body.data.items;
            setDeliveries(items);
            if (items.some(d => d.state === "QUEUED" || d.state === "SENDING")) {
              scheduleNext();
            }
          })
          .catch(() => {
            if (active && mountedRef.current) scheduleNext();
          });
      }, 500);
    };

    scheduleNext();
    return () => {
      active = false;
      if (timer !== undefined) window.clearTimeout(timer);
      currentAbort?.abort();
    };
  }, [hasPendingDelivery, reportId]);

  async function handleSendDelivery(event: FormEvent) {
    event.preventDefault();
    if (deliveryInFlightRef.current) return;
    const trimmed = recipientInput.trim();
    if (!trimmed) {
      setDeliveryError("請輸入收件人信箱");
      setDeliveryNotice("");
      return;
    }

    // Reuse pending Idempotency-Key for same (reportId, recipient) on transient 5xx/network retry;
    // fresh key for every new explicit delivery intent.
    let key: string;
    if (
      pendingKeyRef.current &&
      pendingKeyRef.current.reportId === reportId &&
      pendingKeyRef.current.recipient === trimmed
    ) {
      key = pendingKeyRef.current.key;
    } else {
      key = makeIdempotencyKey();
      pendingKeyRef.current = {reportId, recipient: trimmed, key};
    }

    deliveryInFlightRef.current = true;
    actionAbortRef.current?.abort();
    const abort = new AbortController();
    actionAbortRef.current = abort;
    setDeliveryBusy(true);
    setDeliveryError("");
    setDeliveryNotice("");

    try {
      const response = await fetch(`/api/reports/${encodeURIComponent(reportId)}/deliveries`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Idempotency-Key": key,
        },
        body: JSON.stringify({recipient: trimmed}),
        signal: abort.signal,
      });
      if (notifyIfUnauthorized(response)) return;
      const body = (await response.json().catch(() => null)) as DeliveryEnvelope | null;
      if (abort.signal.aborted || !mountedRef.current) return;
      if (!response.ok || !body?.data) {
        // Keep key on 503/5xx so user retry replays safely; clear key on deterministic 4xx rejections.
        if (response.status >= 400 && response.status < 500) {
          pendingKeyRef.current = null;
        }
        setDeliveryError(body?.error?.message ?? "發起寄送失敗，請稍後再試");
        return;
      }
      // Accepted (202): clear pending key so a future explicit send creates a new distinct intent!
      pendingKeyRef.current = null;
      historyAbortRef.current?.abort();
      const accepted = body.data;
      setDeliveries(prev => mergeDeliveries(prev, [accepted]));
      setDeliveryNotice(`已排入寄送至 ${accepted.recipient}（對應結果 ${accepted.resultId.slice(0, 8)}）`);
    } catch {
      if (!abort.signal.aborted && mountedRef.current) {
        setDeliveryError("連線失敗，無法確認是否已受理；再次點擊寄送將沿用相同請求識別，不會重複寄出");
      }
    } finally {
      deliveryInFlightRef.current = false;
      if (!abort.signal.aborted && mountedRef.current) {
        setDeliveryBusy(false);
      }
    }
  }

  return (
    <>
      {isReportReady && (
        <section className="delivery-box" aria-label="寄送本版報告">
          <h4>寄送表格式班表郵件（同版凍結報告）</h4>
          <form className="action-bar" onSubmit={handleSendDelivery}>
            <label>
              收件人信箱{" "}
              <input
                type="email"
                value={recipientInput}
                onChange={event => setRecipientInput(event.target.value)}
                placeholder="manager@clinic.example"
                required
              />
            </label>
            <button type="submit" disabled={deliveryBusy}>
              {deliveryBusy ? "正在排入寄送…" : "寄送本版報告"}
            </button>
          </form>
          {deliveryNotice && (
            <p role="status" className="confirm-note">
              {deliveryNotice}
            </p>
          )}
          {deliveryError && (
            <p role="alert" className="error-summary">
              {deliveryError}
            </p>
          )}
        </section>
      )}

      <section className="delivery-history" aria-label="本版寄送紀錄">
        <h4>本版寄送紀錄（共 {deliveries.length} 筆）</h4>
        {deliveriesLoading && deliveries.length === 0 && (
          <p role="status" className="schedule-meta">
            正在載入本版寄送紀錄…
          </p>
        )}
        {!deliveriesLoading && deliveries.length === 0 && (
          <p className="schedule-meta">
            此版本尚無寄送紀錄（單純檢視網頁報告或列印／另存 PDF 不會建立寄送意圖）。
          </p>
        )}
        {deliveries.length > 0 && (
          <ul className="delivery-list">
            {deliveries.map(d => (
              <li key={d.deliveryId} className="delivery-item" data-delivery-id={d.deliveryId}>
                <div>
                  <strong>{d.recipient}</strong> ·{" "}
                  <span className={`report-badge delivery-badge-${d.state}`}>
                    {deliveryStateLabel(d.state)}
                  </span>{" "}
                  · 對應結果 <code>{d.resultId.slice(0, 8)}</code> ·{" "}
                  <span className="version-time">
                    建立：{formatCreatedAt(d.createdAt)}
                    {d.sentAt ? ` · 寄出：${formatCreatedAt(d.sentAt)}` : ""}
                  </span>
                </div>
                {d.state === "UNKNOWN" && (
                  <p className="warning-banner">
                    此筆寄送狀態不明（{d.error?.message ?? d.error?.code ?? "回應中斷"}）：郵件可能已由伺服器接受，系統不會自動補寄；請先確認收件匣後，再決定是否手動重新寄送。
                  </p>
                )}
                {d.state === "FAILED" && (d.error?.message || d.error?.code) && (
                  <p className="error-summary">
                    寄送失敗：{d.error?.message ?? d.error?.code}
                  </p>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
    </>
  );
}
