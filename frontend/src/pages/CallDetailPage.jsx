import { useCallback, useEffect, useState } from "react";
import { apiClient } from "../api/client.js";
import {
  CategoryTag,
  RiskLevelBadge,
  SeverityBadge,
  StatusBadge,
} from "../components/Badges.jsx";
import { EmptyState, ErrorBanner, LoadingState } from "../components/DataState.jsx";
import {
  formatConfidence,
  formatDateTime,
  formatDuration,
  formatRiskScore,
} from "../utils/formatters.js";

export function CallDetailPage({ callId, onNavigate }) {
  const [call, setCall] = useState(null);
  const [loading, setLoading] = useState(true);
  const [auditing, setAuditing] = useState(false);
  const [auditNotice, setAuditNotice] = useState(null);
  const [error, setError] = useState(null);

  const loadCall = useCallback(
    async (signal) => {
      setLoading(true);
      setError(null);
      try {
        const data = await apiClient.getCall(callId, signal);
        setCall(data);
      } catch (err) {
        if (err && err.name === "AbortError") return;
        setError(err);
      } finally {
        if (!signal?.aborted) {
          setLoading(false);
        }
      }
    },
    [callId]
  );

  useEffect(() => {
    const controller = new AbortController();
    setAuditNotice(null);
    loadCall(controller.signal);
    return () => controller.abort();
  }, [loadCall]);

  async function handleRunAudit() {
    setAuditing(true);
    setError(null);
    setAuditNotice(null);
    try {
      const result = await apiClient.auditCall(callId);
      setAuditNotice(
        `Audit completed: ${result.violations_found} total violation(s) (${result.new_violations_created} newly created), risk score ${formatRiskScore(result.risk_score)} (${result.risk_level})${result.repeated_audit ? " [idempotent re-audit]" : ""}.`
      );
      await loadCall();
    } catch (err) {
      setError(err);
    } finally {
      setAuditing(false);
    }
  }

  const flaggedTurns = new Set(
    (call?.violations || [])
      .map((v) => v.turn_index)
      .filter((idx) => idx !== null && idx !== undefined)
  );

  return (
    <div className="page">
      <header className="page-header">
        <div>
          <button
            type="button"
            className="btn-link"
            onClick={() => onNavigate("#/calls")}
          >
            &larr; Back to Calls
          </button>
          <h1>{call ? call.external_call_id : "Call Details"}</h1>
          {call ? (
            <p className="page-subtitle mono">ID: {call.id}</p>
          ) : null}
        </div>
        <div className="header-actions">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => loadCall()}
            disabled={loading || auditing}
          >
            Refresh
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={handleRunAudit}
            disabled={loading || auditing || !call}
          >
            {auditing
              ? "Running Audit…"
              : call?.status === "audited"
                ? "Re-run Safety Audit"
                : "Run Safety Audit"}
          </button>
        </div>
      </header>

      <ErrorBanner error={error} onRetry={() => loadCall()} />

      {auditNotice ? (
        <div className="notice-banner" role="status">
          {auditNotice}
        </div>
      ) : null}

      {loading && !call ? (
        <LoadingState message="Loading call details…" />
      ) : !call ? (
        <EmptyState title="Call not found" />
      ) : (
        <>
          <section className="summary-grid" aria-label="Call Audit Summary">
            <div className="summary-item">
              <span className="summary-label">Audit Status</span>
              <div>
                <StatusBadge status={call.status} />
              </div>
            </div>
            <div className="summary-item">
              <span className="summary-label">Risk Score</span>
              <strong className="summary-value">
                {formatRiskScore(call.risk_score)} / 100
              </strong>
            </div>
            <div className="summary-item">
              <span className="summary-label">Risk Level</span>
              <div>
                <RiskLevelBadge riskLevel={call.risk_level} />
              </div>
            </div>
            <div className="summary-item">
              <span className="summary-label">Agent</span>
              <span>
                {call.agent?.name} ({call.agent?.external_agent_id})
              </span>
            </div>
            <div className="summary-item">
              <span className="summary-label">Channel / Duration</span>
              <span>
                {call.channel} &middot; {formatDuration(call.duration_seconds)}
              </span>
            </div>
            <div className="summary-item">
              <span className="summary-label">Created / Audited</span>
              <span>
                {formatDateTime(call.created_at)}
                {call.audited_at ? ` (Audited ${formatDateTime(call.audited_at)})` : ""}
              </span>
            </div>
          </section>

          <section className="panel">
            <div className="panel-header">
              <h2 className="panel-title">Detected Violations ({call.violations.length})</h2>
            </div>

            {call.violations.length === 0 ? (
              <EmptyState
                title={
                  call.status === "pending"
                    ? "Call has not been audited yet"
                    : "No violations detected"
                }
                description={
                  call.status === "pending"
                    ? 'Click "Run Safety Audit" to evaluate enabled policies on this transcript.'
                    : "All evaluated policies passed without agent violations."
                }
              />
            ) : (
              <div className="violation-list">
                {call.violations.map((violation) => (
                  <article key={violation.id} className="violation-card">
                    <div className="violation-card-head">
                      <div className="violation-tags">
                        <SeverityBadge severity={violation.severity} />
                        <CategoryTag category={violation.category} />
                        <span className="mono policy-chip">
                          {violation.policy_code} v{violation.policy_version}
                        </span>
                      </div>
                      <span className="muted mono">
                        Turn #{violation.turn_index ?? "—"} &middot; Confidence{" "}
                        {formatConfidence(violation.confidence)}
                      </span>
                    </div>
                    <p className="violation-explanation">{violation.explanation}</p>
                    <dl className="violation-meta">
                      <div>
                        <dt>Matched Text</dt>
                        <dd className="mono matched-snippet">{violation.matched_text}</dd>
                      </div>
                      <div>
                        <dt>Evidence</dt>
                        <dd className="evidence-snippet">{violation.evidence}</dd>
                      </div>
                    </dl>
                  </article>
                ))}
              </div>
            )}
          </section>

          <section className="panel">
            <div className="panel-header">
              <h2 className="panel-title">Transcript ({call.transcript.length} turns)</h2>
            </div>

            <ol className="transcript-list">
              {call.transcript.map((turn, idx) => {
                const turnIndex = turn.turn_index ?? idx;
                const speaker = (turn.speaker || "unknown").toLowerCase();
                const isFlagged = flaggedTurns.has(turnIndex);
                return (
                  <li
                    key={`${turnIndex}-${idx}`}
                    className={`transcript-turn turn-${speaker}${isFlagged ? " turn-flagged" : ""}`}
                  >
                    <div className="turn-head">
                      <span className={`speaker-badge speaker-${speaker}`}>
                        {speaker}
                      </span>
                      <span className="muted mono">Turn #{turnIndex}</span>
                      {turn.timestamp ? (
                        <span className="muted mono">{turn.timestamp}</span>
                      ) : null}
                      {isFlagged ? (
                        <span className="badge badge-high">Violation Flagged</span>
                      ) : null}
                    </div>
                    <p className="turn-text">{turn.text}</p>
                  </li>
                );
              })}
            </ol>
          </section>

          <section className="panel">
            <div className="panel-header">
              <h2 className="panel-title">Audit Execution History ({call.audit_logs.length})</h2>
            </div>

            {call.audit_logs.length === 0 ? (
              <p className="muted">No audit logs recorded yet.</p>
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Audit Log ID</th>
                      <th>Status</th>
                      <th>Risk Score</th>
                      <th>Violations</th>
                      <th>Policies Evaluated</th>
                      <th>Completed</th>
                    </tr>
                  </thead>
                  <tbody>
                    {call.audit_logs.map((log) => (
                      <tr key={log.id}>
                        <td className="mono">{log.id}</td>
                        <td>
                          <StatusBadge status={log.status} />
                        </td>
                        <td className="mono">
                          {formatRiskScore(log.risk_score)} ({log.risk_level})
                        </td>
                        <td>{log.violations_found}</td>
                        <td>{log.policies_evaluated_count}</td>
                        <td>{formatDateTime(log.completed_at || log.created_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
