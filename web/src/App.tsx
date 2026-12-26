import {useEffect, useRef, useState} from "react";
import {createRoot} from "react-dom/client";
import {AccountMenu} from "./AccountMenu";
import {AuthProvider, useAuth} from "./auth";
import {ErrorBoundary} from "./ErrorBoundary";
import {PrivacyPage, TermsPage} from "./LegalPages";
import {RunStatus} from "./RunStatus";
import {ScheduleView} from "./ScheduleView";
import {Settings} from "./Settings";
import {StaffingGuide} from "./StaffingGuide";
import "./style.css";

function matchParam(pathname: string, prefix: string): string | null {
  const regex = new RegExp(`^/${prefix}/([^/]+)/?$`);
  const match = regex.exec(pathname);
  if (!match) return null;
  try {
    return decodeURIComponent(match[1]);
  } catch {
    return match[1];
  }
}

function readLocation(): {pathname: string; search: string} {
  return {pathname: location.pathname, search: location.search};
}

function AppShell() {
  const [loc, setLoc] = useState(readLocation);
  const {
    status,
    oauthConfigured,
    supportEmail,
    user,
    authEpoch,
    accountDeletedBanner,
    dismissAccountDeletedBanner,
    loginWithGoogle,
    logout,
  } = useAuth();
  const [loggingOut, setLoggingOut] = useState(false);
  const [logoutError, setLogoutError] = useState("");
  const prevStatusRef = useRef(status);

  useEffect(() => {
    const onPopState = () => setLoc(readLocation());
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  function navigate(to: string) {
    history.pushState(null, "", to);
    const parsed = new URL(to, location.origin);
    setLoc({pathname: parsed.pathname, search: parsed.search});
    window.scrollTo(0, 0);
  }

  // When transitioning from authenticated -> guest (logout, 401, or cross-tab account deletion),
  // redirect tabs viewing protected /runs/* or /schedules/* views back to /settings.
  useEffect(() => {
    const prevStatus = prevStatusRef.current;
    prevStatusRef.current = status;
    if (prevStatus === "authenticated" && status === "guest") {
      if (matchParam(loc.pathname, "runs") !== null || matchParam(loc.pathname, "schedules") !== null) {
        navigate("/settings");
      }
    }
  }, [status, loc.pathname]);

  async function handleLogout() {
    if (loggingOut) return;
    setLoggingOut(true);
    setLogoutError("");
    try {
      const result = await logout();
      if (result.ok) {
        navigate("/settings");
      } else {
        setLogoutError(result.message ?? "登出失敗，請稍後再試");
      }
    } finally {
      setLoggingOut(false);
    }
  }

  const {pathname, search} = loc;
  const runId = matchParam(pathname, "runs");
  const scheduleRunId = matchParam(pathname, "schedules");
  const isSchedules = pathname === "/schedules" || pathname === "/schedules/" || scheduleRunId !== null;
  const isStaffingGuide = pathname === "/staffing-guide" || pathname === "/staffing-guide/";
  const isPrivacy = pathname === "/privacy" || pathname === "/privacy/";
  const isTerms = pathname === "/terms" || pathname === "/terms/";
  const isSettings = runId === null && !isSchedules && !isStaffingGuide && !isPrivacy && !isTerms;
  const urlMonth = new URLSearchParams(search).get("month");

  return (
    <div className="app-shell">
      <header>
        <nav className="header-nav" aria-label="主要導覽">
          <a
            href="/settings"
            aria-current={isSettings ? "page" : undefined}
            onClick={event => {
              event.preventDefault();
              if (!isSettings) navigate("/settings");
            }}
          >
            排班設定
          </a>
          <a
            href="/schedules"
            aria-current={isSchedules ? "page" : undefined}
            onClick={event => {
              event.preventDefault();
              navigate("/schedules");
            }}
          >
            月班表與版本
          </a>
          <a
            href="/staffing-guide"
            aria-current={isStaffingGuide ? "page" : undefined}
            onClick={event => {
              event.preventDefault();
              if (!isStaffingGuide) navigate("/staffing-guide");
            }}
          >
            建議人數
          </a>
        </nav>
        <div className="header-auth" aria-label="帳號登入狀態">
          {status === "loading" ? (
            <span className="auth-status-text">載入帳號狀態…</span>
          ) : status === "authenticated" && user ? (
            <AccountMenu
              loggingOut={loggingOut}
              onLogout={handleLogout}
              onDeleted={() => navigate("/settings")}
            />
          ) : (
            <button
              type="button"
              className="header-auth-btn"
              disabled={!oauthConfigured}
              title={oauthConfigured ? "使用 Google 帳號登入並保存診所設定與歷史班表" : "伺服器尚未設定 Google OAuth 憑證"}
              onClick={() => {
                const returnTo =
                  pathname === "/runs" || pathname.startsWith("/runs/") ? "/settings" : pathname + search;
                loginWithGoogle(returnTo);
              }}
            >
              使用 Google 帳號登入
            </button>
          )}
        </div>
      </header>
      <main>
        {accountDeletedBanner && (
          <div role="status" className="account-deleted-banner">
            <span>帳號與所有排班資料已永久刪除。</span>
            <button type="button" className="banner-dismiss-btn" onClick={dismissAccountDeletedBanner}>
              關閉
            </button>
          </div>
        )}
        {logoutError && (
          <div role="alert" className="error-summary">
            {logoutError}
          </div>
        )}
        <ErrorBoundary resetKey={`${pathname}${search}-${authEpoch}`} onReturnToSettings={() => navigate("/settings")}>
          {runId ? (
            <RunStatus key={`${authEpoch}-${runId}`} runId={runId} onNavigate={navigate} />
          ) : isSchedules ? (
            <ScheduleView key={authEpoch} initialRunId={scheduleRunId} urlMonth={urlMonth} onNavigate={navigate} />
          ) : isStaffingGuide ? (
            <StaffingGuide />
          ) : isPrivacy ? (
            <PrivacyPage supportEmail={supportEmail} />
          ) : isTerms ? (
            <TermsPage supportEmail={supportEmail} />
          ) : (
            <Settings key={authEpoch} onNavigate={navigate} />
          )}
        </ErrorBoundary>
      </main>
      <footer className="site-footer" aria-label="法律資訊與聯絡">
        <a
          href="/privacy"
          onClick={event => {
            event.preventDefault();
            navigate("/privacy");
          }}
        >
          隱私權政策
        </a>
        <a
          href="/terms"
          onClick={event => {
            event.preventDefault();
            navigate("/terms");
          }}
        >
          服務條款
        </a>
        <a href={`mailto:${supportEmail}`}>問題回報與聯絡</a>
      </footer>
    </div>
  );
}

function App() {
  return (
    <ErrorBoundary>
      <AuthProvider>
        <AppShell />
      </AuthProvider>
    </ErrorBoundary>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
