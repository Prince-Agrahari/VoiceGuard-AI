"""Pydantic schemas for call ingestion, retrieval, and audit execution."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.violations import ViolationResponse
from app.services.safety_engine import normalize_speaker


class TranscriptTurnInput(BaseModel):
    """Single conversation turn supplied during call ingestion."""

    speaker: str = Field(..., min_length=1, max_length=32)
    text: str = Field(..., min_length=1)
    timestamp: str | None = Field(default=None, max_length=64)

    @field_validator("speaker")
    @classmethod
    def validate_speaker(cls, value: str) -> str:
        return normalize_speaker(value)

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Turn text must not be blank")
        return cleaned


class CallCreateRequest(BaseModel):
    """Payload to ingest a call transcript for safety auditing."""

    external_call_id: str = Field(..., min_length=1, max_length=128)
    agent_id: str | None = Field(default=None, min_length=1, max_length=36)
    external_agent_id: str | None = Field(default=None, min_length=1, max_length=128)
    agent_name: str | None = Field(default=None, min_length=1, max_length=255)
    agent_version: str = Field(default="1.0.0", min_length=1, max_length=64)
    customer_id: str | None = Field(default=None, max_length=128)
    channel: str = Field(default="voice", min_length=1, max_length=64)
    duration_seconds: int | None = Field(default=None, ge=0)
    transcript: list[TranscriptTurnInput] | str
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("external_call_id")
    @classmethod
    def strip_external_call_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("external_call_id must not be blank")
        return cleaned

    @field_validator("transcript")
    @classmethod
    def validate_transcript_non_empty(
        cls, value: list[TranscriptTurnInput] | str
    ) -> list[TranscriptTurnInput] | str:
        if isinstance(value, str):
            if not value.strip():
                raise ValueError("Transcript must not be empty")
        elif len(value) == 0:
            raise ValueError("Transcript must contain at least one turn")
        return value

    @model_validator(mode="after")
    def validate_agent_reference(self) -> "CallCreateRequest":
        if not self.agent_id and not self.external_agent_id:
            raise ValueError("Either agent_id or external_agent_id must be provided")
        return self


class AgentSummaryResponse(BaseModel):
    """Embedded agent summary on call detail responses."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    external_agent_id: str
    name: str
    version: str
    is_active: bool


class AuditLogResponse(BaseModel):
    """Serialized audit run record."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    call_id: str
    status: str
    risk_score: float
    risk_level: str
    violations_found: int
    policies_evaluated_count: int
    policy_snapshots: list[dict[str, Any]]
    summary: dict[str, Any]
    error_message: str | None
    started_at: datetime
    completed_at: datetime | None
    created_at: datetime


class CallResponse(BaseModel):
    """Serialized call summary."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    external_call_id: str
    agent_id: str
    customer_id: str | None
    channel: str
    transcript: list[dict[str, Any]]
    transcript_hash: str
    status: str
    risk_score: float | None
    risk_level: str | None
    duration_seconds: int | None
    metadata_json: dict[str, Any]
    audited_at: datetime | None
    created_at: datetime
    updated_at: datetime


class CallListResponse(BaseModel):
    """Paginated list of calls."""

    items: list[CallResponse]
    total: int
    limit: int
    offset: int


class CallDetailResponse(CallResponse):
    """Detailed call view including agent, violations, and audit logs."""

    agent: AgentSummaryResponse
    violations: list[ViolationResponse]
    audit_logs: list[AuditLogResponse]


class AuditRunResponse(BaseModel):
    """Response returned from synchronous POST /api/v1/calls/{call_id}/audit."""

    call_id: str
    audit_log_id: str
    status: str
    risk_score: float
    risk_level: str
    violations_found: int
    new_violations_created: int
    policies_evaluated_count: int
    repeated_audit: bool
    policy_snapshots: list[dict[str, Any]]
    violations: list[ViolationResponse]


class AuditQueuedResponse(BaseModel):
    """Response returned from asynchronous POST /api/v1/calls/{call_id}/audit?async_mode=true."""

    call_id: str
    outbox_id: str
    task_id: str | None
    outbox_status: str
    call_status: str
