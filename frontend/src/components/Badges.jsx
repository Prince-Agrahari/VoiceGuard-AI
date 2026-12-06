import { formatCategory } from "../utils/formatters.js";

const SEVERITY_CLASSES = {
  critical: "badge badge-critical",
  high: "badge badge-high",
  medium: "badge badge-medium",
  low: "badge badge-low",
};

const STATUS_CLASSES = {
  audited: "badge badge-success",
  pending: "badge badge-neutral",
  failed: "badge badge-critical",
  completed: "badge badge-success",
};

export function SeverityBadge({ severity }) {
  const key = (severity || "").toLowerCase();
  const cls = SEVERITY_CLASSES[key] || "badge badge-neutral";
  return <span className={cls}>{severity || "unknown"}</span>;
}

export function RiskLevelBadge({ riskLevel }) {
  if (!riskLevel) {
    return <span className="badge badge-neutral">unassessed</span>;
  }
  const key = riskLevel.toLowerCase();
  const cls = SEVERITY_CLASSES[key] || "badge badge-neutral";
  return <span className={cls}>{riskLevel}</span>;
}

export function StatusBadge({ status }) {
  const key = (status || "").toLowerCase();
  const cls = STATUS_CLASSES[key] || "badge badge-neutral";
  return <span className={cls}>{status || "unknown"}</span>;
}

export function EnabledBadge({ enabled }) {
  return (
    <span className={enabled ? "badge badge-success" : "badge badge-neutral"}>
      {enabled ? "Enabled" : "Disabled"}
    </span>
  );
}

export function CategoryTag({ category }) {
  return <span className="category-tag">{formatCategory(category)}</span>;
}
