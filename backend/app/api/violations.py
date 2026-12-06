"""Violation listing, filtering, and detail retrieval API endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.entities import Violation
from app.models.enums import PolicyCategory, Severity
from app.schemas.violations import ViolationListResponse, ViolationResponse

router = APIRouter(prefix="/violations", tags=["violations"])


@router.get("", response_model=ViolationListResponse)
def list_violations(
    severity: Severity | None = Query(default=None),
    category: PolicyCategory | None = Query(default=None),
    call_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> ViolationListResponse:
    """List violations filtered by severity, category, and/or call_id."""
    stmt = select(Violation)
    count_stmt = select(func.count(Violation.id))

    if severity is not None:
        stmt = stmt.where(Violation.severity == severity.value)
        count_stmt = count_stmt.where(Violation.severity == severity.value)
    if category is not None:
        stmt = stmt.where(Violation.category == category.value)
        count_stmt = count_stmt.where(Violation.category == category.value)
    if call_id is not None:
        stmt = stmt.where(Violation.call_id == call_id)
        count_stmt = count_stmt.where(Violation.call_id == call_id)

    total = int(db.scalar(count_stmt) or 0)
    items = list(
        db.scalars(
            stmt.order_by(Violation.created_at.desc(), Violation.id.desc())
            .offset(offset)
            .limit(limit)
        ).all()
    )
    return ViolationListResponse(
        items=[ViolationResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{violation_id}", response_model=ViolationResponse)
def get_violation(
    violation_id: str,
    db: Session = Depends(get_db),
) -> Violation:
    """Retrieve a single violation by ID."""
    violation = db.scalar(select(Violation).where(Violation.id == violation_id))
    if violation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Violation {violation_id!r} not found",
        )
    return violation
