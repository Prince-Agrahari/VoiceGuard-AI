import { useCallback, useEffect, useState } from "react";
import { apiClient } from "../api/client.js";
import { CategoryTag, SeverityBadge } from "../components/Badges.jsx";
import { EmptyState, ErrorBanner, LoadingState } from "../components/DataState.jsx";
import {
  CATEGORY_LABELS,
  SEVERITY_ORDER,
  formatConfidence,
  formatDateTime,
  truncateId,
} from "../utils/formatters.js";

const PAGE_SIZE = 25;

export function ViolationsPage({ onNavigate }) {
  const [data, setData] = useState(null);
  const [severityFilter, setSeverityFilter] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [callIdFilter, setCallIdFilter] = useState("");
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const loadViolations = useCallback(
    async (signal) => {
      setLoading(true);
      setError(null);
      try {
        const res = await apiClient.listViolations(
          {
            severity: severityFilter,
            category: categoryFilter,
            call_id: callIdFilter.trim(),
            limit: PAGE_SIZE,
            offset,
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
    [severityFilter, categoryFilter, callIdFilter, offset]
  );

  useEffect(() => {
    const controller = new AbortController();
    loadViolations(controller.signal);
    return () => controller.abort();
  }, [loadViolations]);

  function resetFilters() {
    setSeverityFilter("");
    setCategoryFilter("");
    setCallIdFilter("");
    setOffset(0);
  }

  const items = data?.items || [];
  const total = data?.total ?? 0;

  return (
    <div className="page">
      <header className="page-header">
        <div>
          <h1>Violations</h1>
          <p className="page-subtitle">
            Verified safety and compliance findings across audited calls.
          </p>
        </div>
        <div className="header-actions">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => loadViolations()}
            disabled={loading}
          >
            Refresh
          </button>
        </div>
      </header>

      <section className="filter-bar" aria-label="Violation filters">
        <label className="filter-field">
          <span>Severity</span>
          <select
            value={severityFilter}
            onChange={(e) => {
              setSeverityFilter(e.target.value);
              setOffset(0);
            }}
          >
            <option value="">All severities</option>
            {SEVERITY_ORDER.map((sev) => (
              <option key={sev} value={sev}>
                {sev}
              </option>
            ))}
          </select>
        </label>

        <label className="filter-field">
          <span>Category</span>
          <select
            value={categoryFilter}
            onChange={(e) => {
              setCategoryFilter(e.target.value);
              setOffset(0);
            }}
          >
            <option value="">All categories</option>
            {Object.entries(CATEGORY_LABELS).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        </label>

        <label className="filter-field filter-grow">
          <span>Call ID</span>
          <input
            type="text"
            value={callIdFilter}
            onChange={(e) => {
              setCallIdFilter(e.target.value);
              setOffset(0);
            }}
            placeholder="Filter by call UUID"
          />
        </label>

        {(severityFilter || categoryFilter || callIdFilter) && (
          <button type="button" className="btn btn-secondary btn-sm" onClick={resetFilters}>
            Clear Filters
          </button>
        )}
      </section>

      <ErrorBanner error={error} onRetry={() => loadViolations()} />

      {loading && !data ? (
        <LoadingState message="Loading violations…" />
      ) : items.length === 0 ? (
        <EmptyState
          title="No violations found"
          description="No violations match the selected filters."
          action={
            severityFilter || categoryFilter || callIdFilter ? (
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
                  <th>Severity</th>
                  <th>Category</th>
                  <th>Policy</th>
                  <th>Confidence</th>
                  <th>Matched Evidence</th>
                  <th>Call</th>
                  <th>Detected</th>
                </tr>
              </thead>
              <tbody>
                {items.map((v) => (
                  <tr key={v.id}>
                    <td>
                      <SeverityBadge severity={v.severity} />
                    </td>
                    <td>
                      <CategoryTag category={v.category} />
                    </td>
                    <td className="mono">
                      {v.policy_code} <span className="muted">v{v.policy_version}</span>
                    </td>
                    <td className="mono">{formatConfidence(v.confidence)}</td>
                    <td className="evidence-cell">
                      <div className="mono matched-inline">{v.matched_text}</div>
                      <div className="muted evidence-sub" title={v.evidence}>
                        {v.evidence}
                      </div>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="btn-link mono"
                        title={v.call_id}
                        onClick={() => onNavigate(`#/calls/${v.call_id}`)}
                      >
                        {truncateId(v.call_id, 12)}
                      </button>
                    </td>
                    <td>{formatDateTime(v.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="pagination-bar">
            <span className="muted">
              Showing {offset + 1}–{Math.min(offset + items.length, total)} of {total}
            </span>
            <div className="pagination-actions">
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={offset === 0}
                onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_SIZE))}
              >
                Previous
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={offset + PAGE_SIZE >= total}
                onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
              >
                Next
              </button>
            </div>
          </div>
        </section>
      )}
    </div>
  );
}
