export function LoadingState({ message = "Loading data…" }) {
  return (
    <div className="state-box" role="status" aria-live="polite">
      <p className="state-title">{message}</p>
    </div>
  );
}

export function EmptyState({ title = "No records found", description, action = null }) {
  return (
    <div className="state-box state-empty">
      <p className="state-title">{title}</p>
      {description ? <p className="state-description">{description}</p> : null}
      {action ? <div className="state-action">{action}</div> : null}
    </div>
  );
}

export function ErrorBanner({ error, onRetry }) {
  if (!error) return null;
  const message = error instanceof Error ? error.message : String(error);
  return (
    <div className="error-banner" role="alert">
      <div>
        <strong>Request Error:</strong> {message}
      </div>
      {onRetry ? (
        <button type="button" className="btn btn-secondary btn-sm" onClick={onRetry}>
          Retry
        </button>
      ) : null}
    </div>
  );
}
