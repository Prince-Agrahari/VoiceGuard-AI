"""Policy CRUD and version rollback API endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.entities import Policy
from app.models.enums import PolicyCategory, Severity
from app.schemas.policies import (
    PolicyCreateRequest,
    PolicyListResponse,
    PolicyResponse,
    PolicyUpdateRequest,
)
from app.services.policy_service import create_policy, update_policy

router = APIRouter(prefix="/policies", tags=["policies"])


@router.get("", response_model=PolicyListResponse)
def list_policies(
    enabled: bool | None = Query(default=None),
    category: PolicyCategory | None = Query(default=None),
    severity: Severity | None = Query(default=None),
    db: Session = Depends(get_db),
) -> PolicyListResponse:
    """List configured safety policies with optional filters."""
    stmt = select(Policy)
    if enabled is not None:
        stmt = stmt.where(Policy.enabled.is_(enabled))
    if category is not None:
        stmt = stmt.where(Policy.category == category.value)
    if severity is not None:
        stmt = stmt.where(Policy.severity == severity.value)

    items = list(db.scalars(stmt.order_by(Policy.code.asc(), Policy.id.asc())).all())
    return PolicyListResponse(
        items=[PolicyResponse.model_validate(p) for p in items],
        total=len(items),
    )


@router.post("", response_model=PolicyResponse, status_code=status.HTTP_201_CREATED)
def create_policy_endpoint(
    payload: PolicyCreateRequest,
    db: Session = Depends(get_db),
) -> Policy:
    """Create a new configurable safety policy."""
    return create_policy(
        db,
        code=payload.code,
        name=payload.name,
        description=payload.description,
        category=payload.category.value,
        severity=payload.severity.value,
        enabled=payload.enabled,
        rules_config=payload.rules_config.model_dump(exclude_none=True),
    )


@router.get("/{policy_id}", response_model=PolicyResponse)
def get_policy(
    policy_id: str,
    db: Session = Depends(get_db),
) -> Policy:
    """Retrieve a single policy including its version history."""
    policy = db.scalar(select(Policy).where(Policy.id == policy_id))
    if policy is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Policy {policy_id!r} not found",
        )
    return policy


@router.patch("/{policy_id}", response_model=PolicyResponse)
def patch_policy(
    policy_id: str,
    payload: PolicyUpdateRequest,
    db: Session = Depends(get_db),
) -> Policy:
    """Update a policy or roll back to a previous version."""
    return update_policy(
        db,
        policy_id,
        name=payload.name,
        description=payload.description,
        category=payload.category.value if payload.category is not None else None,
        severity=payload.severity.value if payload.severity is not None else None,
        enabled=payload.enabled,
        rules_config=(
            payload.rules_config.model_dump(exclude_none=True)
            if payload.rules_config is not None
            else None
        ),
        rollback_to_version=payload.rollback_to_version,
    )
