"""Transactional outbox service for reliable asynchronous audit task publication."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import AuditOutbox, Call
from app.models.enums import OutboxStatus
from app.services.exceptions import ResourceNotFoundError

logger = logging.getLogger(__name__)


def _is_postgresql(db: Session) -> bool:
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


def create_audit_outbox_entry(db: Session, call_id: str) -> AuditOutbox:
    """Persist an outbox entry for a call inside a short committed DB transaction."""
    call = db.scalar(select(Call).where(Call.id == call_id))
    if call is None:
        raise ResourceNotFoundError(f"Call {call_id!r} not found")

    outbox = AuditOutbox(
        call_id=call.id,
        status=OutboxStatus.PENDING.value,
        attempts=0,
    )
    db.add(outbox)
    db.commit()
    db.refresh(outbox)
    return outbox


def dispatch_outbox_entry(db: Session, outbox_id: str) -> AuditOutbox:
    """Publish a Celery task outside any open DB transaction, then update outbox status."""
    from app.workers.tasks import audit_call_task

    outbox = db.scalar(select(AuditOutbox).where(AuditOutbox.id == outbox_id))
    if outbox is None:
        raise ResourceNotFoundError(f"AuditOutbox {outbox_id!r} not found")

    call_id = outbox.call_id
    # Release any read transaction before making the external broker network call.
    db.commit()

    try:
        async_result = audit_call_task.apply_async(args=[call_id, outbox_id])
        outbox = db.scalar(select(AuditOutbox).where(AuditOutbox.id == outbox_id))
        if outbox is not None:
            outbox.status = OutboxStatus.DISPATCHED.value
            outbox.task_id = str(async_result.id)
            outbox.attempts += 1
            outbox.dispatched_at = datetime.now(timezone.utc)
            outbox.last_error = None
            db.commit()
            db.refresh(outbox)
    except Exception as exc:
        db.rollback()
        logger.warning(
            "Failed to publish audit task to Celery broker; outbox remains pending",
            extra={"outbox_id": outbox_id, "call_id": call_id, "error": str(exc)},
        )
        outbox = db.scalar(select(AuditOutbox).where(AuditOutbox.id == outbox_id))
        if outbox is not None:
            outbox.attempts += 1
            outbox.last_error = str(exc)[:1000]
            db.commit()
            db.refresh(outbox)

    assert outbox is not None
    return outbox


def enqueue_call_audit(db: Session, call_id: str) -> AuditOutbox:
    """Persist an outbox record and attempt immediate non-blocking broker publication."""
    outbox = create_audit_outbox_entry(db, call_id)
    return dispatch_outbox_entry(db, outbox.id)


def dispatch_pending_outbox(db: Session, limit: int = 50) -> int:
    """Publish pending outbox records in small batches. Returns count dispatched."""
    stmt = (
        select(AuditOutbox.id)
        .where(AuditOutbox.status == OutboxStatus.PENDING.value)
        .order_by(AuditOutbox.created_at.asc())
        .limit(limit)
    )
    if _is_postgresql(db):
        stmt = stmt.with_for_update(skip_locked=True)

    pending_ids = list(db.scalars(stmt).all())
    db.commit()

    dispatched = 0
    for outbox_id in pending_ids:
        entry = dispatch_outbox_entry(db, outbox_id)
        if entry.status == OutboxStatus.DISPATCHED.value:
            dispatched += 1
    return dispatched
