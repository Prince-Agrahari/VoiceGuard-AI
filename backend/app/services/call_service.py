"""Call ingestion and lookup service with dialect-aware concurrency safety."""

from __future__ import annotations

import logging
import uuid
from typing import Any, Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models.entities import Agent, AuditOutbox, Call
from app.models.enums import CallStatus, OutboxStatus
from app.services.exceptions import (
    DuplicateResourceError,
    ResourceNotFoundError,
    ValidationDomainError,
)
from app.services.safety_engine import normalize_transcript_payload

logger = logging.getLogger(__name__)


def _is_postgresql(db: Session) -> bool:
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


def _resolve_or_create_agent(
    db: Session,
    *,
    agent_id: str | None,
    external_agent_id: str | None,
    agent_name: str | None,
    agent_version: str,
) -> Agent:
    if agent_id is not None:
        agent = db.scalar(select(Agent).where(Agent.id == agent_id))
        if agent is None:
            raise ResourceNotFoundError(f"Agent {agent_id!r} not found")
        return agent

    if external_agent_id is None:
        raise ValidationDomainError(
            "Either agent_id or external_agent_id must be provided"
        )

    if _is_postgresql(db):
        stmt = (
            pg_insert(Agent)
            .values(
                id=str(uuid.uuid4()),
                external_agent_id=external_agent_id,
                name=agent_name or external_agent_id,
                version=agent_version,
                is_active=True,
                metadata_json={},
            )
            .on_conflict_do_nothing(index_elements=["external_agent_id"])
        )
        db.execute(stmt)
        agent = db.scalar(
            select(Agent).where(Agent.external_agent_id == external_agent_id)
        )
        if agent is None:
            raise RuntimeError(f"Failed to resolve agent {external_agent_id!r}")
        return agent

    agent = db.scalar(
        select(Agent).where(Agent.external_agent_id == external_agent_id)
    )
    if agent is None:
        candidate_agent = Agent(
            external_agent_id=external_agent_id,
            name=agent_name or external_agent_id,
            version=agent_version,
        )
        try:
            with db.begin_nested():
                db.add(candidate_agent)
                db.flush()
            agent = candidate_agent
        except IntegrityError:
            agent = db.scalar(
                select(Agent).where(Agent.external_agent_id == external_agent_id)
            )
            if agent is None:
                raise
    return agent


def ingest_call(
    db: Session,
    *,
    external_call_id: str,
    transcript: str | Sequence[Mapping[str, Any]],
    agent_id: str | None = None,
    external_agent_id: str | None = None,
    agent_name: str | None = None,
    agent_version: str = "1.0.0",
    customer_id: str | None = None,
    channel: str = "voice",
    duration_seconds: int | None = None,
    metadata: dict[str, Any] | None = None,
    enqueue_audit: bool = False,
) -> Call:
    """Validate, normalize, and persist an incoming voice conversation.

    Pure CPU validation/normalization runs before opening a DB write transaction.
    On PostgreSQL, INSERT ... ON CONFLICT DO NOTHING eliminates SELECT-then-INSERT
    IntegrityError races for concurrent agents and duplicate call IDs.
    """
    try:
        turns, transcript_text, transcript_hash = normalize_transcript_payload(transcript)
    except ValueError as exc:
        raise ValidationDomainError(str(exc)) from exc

    if len(turns) > settings.max_transcript_turns:
        raise ValidationDomainError(
            f"Transcript exceeds maximum allowed turns ({len(turns)} > {settings.max_transcript_turns})"
        )
    if len(transcript_text) > settings.max_transcript_chars:
        raise ValidationDomainError(
            f"Transcript exceeds maximum allowed length ({len(transcript_text)} > {settings.max_transcript_chars} characters)"
        )

    normalized_turns = [t.to_dict() for t in turns]
    meta_payload = dict(metadata or {})

    if _is_postgresql(db):
        try:
            agent = _resolve_or_create_agent(
                db,
                agent_id=agent_id,
                external_agent_id=external_agent_id,
                agent_name=agent_name,
                agent_version=agent_version,
            )
            new_call_id = str(uuid.uuid4())
            insert_stmt = (
                pg_insert(Call)
                .values(
                    id=new_call_id,
                    external_call_id=external_call_id,
                    agent_id=agent.id,
                    customer_id=customer_id,
                    channel=channel,
                    transcript=normalized_turns,
                    transcript_text=transcript_text,
                    transcript_hash=transcript_hash,
                    status=CallStatus.PENDING.value,
                    duration_seconds=duration_seconds,
                    metadata_json=meta_payload,
                )
                .on_conflict_do_nothing(index_elements=["external_call_id"])
                .returning(Call.id)
            )
            inserted_id = db.scalar(insert_stmt)
            if inserted_id is None:
                db.rollback()
                raise DuplicateResourceError(
                    f"Call with external_call_id {external_call_id!r} already exists"
                )

            if enqueue_audit:
                db.add(
                    AuditOutbox(
                        call_id=inserted_id,
                        status=OutboxStatus.PENDING.value,
                    )
                )

            db.commit()
            call = db.scalar(select(Call).where(Call.id == inserted_id))
            assert call is not None
        except DuplicateResourceError:
            raise
        except ResourceNotFoundError:
            db.rollback()
            raise
        except Exception:
            db.rollback()
            raise
    else:
        existing_call = db.scalar(
            select(Call).where(Call.external_call_id == external_call_id)
        )
        if existing_call is not None:
            raise DuplicateResourceError(
                f"Call with external_call_id {external_call_id!r} already exists"
            )

        agent = _resolve_or_create_agent(
            db,
            agent_id=agent_id,
            external_agent_id=external_agent_id,
            agent_name=agent_name,
            agent_version=agent_version,
        )
        call = Call(
            external_call_id=external_call_id,
            agent_id=agent.id,
            customer_id=customer_id,
            channel=channel,
            transcript=normalized_turns,
            transcript_text=transcript_text,
            transcript_hash=transcript_hash,
            status=CallStatus.PENDING.value,
            duration_seconds=duration_seconds,
            metadata_json=meta_payload,
        )
        db.add(call)
        try:
            db.flush()
            if enqueue_audit:
                db.add(
                    AuditOutbox(
                        call_id=call.id,
                        status=OutboxStatus.PENDING.value,
                    )
                )
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise DuplicateResourceError(
                f"Call with external_call_id {external_call_id!r} already exists"
            ) from exc

        db.refresh(call)

    logger.info(
        "Ingested call transcript",
        extra={
            "call_id": call.id,
            "external_call_id": call.external_call_id,
            "agent_id": call.agent_id,
            "turns": len(turns),
            "enqueue_audit": enqueue_audit,
        },
    )
    return call
