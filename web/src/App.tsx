import {useEffect, useState} from "react";
import {createRoot} from "react-dom/client";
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

function App() {
  const [loc, setLoc] = useState(readLocation);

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
        <span>本機工作空間</span>
      </header>
      <main>
        {runId ? (
          <RunStatus runId={runId} onNavigate={navigate} />
        ) : isSchedules ? (
          <ScheduleView initialRunId={scheduleRunId} urlMonth={urlMonth} onNavigate={navigate} />
        ) : isStaffingGuide ? (
          <StaffingGuide />
        ) : (
          <Settings onNavigate={navigate} />
        )}
      </main>
    </>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
