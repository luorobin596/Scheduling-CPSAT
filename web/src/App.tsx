import {createRoot} from "react-dom/client";
import {Settings} from "./Settings";
import "./style.css";

function App() {
  return <>
    <header><a href="/">診所排班</a><span>本機工作空間</span></header>
    <main>
      {location.pathname === "/settings" ? <Settings/> : <>
        <h1>診所排班</h1>
        <nav aria-label="排班設定"><a href="/settings">營業設定</a></nav>
      </>}
    </main>
  </>;
}
createRoot(document.getElementById("root")!).render(<App/>);
