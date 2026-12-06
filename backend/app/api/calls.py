"""Call ingestion, retrieval, and audit API endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.database import get_db
from app.models.entities import AuditOutbox, Call
from app.models.enums import CallStatus, RiskLevel
from app.schemas.calls import (
    AuditQueuedResponse,
    AuditRunResponse,
    CallCreateRequest,
    CallDetailResponse,
    CallListResponse,
    CallResponse,
)
from app.schemas.violations import ViolationResponse
from app.services.audit_service import AuditService
from app.services.call_service import ingest_call
from app.services.outbox_service import dispatch_outbox_entry, enqueue_call_audit

router = APIRouter(prefix="/calls", tags=["calls"])


@router.post("", response_model=CallResponse, status_code=status.HTTP_201_CREATED)
def create_call(
    payload: CallCreateRequest,
    auto_audit: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> Call:
    """Ingest a new voice-agent call transcript (optionally enqueueing async audit)."""
    transcript_input: str | list[dict[str, object]]
    if isinstance(payload.transcript, str):
        transcript_input = payload.transcript
    else:
        transcript_input = [turn.model_dump() for turn in payload.transcript]

    call = ingest_call(
        db,
        external_call_id=payload.external_call_id,
        transcript=transcript_input,
        agent_id=payload.agent_id,
        external_agent_id=payload.external_agent_id,
        agent_name=payload.agent_name,
        agent_version=payload.agent_version,
        customer_id=payload.customer_id,
        channel=payload.channel,
        duration_seconds=payload.duration_seconds,
        metadata=payload.metadata,
        enqueue_audit=auto_audit,
    )
    if auto_audit:
        outbox = db.scalar(
            select(AuditOutbox)
            .where(AuditOutbox.call_id == call.id)
            .order_by(AuditOutbox.created_at.desc())
            .limit(1)
        )
        if outbox is not None:
            dispatch_outbox_entry(db, outbox.id)
    return call


@router.get("", response_model=CallListResponse)
def list_calls(
    status_filter: CallStatus | None = Query(default=None, alias="status"),
    risk_level: RiskLevel | None = Query(default=None),
    agent_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> CallListResponse:
    """List ingested calls with optional status, risk level, and agent filters."""
    stmt = select(Call)
    count_stmt = select(func.count(Call.id))

    if status_filter is not None:
        stmt = stmt.where(Call.status == status_filter.value)
        count_stmt = count_stmt.where(Call.status == status_filter.value)
    if risk_level is not None:
        stmt = stmt.where(Call.risk_level == risk_level.value)
        count_stmt = count_stmt.where(Call.risk_level == risk_level.value)
    if agent_id is not None:
        stmt = stmt.where(Call.agent_id == agent_id)
        count_stmt = count_stmt.where(Call.agent_id == agent_id)

    total = int(db.scalar(count_stmt) or 0)
    items = list(
        db.scalars(
            stmt.order_by(Call.created_at.desc(), Call.id.desc())
            .offset(offset)
            .limit(limit)
        ).all()
    )
    return CallListResponse(
        items=[CallResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{call_id}", response_model=CallDetailResponse)
def get_call(
    call_id: str,
    db: Session = Depends(get_db),
) -> Call:
    """Retrieve full details, violations, and audit logs for a specific call."""
    call = db.scalar(
        select(Call)
        .options(
            selectinload(Call.agent),
            selectinload(Call.violations),
            selectinload(Call.audit_logs),
        )
        .where(Call.id == call_id)
    )
    if call is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Call {call_id!r} not found",
        )
    return call


@router.post(
    "/{call_id}/audit",
    response_model=AuditRunResponse,
    responses={
        status.HTTP_202_ACCEPTED: {
            "model": AuditQueuedResponse,
            "description": "Audit queued asynchronously via transactional outbox",
        }
    },
)
def audit_call(
    call_id: str,
    async_mode: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> AuditRunResponse | JSONResponse:
    """Execute safety audit synchronously (default) or enqueue via transactional outbox."""
    if async_mode:
        outbox = enqueue_call_audit(db, call_id)
        call = db.scalar(select(Call).where(Call.id == call_id))
        queued = AuditQueuedResponse(
            call_id=call_id,
            outbox_id=outbox.id,
            task_id=outbox.task_id,
            outbox_status=outbox.status,
            call_status=call.status if call is not None else CallStatus.PENDING.value,
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=queued.model_dump(),
        )

    result = AuditService().audit_call(db, call_id)
    return AuditRunResponse(
        call_id=result.call.id,
        audit_log_id=result.audit_log.id,
        status=result.call.status,
        risk_score=float(result.call.risk_score or 0.0),
        risk_level=str(result.call.risk_level or RiskLevel.LOW.value),
        violations_found=result.audit_log.violations_found,
        new_violations_created=result.new_violations_created,
        policies_evaluated_count=result.audit_log.policies_evaluated_count,
        repeated_audit=result.repeated_audit,
        policy_snapshots=list(result.audit_log.policy_snapshots or []),
        violations=[ViolationResponse.model_validate(v) for v in result.violations],
    )
