export function DistributionChart({ title, subtitle, items }) {
  const total = items.reduce((sum, item) => sum + item.count, 0);
  const max = Math.max(1, ...items.map((item) => item.count));

  return (
    <section className="panel">
      <div className="panel-header">
        <div>
          <h2 className="panel-title">{title}</h2>
          {subtitle ? <p className="panel-subtitle">{subtitle}</p> : null}
        </div>
        <span className="panel-meta">Total: {total}</span>
      </div>

      {items.length === 0 ? (
        <p className="muted">No distribution data available.</p>
      ) : (
        <ul className="dist-list">
          {items.map((item) => {
            const pct = total > 0 ? Math.round((item.count / total) * 100) : 0;
            const widthPct = item.count > 0 ? Math.max(4, Math.round((item.count / max) * 100)) : 0;
            return (
              <li key={item.key} className="dist-row">
                <div className="dist-row-head">
                  <span className="dist-label">{item.label}</span>
                  <span className="dist-count">
                    {item.count} {total > 0 ? `(${pct}%)` : ""}
                  </span>
                </div>
                <div className="dist-track" aria-hidden="true">
                  <div
                    className={`dist-fill dist-fill-${item.tone || "primary"}`}
                    style={{ width: `${widthPct}%` }}
                  />
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
