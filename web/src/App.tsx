import {useEffect, useState} from "react";
import {createRoot} from "react-dom/client";
import {AuthProvider, useAuth} from "./auth";
import {Settings} from "./Settings";
import {RunStatus} from "./RunStatus";
import {ScheduleView} from "./ScheduleView";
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
  const {status, oauthConfigured, user, authEpoch, loginWithGoogle, logout} = useAuth();
  const [loggingOut, setLoggingOut] = useState(false);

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

  async function handleLogout() {
    if (loggingOut) return;
    setLoggingOut(true);
    try {
      await logout();
      navigate("/settings");
    } finally {
      setLoggingOut(false);
    }
  }

  const {pathname, search} = loc;
  const runId = matchParam(pathname, "runs");
  const scheduleRunId = matchParam(pathname, "schedules");
  const isSchedules = pathname === "/schedules" || pathname === "/schedules/" || scheduleRunId !== null;
  const isStaffingGuide = pathname === "/staffing-guide" || pathname === "/staffing-guide/";
  const isSettings = runId === null && !isSchedules && !isStaffingGuide;
  const urlMonth = new URLSearchParams(search).get("month");

  return (
    <>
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
            <>
              <span className="auth-user-label" title={user.email}>
                {user.name ? `${user.name}（${user.email}）` : user.email}
              </span>
              <button
                type="button"
                className="header-auth-btn"
                disabled={loggingOut}
                onClick={() => void handleLogout()}
              >
                {loggingOut ? "登出中…" : "登出"}
              </button>
            </>
          ) : (
            <button
              type="button"
              className="header-auth-btn"
              disabled={!oauthConfigured}
              title={oauthConfigured ? "使用 Google 帳號登入並保存診所設定與歷史班表" : "伺服器尚未設定 Google OAuth 憑證"}
              onClick={() => loginWithGoogle(pathname + search)}
            >
              使用 Google 帳號登入
            </button>
          )}
        </div>
      </header>
      <main>
        {runId ? (
          <RunStatus key={`${authEpoch}-${runId}`} runId={runId} onNavigate={navigate} />
        ) : isSchedules ? (
          <ScheduleView key={authEpoch} initialRunId={scheduleRunId} urlMonth={urlMonth} onNavigate={navigate} />
        ) : isStaffingGuide ? (
          <StaffingGuide />
        ) : (
          <Settings key={authEpoch} onNavigate={navigate} />
        )}
      </main>
    </>
  );
}

function App() {
  return (
    <AuthProvider>
      <AppShell />
    </AuthProvider>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
