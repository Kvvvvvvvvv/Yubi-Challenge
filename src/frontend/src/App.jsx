import { useEffect, useState } from "react";
import Dashboard from "./pages/Dashboard.jsx";
import AuditExplorer from "./pages/AuditExplorer.jsx";
import AuditDetail from "./pages/AuditDetail.jsx";
import Analytics from "./pages/Analytics.jsx";
import Health from "./pages/Health.jsx";
import Evaluate from "./pages/Evaluate.jsx";
import Policies from "./pages/Policies.jsx";

const NAV = [
  { path: "dashboard", label: "Dashboard", icon: "M3 13h8V3H3v10zm0 8h8v-6H3v6zm10 0h8V11h-8v10zm0-18v6h8V3h-8z" },
  { path: "audits", label: "Audit Explorer", icon: "M15.5 14h-.79l-.28-.27A6.47 6.47 0 0016 9.5 6.5 6.5 0 109.5 16c1.61 0 3.09-.59 4.23-1.57l.27.28v.79l5 4.99L20.49 19l-4.99-5zm-6 0C7.01 14 5 11.99 5 9.5S7.01 5 9.5 5 14 7.01 14 9.5 11.99 14 9.5 14z" },
  { path: "analytics", label: "Analytics", icon: "M5 9.2h3V19H5V9.2zM10.6 5h2.8v14h-2.8V5zm5.6 8H19v6h-2.8v-6z" },
  { path: "evaluate", label: "Live Evaluate", icon: "M8 5v14l11-7z" },
  { path: "policies", label: "Policies", icon: "M14 2H6c-1.1 0-2 .9-2 2v16c0 1.1.9 2 2 2h12c1.1 0 2-.9 2-2V8l-6-6zm2 16H8v-2h8v2zm0-4H8v-2h8v2zm-3-5V3.5L18.5 9H13z" },
  { path: "health", label: "System Health", icon: "M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z" },
];

function parseHash() {
  const h = window.location.hash.replace(/^#\/?/, "") || "dashboard";
  const [path, query = ""] = h.split("?");
  const parts = path.split("/");
  return { parts, query: Object.fromEntries(new URLSearchParams(query)) };
}

export function navigate(to) {
  window.location.hash = `#/${to}`;
}

export default function App() {
  const [route, setRoute] = useState(parseHash());
  useEffect(() => {
    const onHash = () => setRoute(parseHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const [page, id] = route.parts;
  let content;
  if (page === "audits" && id) content = <AuditDetail id={id} />;
  else if (page === "audits") content = <AuditExplorer initial={route.query} />;
  else if (page === "analytics") content = <Analytics />;
  else if (page === "health") content = <Health />;
  else if (page === "evaluate") content = <Evaluate />;
  else if (page === "policies") content = <Policies />;
  else content = <Dashboard />;

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <svg viewBox="0 0 32 32" width="30" height="30" aria-hidden="true">
            <rect width="32" height="32" rx="8" fill="#0b1220" />
            <path d="M8 16h3.5l2.2-6.5 4.6 13 2.2-6.5H24" stroke="#38bdf8" strokeWidth="2.4" fill="none"
              strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <div>
            <div className="brand-name">VoiceGuard</div>
            <div className="brand-sub">Agent Safety Audit</div>
          </div>
        </div>
        <nav>
          {NAV.map((n) => (
            <a key={n.path} href={`#/${n.path}`} className={`nav-item ${page === n.path || (!page && n.path === "dashboard") ? "active" : ""}`}>
              <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d={n.icon} fill="currentColor" /></svg>
              {n.label}
            </a>
          ))}
        </nav>
        <div className="sidebar-foot">
          <a href="/docs" target="_blank" rel="noreferrer">OpenAPI docs ↗</a>
          <div className="muted small">Problem Statement 4 · Yubi</div>
        </div>
      </aside>
      <main className="main">{content}</main>
    </div>
  );
}
