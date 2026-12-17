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
  user: AuthUser | null;
  guestSessionId: string;
  authEpoch: number;
  loginWithGoogle: (returnTo?: string) => void;
  logout: () => Promise<void>;
  refreshAuth: () => Promise<void>;
  requestHeaders: (extra?: Record<string, string>) => Record<string, string>;
};

const GUEST_SESSION_KEY = "clinic_guest_session_id_v1";
export const GUEST_DRAFT_KEY = "clinic_guest_draft_v1";
export const GUEST_SESSION_HEADER = "X-Guest-Session-Id";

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

function rotateGuestSessionId(): string {
  const next = makeUuid();
  try {
    window.sessionStorage.removeItem(GUEST_DRAFT_KEY);
    window.sessionStorage.setItem(GUEST_SESSION_KEY, next);
  } catch {
    // Ignore storage unavailability
  }
  return next;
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
    user: AuthUser | null;
  };
};

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({children}: {children: ReactNode}) {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [oauthConfigured, setOauthConfigured] = useState(false);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [guestSessionId, setGuestSessionId] = useState<string>(() => getOrCreateGuestSessionId());
  const [authEpoch, setAuthEpoch] = useState(0);

  const statusRef = useRef(status);
  statusRef.current = status;
  const guestSessionRef = useRef(guestSessionId);
  guestSessionRef.current = guestSessionId;

  const refreshAuth = useCallback(async () => {
    try {
      const response = await fetch("/api/auth/me", {cache: "no-store"});
      const body = (await response.json().catch(() => null)) as AuthMeResponse | null;
      if (response.ok && body?.data) {
        setOauthConfigured(Boolean(body.data.oauthConfigured));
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
    const target = `/api/auth/google/login?returnTo=${encodeURIComponent(returnTo)}`;
    window.location.assign(target);
  }, []);

  const logout = useCallback(async () => {
    try {
      await fetch("/api/auth/logout", {method: "POST"});
    } catch {
      // Best effort even if network hiccups
    }
    const nextGuestId = rotateGuestSessionId();
    setGuestSessionId(nextGuestId);
    setUser(null);
    setStatus("guest");
    setAuthEpoch(prev => prev + 1);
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
      user,
      guestSessionId,
      authEpoch,
      loginWithGoogle,
      logout,
      refreshAuth,
      requestHeaders,
    }),
    [status, oauthConfigured, user, guestSessionId, authEpoch, loginWithGoogle, logout, refreshAuth, requestHeaders],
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
