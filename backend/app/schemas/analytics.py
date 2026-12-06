"""Pydantic schemas for analytics overview endpoints."""

from __future__ import annotations

from pydantic import BaseModel


class AnalyticsOverviewResponse(BaseModel):
    """System-wide call, violation, and risk summary metrics."""

    total_calls: int
    audited_calls: int
    pending_calls: int
    failed_calls: int
    total_violations: int
    critical_violations: int
    high_risk_calls: int
    average_risk: float
    category_distribution: dict[str, int]
    severity_distribution: dict[str, int]
