"""Worker tasks for infrastructure checks and reliable idempotent call auditing."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import InterfaceError, OperationalError

from app.database import SessionLocal
from app.models.entities import AuditLog, AuditOutbox, Call
from app.models.enums import AuditStatus, CallStatus, OutboxStatus
from app.services.audit_service import AuditService
from app.services.outbox_service import dispatch_pending_outbox
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)

TRANSIENT_DB_ERRORS = (OperationalError, InterfaceError)


def _mark_call_processing(call_id: str) -> None:
    """Transition call status from pending/failed to processing in a short transaction."""
    db = SessionLocal()
    try:
        call = db.scalar(select(Call).where(Call.id == call_id))
        if call is not None and call.status in (
            CallStatus.PENDING.value,
            CallStatus.FAILED.value,
        ):
            call.status = CallStatus.PROCESSING.value
            db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _record_audit_failure(
    call_id: str, outbox_id: str | None, error_message: str
) -> None:
    """Persist terminal failure state on Call, AuditLog, and AuditOutbox."""
    now = datetime.now(timezone.utc)
    db = SessionLocal()
    try:
        call = db.scalar(select(Call).where(Call.id == call_id))
        if call is not None and call.status != CallStatus.AUDITED.value:
            call.status = CallStatus.FAILED.value

        db.add(
            AuditLog(
                call_id=call_id,
                status=AuditStatus.FAILED.value,
                risk_score=float(call.risk_score or 0.0) if call is not None else 0.0,
                risk_level=(
                    str(call.risk_level or "low") if call is not None else "low"
                ),
                violations_found=0,
                policies_evaluated_count=0,
                policy_snapshots=[],
                summary={"error": error_message[:500]},
                error_message=error_message[:2000],
                started_at=now,
                completed_at=now,
            )
        )
        if outbox_id is not None:
            outbox = db.scalar(
                select(AuditOutbox).where(AuditOutbox.id == outbox_id)
            )
            if outbox is not None:
                outbox.status = OutboxStatus.FAILED.value
                outbox.last_error = error_message[:1000]
                outbox.completed_at = now
        db.commit()
    except Exception:
        db.rollback()
        logger.exception(
            "Failed to persist audit failure state",
            extra={"call_id": call_id, "outbox_id": outbox_id},
        )
    finally:
        db.close()


@celery_app.task(name="voiceguard.ping")
def ping() -> str:
    """Infrastructure liveness task."""
    return "pong"


@celery_app.task(
    bind=True,
    name="voiceguard.audit_call",
    max_retries=3,
    acks_late=True,
    reject_on_worker_lost=True,
)
def audit_call_task(
    self, call_id: str, outbox_id: str | None = None
) -> dict[str, object]:
    """Run idempotent safety audit for an ingested call with transient DB retries."""
    try:
        _mark_call_processing(call_id)
        db = SessionLocal()
        try:
            result = AuditService().audit_call(db, call_id, outbox_id=outbox_id)
            return {
                "call_id": result.call.id,
                "audit_log_id": result.audit_log.id,
                "status": result.call.status,
                "risk_score": result.call.risk_score,
                "risk_level": result.call.risk_level,
                "violations_found": result.audit_log.violations_found,
                "new_violations_created": result.new_violations_created,
                "repeated_audit": result.repeated_audit,
            }
        finally:
            db.close()
    except TRANSIENT_DB_ERRORS as exc:
        if self.request.retries < self.max_retries:
            countdown = min(60, 2 ** (self.request.retries + 1))
            logger.warning(
                "Transient DB error during audit_call_task; retrying",
                extra={
                    "call_id": call_id,
                    "attempt": self.request.retries + 1,
                    "countdown": countdown,
                    "error": str(exc),
                },
            )
            raise self.retry(exc=exc, countdown=countdown)
        _record_audit_failure(call_id, outbox_id, str(exc))
        raise
    except Exception as exc:
        _record_audit_failure(call_id, outbox_id, str(exc))
        raise


@celery_app.task(name="voiceguard.dispatch_outbox")
def dispatch_outbox_task(limit: int = 50) -> int:
    """Sweep pending audit outbox records and publish them to Celery."""
    db = SessionLocal()
    try:
        return dispatch_pending_outbox(db, limit=limit)
    finally:
        db.close()
