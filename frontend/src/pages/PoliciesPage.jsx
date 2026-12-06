import { useCallback, useEffect, useState } from "react";
import { apiClient } from "../api/client.js";
import { CategoryTag, EnabledBadge, SeverityBadge } from "../components/Badges.jsx";
import { EmptyState, ErrorBanner, LoadingState } from "../components/DataState.jsx";
import { CATEGORY_LABELS, SEVERITY_ORDER } from "../utils/formatters.js";

export function PoliciesPage() {
  const [data, setData] = useState(null);
  const [enabledFilter, setEnabledFilter] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [severityFilter, setSeverityFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const loadPolicies = useCallback(
    async (signal) => {
      setLoading(true);
      setError(null);
      try {
        const res = await apiClient.listPolicies(
          {
            enabled: enabledFilter === "" ? undefined : enabledFilter,
            category: categoryFilter,
            severity: severityFilter,
          },
          signal
        );
        setData(res);
      } catch (err) {
        if (err && err.name === "AbortError") return;
        setError(err);
      } finally {
        if (!signal?.aborted) {
          setLoading(false);
        }
      }
    },
    [enabledFilter, categoryFilter, severityFilter]
  );

  useEffect(() => {
    const controller = new AbortController();
    loadPolicies(controller.signal);
    return () => controller.abort();
  }, [loadPolicies]);

  function resetFilters() {
    setEnabledFilter("");
    setCategoryFilter("");
    setSeverityFilter("");
  }

  const items = data?.items || [];

  return (
    <div className="page">
      <header className="page-header">
        <div>
          <h1>Safety Policies</h1>
          <p className="page-subtitle">
            Configured verification policies and active rule versions (read-only view).
          </p>
        </div>
        <div className="header-actions">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => loadPolicies()}
            disabled={loading}
          >
            Refresh
          </button>
        </div>
      </header>

      <section className="filter-bar" aria-label="Policy filters">
        <label className="filter-field">
          <span>State</span>
          <select
            value={enabledFilter}
            onChange={(e) => setEnabledFilter(e.target.value)}
          >
            <option value="">All states</option>
            <option value="true">Enabled</option>
            <option value="false">Disabled</option>
          </select>
        </label>

        <label className="filter-field">
          <span>Category</span>
          <select
            value={categoryFilter}
            onChange={(e) => setCategoryFilter(e.target.value)}
          >
            <option value="">All categories</option>
            {Object.entries(CATEGORY_LABELS).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        </label>

        <label className="filter-field">
          <span>Severity</span>
          <select
            value={severityFilter}
            onChange={(e) => setSeverityFilter(e.target.value)}
          >
            <option value="">All severities</option>
            {SEVERITY_ORDER.map((sev) => (
              <option key={sev} value={sev}>
                {sev}
              </option>
            ))}
          </select>
        </label>

        {(enabledFilter || categoryFilter || severityFilter) && (
          <button type="button" className="btn btn-secondary btn-sm" onClick={resetFilters}>
            Clear Filters
          </button>
        )}
      </section>

      <ErrorBanner error={error} onRetry={() => loadPolicies()} />

      {loading && !data ? (
        <LoadingState message="Loading policies…" />
      ) : items.length === 0 ? (
        <EmptyState
          title="No policies found"
          description="No safety policies match the active filters or none have been seeded yet."
          action={
            enabledFilter || categoryFilter || severityFilter ? (
              <button type="button" className="btn btn-secondary" onClick={resetFilters}>
                Clear Filters
              </button>
            ) : null
          }
        />
      ) : (
        <section className="panel">
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Code</th>
                  <th>Name &amp; Description</th>
                  <th>Category</th>
                  <th>Severity</th>
                  <th>State</th>
                  <th>Version</th>
                </tr>
              </thead>
              <tbody>
                {items.map((policy) => (
                  <tr key={policy.id}>
                    <td className="mono">{policy.code}</td>
                    <td>
                      <div className="policy-name">{policy.name}</div>
                      <div className="muted policy-desc">{policy.description}</div>
                    </td>
                    <td>
                      <CategoryTag category={policy.category} />
                    </td>
                    <td>
                      <SeverityBadge severity={policy.severity} />
                    </td>
                    <td>
                      <EnabledBadge enabled={policy.enabled} />
                    </td>
                    <td className="mono">v{policy.version}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
