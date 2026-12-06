import { useEffect, useState } from "react";
import { API_BASE_URL, apiClient } from "../api/client.js";

const NAV_ITEMS = [
  { id: "overview", label: "Overview", hash: "#/overview" },
  { id: "calls", label: "Calls", hash: "#/calls" },
  { id: "violations", label: "Violations", hash: "#/violations" },
  { id: "policies", label: "Policies", hash: "#/policies" },
];

export function Layout({ activeRoute, onNavigate, children }) {
  const [health, setHealth] = useState({ api: "checking", db: "checking" });

  useEffect(() => {
    const controller = new AbortController();

    async function checkHealth() {
      try {
        const [apiRes, dbRes] = await Promise.allSettled([
          apiClient.getHealth(controller.signal),
          apiClient.getDatabaseHealth(controller.signal),
        ]);
        if (controller.signal.aborted) return;

        const apiStatus =
          apiRes.status === "fulfilled" && apiRes.value?.status === "ok"
            ? "online"
            : "offline";
        const dbStatus =
          dbRes.status === "fulfilled" && dbRes.value?.database === "connected"
            ? "connected"
            : "unavailable";
        setHealth({ api: apiStatus, db: dbStatus });
      } catch {
        if (!controller.signal.aborted) {
          setHealth({ api: "offline", db: "unavailable" });
        }
      }
    }

    checkHealth();
    return () => controller.abort();
  }, [activeRoute]);

  return (
    <div className="app-shell">
      <aside className="sidebar" aria-label="Primary Navigation">
        <div className="brand">
          <div className="brand-mark" aria-hidden="true">
            VG
          </div>
          <div>
            <p className="brand-title">VoiceGuard AI</p>
            <p className="brand-subtitle">Safety &amp; Invariant Audit</p>
          </div>
        </div>

        <nav className="nav-list">
          {NAV_ITEMS.map((item) => {
            const isCurrent =
              activeRoute === item.id ||
              (item.id === "calls" && activeRoute === "call-detail");
            return (
              <a
                key={item.id}
                href={item.hash}
                className={`nav-link${isCurrent ? " nav-link-active" : ""}`}
                aria-current={isCurrent ? "page" : undefined}
                onClick={(e) => {
                  e.preventDefault();
                  onNavigate(item.hash);
                }}
              >
                {item.label}
              </a>
            );
          })}
        </nav>

        <div className="sidebar-footer">
          <p className="sidebar-footer-title">System Status</p>
          <div className="status-row">
            <span>API</span>
            <span className={`status-pill status-pill-${health.api === "online" ? "ok" : "warn"}`}>
              {health.api}
            </span>
          </div>
          <div className="status-row">
            <span>Database</span>
            <span className={`status-pill status-pill-${health.db === "connected" ? "ok" : "warn"}`}>
              {health.db}
            </span>
          </div>
          <p className="api-endpoint" title={API_BASE_URL}>
            {API_BASE_URL}
          </p>
        </div>
      </aside>

      <main className="main-content">{children}</main>
    </div>
  );
}
