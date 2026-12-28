import {clearGuestResults} from "./guestStorage";
import {createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode} from "react";

export type AuthUser = {
  userId: string;
  workspaceId: string;
  email: string;
  name: string | null;
  pictureUrl: string | null;
};

export type AuthStatus = "loading" | "authenticated" | "guest";

export type AuthContextValue = {
  status: AuthStatus;
  oauthConfigured: boolean;
  emailDeliveryEnabled: boolean;
  guestSyncMode: boolean;
  turnstileSiteKey: string;
  guestSchedulingEnabled: boolean;
  supportEmail: string;
  user: AuthUser | null;
  guestSessionId: string;
  authEpoch: number;
  accountDeletedBanner: boolean;
  dismissAccountDeletedBanner: () => void;
  loginWithGoogle: (returnTo?: string) => void;
  logout: () => Promise<{ok: boolean; message?: string}>;
  deleteAccount: () => Promise<{ok: boolean; message?: string}>;
  rotateGuestSessionId: () => string;
  handleUnauthorized: () => void;
  refreshAuth: () => Promise<void>;
  requestHeaders: (extra?: Record<string, string>) => Record<string, string>;
};

const DEFAULT_SUPPORT_EMAIL =
  (import.meta as ImportMeta & {env?: Record<string, string | undefined>}).env?.VITE_SUPPORT_EMAIL?.trim() ||
  "support@clinic-scheduling.example";

const GUEST_SESSION_KEY = "clinic_guest_session_id_v1";
export const GUEST_DRAFT_KEY = "clinic_guest_draft_v1";
export const GUEST_SESSION_HEADER = "X-Guest-Session-Id";
const AUTH_SYNC_STORAGE_KEY = "clinic_auth_sync_v1";
const UNAUTHORIZED_EVENT = "clinic:unauthorized";

export function notifyIfUnauthorized(response: Response): boolean {
  if (response.status === 401) {
    window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT));
    return true;
  }
  return false;
}

function makeUuid(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, ch => {
    const r = (Math.random() * 16) | 0;
    const v = ch === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

function getOrCreateGuestSessionId(): string {
  try {
    const existing = window.sessionStorage.getItem(GUEST_SESSION_KEY);
    if (existing && /^[0-9a-f-]{36}$/i.test(existing)) {
      return existing;
    }
    const created = makeUuid();
    window.sessionStorage.setItem(GUEST_SESSION_KEY, created);
    return created;
  } catch {
    return makeUuid();
  }
}

function writeFreshGuestSessionId(): string {
  const next = makeUuid();
  try {
    window.sessionStorage.removeItem(GUEST_DRAFT_KEY);
    window.sessionStorage.setItem(GUEST_SESSION_KEY, next);
  } catch {
    // Ignore storage unavailability
  }
  return next;
}

function broadcastAuthEvent(type: "logout" | "deleted") {
  try {
    window.localStorage.setItem(AUTH_SYNC_STORAGE_KEY, JSON.stringify({type, ts: Date.now(), nonce: Math.random()}));
  } catch {
    // Ignore storage errors (private mode / quota)
  }
}

/** Return next month (n+1) in YYYY-MM according to Asia/Taipei timezone. */
export function getDefaultNextMonth(now: Date = new Date()): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Taipei",
    year: "numeric",
    month: "2-digit",
  }).formatToParts(now);
  const year = Number(parts.find(p => p.type === "year")?.value ?? now.getFullYear());
  const month = Number(parts.find(p => p.type === "month")?.value ?? now.getMonth() + 1);
  const nextYear = month === 12 ? year + 1 : year;
  const nextMonth = month === 12 ? 1 : month + 1;
  return `${String(nextYear).padStart(4, "0")}-${String(nextMonth).padStart(2, "0")}`;
}

type AuthMeResponse = {
  data?: {
    authenticated: boolean;
    oauthConfigured: boolean;
    features?: {
      emailDeliveryEnabled?: boolean;
      guestSyncMode?: boolean;
      turnstileSiteKey?: string;
      guestSchedulingEnabled?: boolean;
    };
    supportEmail?: string;
    user: AuthUser | null;
  };
};

type DeleteAccountResponse = {
  data?: {deleted?: boolean};
  error?: {code?: string; message?: string};
};

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({children}: {children: ReactNode}) {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [oauthConfigured, setOauthConfigured] = useState(false);
  const [emailDeliveryEnabled, setEmailDeliveryEnabled] = useState(false);
  const [guestSyncMode, setGuestSyncMode] = useState(false);
  const [turnstileSiteKey, setTurnstileSiteKey] = useState("");
  const [guestSchedulingEnabled, setGuestSchedulingEnabled] = useState(true);
  const [supportEmail, setSupportEmail] = useState(DEFAULT_SUPPORT_EMAIL);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [guestSessionId, setGuestSessionId] = useState<string>(() => getOrCreateGuestSessionId());
  const [authEpoch, setAuthEpoch] = useState(0);
  const [accountDeletedBanner, setAccountDeletedBanner] = useState(false);

  const statusRef = useRef(status);
  statusRef.current = status;
  const guestSessionRef = useRef(guestSessionId);
  guestSessionRef.current = guestSessionId;

  const rotateGuestSessionId = useCallback((): string => {
    const next = writeFreshGuestSessionId();
    guestSessionRef.current = next;
    setGuestSessionId(next);
    return next;
  }, []);

  const resetToGuest = useCallback(
    ({showDeletedBanner = false, broadcast}: {showDeletedBanner?: boolean; broadcast?: "logout" | "deleted"}) => {
      clearGuestResults();
      rotateGuestSessionId();
      setUser(null);
      setStatus("guest");
      if (showDeletedBanner) {
        setAccountDeletedBanner(true);
      }
      setAuthEpoch(prev => prev + 1);
      if (broadcast) {
        broadcastAuthEvent(broadcast);
      }
    },
    [rotateGuestSessionId],
  );

  const handleUnauthorized = useCallback(() => {
    if (statusRef.current !== "authenticated") return;
    resetToGuest({broadcast: "logout"});
  }, [resetToGuest]);

  const refreshAuth = useCallback(async () => {
    try {
      const response = await fetch("/api/auth/me", {cache: "no-store"});
      const body = (await response.json().catch(() => null)) as AuthMeResponse | null;
      if (response.ok && body?.data) {
        setOauthConfigured(Boolean(body.data.oauthConfigured));
        setEmailDeliveryEnabled(Boolean(body.data.features?.emailDeliveryEnabled));
        setGuestSyncMode(Boolean(body.data.features?.guestSyncMode));
        setTurnstileSiteKey(body.data.features?.turnstileSiteKey ?? "");
        setGuestSchedulingEnabled(body.data.features?.guestSchedulingEnabled !== false);
        if (typeof body.data.supportEmail === "string" && body.data.supportEmail.trim()) {
          setSupportEmail(body.data.supportEmail.trim());
        }
        if (body.data.authenticated && body.data.user) {
          setUser(body.data.user);
          setStatus("authenticated");
          return;
        }
      }
      setUser(null);
      setStatus("guest");
    } catch {
      setUser(null);
      setStatus("guest");
    }
  }, []);

  useEffect(() => {
    void refreshAuth();
  }, [refreshAuth]);

  // Listen for global 401 notifications from API calls across pages
  useEffect(() => {
    const onUnauthorized = () => handleUnauthorized();
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, [handleUnauthorized]);

  // Sync logout / account deletion across open tabs via localStorage storage event
  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      if (event.key !== AUTH_SYNC_STORAGE_KEY || !event.newValue) return;
      if (statusRef.current !== "authenticated") return;
      try {
        const parsed = JSON.parse(event.newValue) as {type?: string};
        resetToGuest({showDeletedBanner: parsed.type === "deleted"});
      } catch {
        resetToGuest({});
      }
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, [resetToGuest]);

  // Clear server-side RAM guest runs/reports when the tab actually closes (pagehide without bfcache)
  useEffect(() => {
    const handlePageHide = (event: PageTransitionEvent) => {
      if (event.persisted || statusRef.current !== "guest") {
        return;
      }
      const sid = guestSessionRef.current;
      if (!sid) return;
      const payload = JSON.stringify({guestSessionId: sid});
      if (typeof navigator !== "undefined" && typeof navigator.sendBeacon === "function") {
        navigator.sendBeacon("/api/guest/session/clear", new Blob([payload], {type: "application/json"}));
      } else {
        void fetch("/api/guest/session/clear", {
          method: "POST",
          headers: {"Content-Type": "application/json", [GUEST_SESSION_HEADER]: sid},
          body: payload,
          keepalive: true,
        });
      }
    };
    window.addEventListener("pagehide", handlePageHide);
    return () => window.removeEventListener("pagehide", handlePageHide);
  }, []);

  const loginWithGoogle = useCallback((returnTo = "/settings") => {
    setAccountDeletedBanner(false);
    const target = `/api/auth/google/login?returnTo=${encodeURIComponent(returnTo)}`;
    window.location.assign(target);
  }, []);

  const logout = useCallback(async (): Promise<{ok: boolean; message?: string}> => {
    try {
      const response = await fetch("/api/auth/logout", {method: "POST"});
      if (response.ok || response.status === 401) {
        resetToGuest({broadcast: "logout"});
        return {ok: true};
      }
      return {ok: false, message: "登出失敗，請稍後再試"};
    } catch {
      return {ok: false, message: "網路連線失敗，未能完成登出，請稍後再試"};
    }
  }, [resetToGuest]);

  const deleteAccount = useCallback(async (): Promise<{ok: boolean; message?: string}> => {
    try {
      const response = await fetch("/api/auth/account", {method: "DELETE"});
      const body = (await response.json().catch(() => null)) as DeleteAccountResponse | null;
      if (response.status === 401) {
        resetToGuest({showDeletedBanner: false, broadcast: "logout"});
        return {ok: false, message: "登入階段已過期，系統未能完成刪除，請重新登入後再執行刪除"};
      }
      if (!response.ok || !body?.data?.deleted) {
        return {ok: false, message: body?.error?.message ?? "刪除帳號失敗，請稍後再試"};
      }
      resetToGuest({showDeletedBanner: true, broadcast: "deleted"});
      return {ok: true};
    } catch {
      return {ok: false, message: "網路連線失敗，未能完成帳號刪除，請稍後再試"};
    }
  }, [resetToGuest]);

  const dismissAccountDeletedBanner = useCallback(() => {
    setAccountDeletedBanner(false);
  }, []);

  const requestHeaders = useCallback(
    (extra: Record<string, string> = {}): Record<string, string> => {
      if (statusRef.current === "authenticated") {
        return {...extra};
      }
      return {[GUEST_SESSION_HEADER]: guestSessionRef.current, ...extra};
    },
    [],
  );

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      oauthConfigured,
      emailDeliveryEnabled,
      guestSyncMode,
      turnstileSiteKey,
      guestSchedulingEnabled,
      supportEmail,
      user,
      guestSessionId,
      authEpoch,
      accountDeletedBanner,
      dismissAccountDeletedBanner,
      loginWithGoogle,
      logout,
      deleteAccount,
      rotateGuestSessionId,
      handleUnauthorized,
      refreshAuth,
      requestHeaders,
    }),
    [
      status,
      oauthConfigured,
      emailDeliveryEnabled,
      guestSyncMode,
      turnstileSiteKey,
      guestSchedulingEnabled,
      supportEmail,
      user,
      guestSessionId,
      authEpoch,
      accountDeletedBanner,
      dismissAccountDeletedBanner,
      loginWithGoogle,
      logout,
      deleteAccount,
      rotateGuestSessionId,
      handleUnauthorized,
      refreshAuth,
      requestHeaders,
    ],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return ctx;
}
