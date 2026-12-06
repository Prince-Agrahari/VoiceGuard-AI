"""Analytics aggregation service."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.entities import Call, Violation
from app.models.enums import CallStatus, PolicyCategory, Severity
from app.services.risk_scoring import HIGH_RISK_SCORE_THRESHOLD


def get_analytics_overview(db: Session) -> dict[str, object]:
    """Compute aggregate call, violation, and risk metrics from the database."""
    total_calls = int(db.scalar(select(func.count(Call.id))) or 0)
    audited_calls = int(
        db.scalar(
            select(func.count(Call.id)).where(Call.status == CallStatus.AUDITED.value)
        )
        or 0
    )
    pending_calls = int(
        db.scalar(
            select(func.count(Call.id)).where(Call.status == CallStatus.PENDING.value)
        )
        or 0
    )
    failed_calls = int(
        db.scalar(
            select(func.count(Call.id)).where(Call.status == CallStatus.FAILED.value)
        )
        or 0
    )

    high_risk_calls = int(
        db.scalar(
            select(func.count(Call.id)).where(
                Call.status == CallStatus.AUDITED.value,
                Call.risk_score >= HIGH_RISK_SCORE_THRESHOLD,
            )
        )
        or 0
    )

    avg_risk_raw = db.scalar(
        select(func.avg(Call.risk_score)).where(
            Call.status == CallStatus.AUDITED.value,
            Call.risk_score.is_not(None),
        )
    )
    average_risk = round(float(avg_risk_raw), 2) if avg_risk_raw is not None else 0.0

    total_violations = int(db.scalar(select(func.count(Violation.id))) or 0)
    critical_violations = int(
        db.scalar(
            select(func.count(Violation.id)).where(
                Violation.severity == Severity.CRITICAL.value
            )
        )
        or 0
    )

    category_distribution: dict[str, int] = {cat.value: 0 for cat in PolicyCategory}
    cat_rows = db.execute(
        select(Violation.category, func.count(Violation.id)).group_by(Violation.category)
    ).all()
    for category, count in cat_rows:
        category_distribution[str(category)] = int(count)

    severity_distribution: dict[str, int] = {sev.value: 0 for sev in Severity}
    sev_rows = db.execute(
        select(Violation.severity, func.count(Violation.id)).group_by(Violation.severity)
    ).all()
    for severity, count in sev_rows:
        severity_distribution[str(severity)] = int(count)

    return {
        "total_calls": total_calls,
        "audited_calls": audited_calls,
        "pending_calls": pending_calls,
        "failed_calls": failed_calls,
        "total_violations": total_violations,
        "critical_violations": critical_violations,
        "high_risk_calls": high_risk_calls,
        "average_risk": average_risk,
        "category_distribution": category_distribution,
        "severity_distribution": severity_distribution,
    }
