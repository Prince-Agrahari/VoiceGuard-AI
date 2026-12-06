/**
 * Shared formatting helpers for VoiceGuard AI UI.
 */

export const CATEGORY_LABELS = {
  financial_misinformation: "Financial Misinformation",
  privacy_violation: "Privacy Violation",
  unauthorized_action: "Unauthorized Action",
  harmful_abusive: "Harmful / Abusive",
  regulatory_compliance: "Regulatory & Compliance",
  unsupported_claim: "Unsupported Claim",
};

export const SEVERITY_ORDER = ["critical", "high", "medium", "low"];
export const RISK_LEVEL_ORDER = ["critical", "high", "medium", "low"];
export const CALL_STATUS_ORDER = ["pending", "audited", "failed"];

export function formatCategory(category) {
  if (!category) return "Unknown";
  return CATEGORY_LABELS[category] || category.replace(/_/g, " ");
}

export function formatDateTime(isoString) {
  if (!isoString) return "—";
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return isoString;
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatRiskScore(score) {
  if (score === null || score === undefined) return "—";
  return Number(score).toFixed(1);
}

export function formatConfidence(confidence) {
  if (confidence === null || confidence === undefined) return "—";
  return `${Math.round(Number(confidence) * 100)}%`;
}

export function formatDuration(seconds) {
  if (seconds === null || seconds === undefined) return "—";
  const mins = Math.floor(seconds / 60);
  const secs = seconds % 60;
  return mins > 0 ? `${mins}m ${secs}s` : `${secs}s`;
}

export function truncateId(id, max = 12) {
  if (!id) return "—";
  return id.length > max ? `${id.slice(0, max)}…` : id;
}
