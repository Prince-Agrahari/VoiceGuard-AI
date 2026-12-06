import { useCallback, useEffect, useState } from "react";
import { apiClient } from "../api/client.js";
import { ErrorBanner, LoadingState } from "../components/DataState.jsx";
import { DistributionChart } from "../components/DistributionChart.jsx";
import { MetricCard } from "../components/MetricCard.jsx";
import { SEVERITY_ORDER, formatCategory, formatRiskScore } from "../utils/formatters.js";

const SEVERITY_TONES = {
  critical: "critical",
  high: "high",
  medium: "medium",
  low: "low",
};

export function OverviewPage({ onNavigate }) {
  const [overview, setOverview] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const loadOverview = useCallback(async (signal) => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiClient.getAnalyticsOverview(signal);
      setOverview(data);
    } catch (err) {
      if (err && err.name === "AbortError") return;
      setError(err);
    } finally {
      if (!signal?.aborted) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    loadOverview(controller.signal);
    return () => controller.abort();
  }, [loadOverview]);

  const categoryItems = overview
    ? Object.entries(overview.category_distribution || {}).map(([key, count]) => ({
        key,
        label: formatCategory(key),
        count,
        tone: "primary",
      }))
    : [];

  const severityItems = overview
    ? SEVERITY_ORDER.map((sev) => ({
        key: sev,
        label: sev.charAt(0).toUpperCase() + sev.slice(1),
        count: overview.severity_distribution?.[sev] ?? 0,
        tone: SEVERITY_TONES[sev] || "primary",
      }))
    : [];

  return (
    <div className="page">
      <header className="page-header">
        <div>
          <h1>Safety Overview</h1>
          <p className="page-subtitle">
            Live audit metrics, call posture, and policy violation distributions.
          </p>
        </div>
        <div className="header-actions">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => loadOverview()}
            disabled={loading}
          >
            Refresh
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => onNavigate("#/calls")}
          >
            Inspect Calls
          </button>
        </div>
      </header>

      <ErrorBanner error={error} onRetry={() => loadOverview()} />

      {loading && !overview ? (
        <LoadingState message="Loading analytics overview…" />
      ) : overview ? (
        <>
          <section className="metrics-grid" aria-label="Key Audit Metrics">
            <MetricCard label="Total Calls" value={overview.total_calls} />
            <MetricCard label="Audited Calls" value={overview.audited_calls} tone="success" />
            <MetricCard label="Pending Calls" value={overview.pending_calls} />
            <MetricCard
              label="Failed Calls"
              value={overview.failed_calls}
              tone={overview.failed_calls > 0 ? "critical" : "default"}
            />
            <MetricCard label="Total Violations" value={overview.total_violations} />
            <MetricCard
              label="Critical Violations"
              value={overview.critical_violations}
              tone={overview.critical_violations > 0 ? "critical" : "default"}
            />
            <MetricCard
              label="High-Risk Calls"
              value={overview.high_risk_calls}
              hint="Risk score >= 60.0"
              tone={overview.high_risk_calls > 0 ? "high" : "default"}
            />
            <MetricCard
              label="Average Risk Score"
              value={`${formatRiskScore(overview.average_risk)} / 100`}
              hint="Across audited calls"
            />
          </section>

          <div className="charts-grid">
            <DistributionChart
              title="Violations by Category"
              subtitle="Distribution across the six safety & compliance domains"
              items={categoryItems}
            />
            <DistributionChart
              title="Violations by Severity"
              subtitle="Breakdown across critical, high, medium, and low tiers"
              items={severityItems}
            />
          </div>
        </>
      ) : null}
    </div>
  );
}
