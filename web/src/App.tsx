import {useEffect, useState} from "react";
import {createRoot} from "react-dom/client";
import {Settings} from "./Settings";
import {RunStatus} from "./RunStatus";
import "./style.css";

function matchRunId(pathname: string): string | null {
  const match = /^\/runs\/([^/]+)\/?$/.exec(pathname);
  if (!match) return null;
  try {
    return decodeURIComponent(match[1]);
  } catch {
    return match[1];
  }
}

function App() {
  const [pathname, setPathname] = useState(location.pathname);

  useEffect(() => {
    const onPopState = () => setPathname(location.pathname);
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  function navigate(to: string) {
    history.pushState(null, "", to);
    setPathname(new URL(to, location.origin).pathname);
    window.scrollTo(0, 0);
  }

  const runId = matchRunId(pathname);

  return (
    <>
      <header>
        <a
          href="/"
          onClick={event => {
            event.preventDefault();
            navigate("/");
          }}
        >
          診所排班
        </a>
        <span>本機工作空間</span>
      </header>
      <main>
        {pathname === "/settings" ? (
          <Settings onNavigate={navigate} />
        ) : runId ? (
          <RunStatus runId={runId} onNavigate={navigate} />
        ) : (
          <>
            <h1>診所排班</h1>
            <nav aria-label="排班設定">
              <a
                href="/settings"
                onClick={event => {
                  event.preventDefault();
                  navigate("/settings");
                }}
              >
                營業設定
              </a>
            </nav>
          </>
        )}
      </main>
    </>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
