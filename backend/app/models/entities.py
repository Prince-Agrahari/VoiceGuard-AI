"""SQLAlchemy ORM models for VoiceGuard AI."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import sqlalchemy as sa
from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.enums import (
    AuditStatus,
    CallStatus,
    OutboxStatus,
    PolicyCategory,
    RiskLevel,
    Severity,
)


def _uuid_str() -> str:
    return str(uuid.uuid4())


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


_CATEGORY_SQL = ", ".join(f"'{c.value}'" for c in PolicyCategory)
_SEVERITY_SQL = ", ".join(f"'{s.value}'" for s in Severity)
_CALL_STATUS_SQL = ", ".join(f"'{s.value}'" for s in CallStatus)
_OUTBOX_STATUS_SQL = ", ".join(f"'{s.value}'" for s in OutboxStatus)
_RISK_LEVEL_SQL = ", ".join(f"'{r.value}'" for r in RiskLevel)
_AUDIT_STATUS_SQL = ", ".join(f"'{a.value}'" for a in AuditStatus)


class Agent(Base):
    """Registered voice AI agent whose conversations are audited."""

    __tablename__ = "agents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    external_agent_id: Mapped[str] = mapped_column(
        String(128), unique=True, nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[str] = mapped_column(String(64), nullable=False, default="1.0.0")
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa.true()
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
        server_default=func.now(),
    )

    calls: Mapped[list["Call"]] = relationship(
        back_populates="agent",
        cascade="all, delete-orphan",
    )


class Call(Base):
    """Ingested voice conversation transcript and its audit summary."""

    __tablename__ = "calls"
    __table_args__ = (
        CheckConstraint(f"status IN ({_CALL_STATUS_SQL})", name="ck_calls_status"),
        CheckConstraint(
            "risk_score IS NULL OR (risk_score >= 0.0 AND risk_score <= 100.0)",
            name="ck_calls_risk_score_range",
        ),
        CheckConstraint(
            f"risk_level IS NULL OR risk_level IN ({_RISK_LEVEL_SQL})",
            name="ck_calls_risk_level",
        ),
        CheckConstraint(
            "duration_seconds IS NULL OR duration_seconds >= 0",
            name="ck_calls_duration_nonneg",
        ),
        Index("ix_calls_status_risk_score", "status", "risk_score"),
        Index("ix_calls_agent_created", "agent_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    external_call_id: Mapped[str] = mapped_column(
        String(128), unique=True, nullable=False, index=True
    )
    agent_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("agents.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    customer_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    channel: Mapped[str] = mapped_column(String(64), nullable=False, default="voice")
    transcript: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    transcript_text: Mapped[str] = mapped_column(Text, nullable=False)
    transcript_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=CallStatus.PENDING.value, index=True
    )
    risk_score: Mapped[float | None] = mapped_column(Float, nullable=True, index=True)
    risk_level: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    audited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
        server_default=func.now(),
    )

    agent: Mapped["Agent"] = relationship(back_populates="calls")
    violations: Mapped[list["Violation"]] = relationship(
        back_populates="call",
        cascade="all, delete-orphan",
        order_by="Violation.created_at",
    )
    audit_logs: Mapped[list["AuditLog"]] = relationship(
        back_populates="call",
        cascade="all, delete-orphan",
        order_by="AuditLog.created_at",
    )
    outbox_entries: Mapped[list["AuditOutbox"]] = relationship(
        back_populates="call",
        cascade="all, delete-orphan",
        order_by="AuditOutbox.created_at",
    )


class Policy(Base):
    """Configurable safety/compliance invariant policy with version history."""

    __tablename__ = "policies"
    __table_args__ = (
        CheckConstraint(f"category IN ({_CATEGORY_SQL})", name="ck_policies_category"),
        CheckConstraint(f"severity IN ({_SEVERITY_SQL})", name="ck_policies_severity"),
        CheckConstraint("version >= 1", name="ck_policies_version_positive"),
        Index("ix_policies_enabled_category", "enabled", "category"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa.true(), index=True
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    rules_config: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    version_history: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
        server_default=func.now(),
    )

    violations: Mapped[list["Violation"]] = relationship(back_populates="policy")

    def to_snapshot(self) -> dict[str, Any]:
        """Return an immutable dictionary snapshot of the current policy version."""
        return {
            "policy_id": self.id,
            "code": self.code,
            "name": self.name,
            "description": self.description,
            "category": self.category,
            "severity": self.severity,
            "enabled": self.enabled,
            "version": self.version,
            "rules_config": dict(self.rules_config or {}),
        }


class AuditLog(Base):
    """Immutable audit execution record preserving evaluated policy snapshots."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        CheckConstraint(f"status IN ({_AUDIT_STATUS_SQL})", name="ck_audit_logs_status"),
        CheckConstraint(
            "risk_score >= 0.0 AND risk_score <= 100.0",
            name="ck_audit_logs_risk_score_range",
        ),
        CheckConstraint(
            f"risk_level IN ({_RISK_LEVEL_SQL})", name="ck_audit_logs_risk_level"
        ),
        CheckConstraint(
            "violations_found >= 0", name="ck_audit_logs_violations_nonneg"
        ),
        Index("ix_audit_logs_call_created", "call_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    call_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("calls.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=AuditStatus.COMPLETED.value
    )
    risk_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    risk_level: Mapped[str] = mapped_column(
        String(32), nullable=False, default=RiskLevel.LOW.value
    )
    violations_found: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    policies_evaluated_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    policy_snapshots: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    summary: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        server_default=func.now(),
    )

    call: Mapped["Call"] = relationship(back_populates="audit_logs")
    violations: Mapped[list["Violation"]] = relationship(back_populates="audit_log")


class Violation(Base):
    """Detected safety or compliance violation tied to a call and policy snapshot."""

    __tablename__ = "violations"
    __table_args__ = (
        UniqueConstraint(
            "call_id", "fingerprint", name="uq_violations_call_fingerprint"
        ),
        CheckConstraint(f"category IN ({_CATEGORY_SQL})", name="ck_violations_category"),
        CheckConstraint(f"severity IN ({_SEVERITY_SQL})", name="ck_violations_severity"),
        CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name="ck_violations_confidence_range",
        ),
        CheckConstraint(
            "policy_version >= 1", name="ck_violations_policy_version_positive"
        ),
        Index("ix_violations_severity_category", "severity", "category"),
        Index("ix_violations_call_severity", "call_id", "severity"),
        Index("ix_violations_call_category", "call_id", "category"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    call_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("calls.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    policy_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("policies.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    audit_log_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("audit_logs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    policy_code: Mapped[str] = mapped_column(String(64), nullable=False)
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False)
    policy_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    turn_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    speaker: Mapped[str] = mapped_column(String(32), nullable=False, default="agent")
    rule_id: Mapped[str] = mapped_column(String(128), nullable=False)
    matched_text: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[str] = mapped_column(Text, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        server_default=func.now(),
    )

    call: Mapped["Call"] = relationship(back_populates="violations")
    policy: Mapped["Policy"] = relationship(back_populates="violations")
    audit_log: Mapped["AuditLog | None"] = relationship(back_populates="violations")


class AuditOutbox(Base):
    """Transactional outbox record ensuring reliable async audit task publication."""

    __tablename__ = "audit_outbox"
    __table_args__ = (
        CheckConstraint(f"status IN ({_OUTBOX_STATUS_SQL})", name="ck_audit_outbox_status"),
        CheckConstraint("attempts >= 0", name="ck_audit_outbox_attempts_nonneg"),
        Index("ix_audit_outbox_status_created", "status", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    call_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("calls.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=OutboxStatus.PENDING.value, index=True
    )
    task_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    dispatched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
        server_default=func.now(),
    )

    call: Mapped["Call"] = relationship(back_populates="outbox_entries")
