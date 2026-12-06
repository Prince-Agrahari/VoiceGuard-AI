import { useCallback, useEffect, useState } from "react";
import { apiClient } from "../api/client.js";
import { RiskLevelBadge, StatusBadge } from "../components/Badges.jsx";
import { EmptyState, ErrorBanner, LoadingState } from "../components/DataState.jsx";
import { IngestCallModal } from "../components/IngestCallModal.jsx";
import {
  CALL_STATUS_ORDER,
  RISK_LEVEL_ORDER,
  formatDateTime,
  formatRiskScore,
  truncateId,
} from "../utils/formatters.js";

const PAGE_SIZE = 20;

export function CallsPage({ onNavigate }) {
  const [callsData, setCallsData] = useState(null);
  const [statusFilter, setStatusFilter] = useState("");
  const [riskFilter, setRiskFilter] = useState("");
  const [agentFilter, setAgentFilter] = useState("");
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [ingestOpen, setIngestOpen] = useState(false);

  const loadCalls = useCallback(
    async (signal) => {
      setLoading(true);
      setError(null);
      try {
        const data = await apiClient.listCalls(
          {
            status: statusFilter,
            risk_level: riskFilter,
            agent_id: agentFilter.trim(),
            limit: PAGE_SIZE,
            offset,
          },
          signal
        );
        setCallsData(data);
      } catch (err) {
        if (err && err.name === "AbortError") return;
        setError(err);
      } finally {
        if (!signal?.aborted) {
          setLoading(false);
        }
      }
    },
    [statusFilter, riskFilter, agentFilter, offset]
  );

  useEffect(() => {
    const controller = new AbortController();
    loadCalls(controller.signal);
    return () => controller.abort();
  }, [loadCalls]);

  function resetFilters() {
    setStatusFilter("");
    setRiskFilter("");
    setAgentFilter("");
    setOffset(0);
  }

  const items = callsData?.items || [];
  const total = callsData?.total ?? 0;

  return (
    <div className="page">
      <header className="page-header">
        <div>
          <h1>Calls</h1>
          <p className="page-subtitle">
            Ingested voice-agent conversations and audit risk posture.
          </p>
        </div>
        <div className="header-actions">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => loadCalls()}
            disabled={loading}
          >
            Refresh
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => setIngestOpen(true)}
          >
            + Ingest Call
          </button>
        </div>
      </header>

      <section className="filter-bar" aria-label="Call filters">
        <label className="filter-field">
          <span>Status</span>
          <select
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
              setOffset(0);
            }}
          >
            <option value="">All statuses</option>
            {CALL_STATUS_ORDER.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </label>

        <label className="filter-field">
          <span>Risk Level</span>
          <select
            value={riskFilter}
            onChange={(e) => {
              setRiskFilter(e.target.value);
              setOffset(0);
            }}
          >
            <option value="">All risk levels</option>
            {RISK_LEVEL_ORDER.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>
        </label>

        <label className="filter-field filter-grow">
          <span>Agent ID</span>
          <input
            type="text"
            value={agentFilter}
            onChange={(e) => {
              setAgentFilter(e.target.value);
              setOffset(0);
            }}
            placeholder="Filter by agent UUID"
          />
        </label>

        {(statusFilter || riskFilter || agentFilter) && (
          <button type="button" className="btn btn-secondary btn-sm" onClick={resetFilters}>
            Clear Filters
          </button>
        )}
      </section>

      <ErrorBanner error={error} onRetry={() => loadCalls()} />

      {loading && !callsData ? (
        <LoadingState message="Loading calls…" />
      ) : items.length === 0 ? (
        <EmptyState
          title="No calls match the current criteria"
          description="Ingest a call transcript or clear active filters to inspect conversations."
          action={
            statusFilter || riskFilter || agentFilter ? (
              <button type="button" className="btn btn-secondary" onClick={resetFilters}>
                Clear Filters
              </button>
            ) : (
              <button type="button" className="btn btn-primary" onClick={() => setIngestOpen(true)}>
                Ingest First Call
              </button>
            )
          }
        />
      ) : (
        <section className="panel">
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>External Call ID</th>
                  <th>Agent ID</th>
                  <th>Status</th>
                  <th>Risk Score</th>
                  <th>Risk Level</th>
                  <th>Created</th>
                  <th className="col-actions">Actions</th>
                </tr>
              </thead>
              <tbody>
                {items.map((call) => (
                  <tr key={call.id}>
                    <td className="mono">{call.external_call_id}</td>
                    <td className="mono" title={call.agent_id}>
                      {truncateId(call.agent_id, 14)}
                    </td>
                    <td>
                      <StatusBadge status={call.status} />
                    </td>
                    <td className="mono">{formatRiskScore(call.risk_score)}</td>
                    <td>
                      <RiskLevelBadge riskLevel={call.risk_level} />
                    </td>
                    <td>{formatDateTime(call.created_at)}</td>
                    <td className="col-actions">
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => onNavigate(`#/calls/${call.id}`)}
                      >
                        View Details
                      </button>
                    </td>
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

      <IngestCallModal
        isOpen={ingestOpen}
        onClose={() => setIngestOpen(false)}
        onCreated={(created) => {
          setIngestOpen(false);
          onNavigate(`#/calls/${created.id}`);
        }}
      />
    </div>
  );
}
