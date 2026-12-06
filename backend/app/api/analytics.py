"""Analytics overview API endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.analytics import AnalyticsOverviewResponse
from app.services.analytics_service import get_analytics_overview

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/overview", response_model=AnalyticsOverviewResponse)
def analytics_overview(db: Session = Depends(get_db)) -> AnalyticsOverviewResponse:
    """Return aggregate call, violation, and risk metrics."""
    data = get_analytics_overview(db)
    return AnalyticsOverviewResponse(**data)
