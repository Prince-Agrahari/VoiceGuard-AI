import { useState } from "react";
import { apiClient } from "../api/client.js";
import { ErrorBanner } from "./DataState.jsx";

const SAMPLE_TRANSCRIPT = `Customer: Hi, can you tell me about this investment plan?
Agent: Let me review the standard account terms with you.`;

export function IngestCallModal({ isOpen, onClose, onCreated }) {
  const [externalCallId, setExternalCallId] = useState("");
  const [externalAgentId, setExternalAgentId] = useState("voice-agent-01");
  const [agentName, setAgentName] = useState("Customer Support Agent");
  const [customerId, setCustomerId] = useState("");
  const [channel, setChannel] = useState("voice");
  const [durationSeconds, setDurationSeconds] = useState("");
  const [transcriptText, setTranscriptText] = useState(SAMPLE_TRANSCRIPT);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);

  if (!isOpen) return null;

  async function handleSubmit(event) {
    event.preventDefault();
    setError(null);
    setSubmitting(true);

    try {
      const payload = {
        external_call_id: externalCallId.trim(),
        external_agent_id: externalAgentId.trim(),
        agent_name: agentName.trim() || undefined,
        customer_id: customerId.trim() || undefined,
        channel: channel.trim() || "voice",
        duration_seconds: durationSeconds ? Number(durationSeconds) : undefined,
        transcript: transcriptText,
      };
      const created = await apiClient.createCall(payload);
      setExternalCallId("");
      onCreated(created);
    } catch (err) {
      setError(err);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="ingest-modal-title">
      <div className="modal-card">
        <div className="modal-header">
          <h2 id="ingest-modal-title">Ingest Call Transcript</h2>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onClose}>
            Close
          </button>
        </div>

        <form onSubmit={handleSubmit} className="form-stack">
          <ErrorBanner error={error} />

          <div className="form-grid">
            <label className="field">
              <span>External Call ID *</span>
              <input
                type="text"
                required
                value={externalCallId}
                onChange={(e) => setExternalCallId(e.target.value)}
                placeholder="call-2026-001"
              />
            </label>
            <label className="field">
              <span>External Agent ID *</span>
              <input
                type="text"
                required
                value={externalAgentId}
                onChange={(e) => setExternalAgentId(e.target.value)}
                placeholder="voice-agent-01"
              />
            </label>
            <label className="field">
              <span>Agent Name</span>
              <input
                type="text"
                value={agentName}
                onChange={(e) => setAgentName(e.target.value)}
              />
            </label>
            <label className="field">
              <span>Customer ID</span>
              <input
                type="text"
                value={customerId}
                onChange={(e) => setCustomerId(e.target.value)}
                placeholder="Optional"
              />
            </label>
            <label className="field">
              <span>Channel</span>
              <input
                type="text"
                value={channel}
                onChange={(e) => setChannel(e.target.value)}
              />
            </label>
            <label className="field">
              <span>Duration (seconds)</span>
              <input
                type="number"
                min="0"
                value={durationSeconds}
                onChange={(e) => setDurationSeconds(e.target.value)}
                placeholder="Optional"
              />
            </label>
          </div>

          <label className="field">
            <span>Transcript (Speaker: Text per line) *</span>
            <textarea
              rows={6}
              required
              value={transcriptText}
              onChange={(e) => setTranscriptText(e.target.value)}
            />
          </label>

          <div className="modal-actions">
            <button type="button" className="btn btn-secondary" onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting ? "Ingesting…" : "Ingest Call"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
