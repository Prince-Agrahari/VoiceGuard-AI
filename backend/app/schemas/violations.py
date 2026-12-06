"""Pydantic schemas for violation endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class ViolationResponse(BaseModel):
    """Serialized safety or compliance violation."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    call_id: str
    policy_id: str
    audit_log_id: str | None
    policy_code: str
    policy_version: int
    policy_snapshot: dict[str, Any]
    category: str
    severity: str
    confidence: float
    turn_index: int | None
    speaker: str
    rule_id: str
    matched_text: str
    evidence: str
    explanation: str
    fingerprint: str
    created_at: datetime


class ViolationListResponse(BaseModel):
    """Paginated list of violations."""

    items: list[ViolationResponse]
    total: int
    limit: int
    offset: int
