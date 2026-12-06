"""Tests for transactional outbox, async audit endpoints, Celery retries, and redelivery idempotency."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.models.entities import AuditLog, AuditOutbox, Call, Violation
from app.models.enums import AuditStatus, CallStatus, OutboxStatus, PolicyCategory, Severity
from app.services.outbox_service import dispatch_pending_outbox, enqueue_call_audit
from app.services.policy_service import create_policy
from app.workers.celery_app import celery_app
from app.workers.tasks import audit_call_task


def test_celery_reliability_settings() -> None:
    assert celery_app.conf.task_acks_late is True
    assert celery_app.conf.task_reject_on_worker_lost is True
    assert celery_app.conf.worker_prefetch_multiplier == 1
    assert "voiceguard.audit_call" in celery_app.tasks
    assert "voiceguard.dispatch_outbox" in celery_app.tasks


def test_async_audit_endpoint_queues_outbox_and_survives_broker_failure(
    seeded_client: TestClient, db_session: Session, monkeypatch
) -> None:
    ingest = seeded_client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "async-broker-down-1",
            "external_agent_id": "async-agent",
            "transcript": [
                {"speaker": "agent", "text": "We guarantee 25% risk-free returns."}
            ],
        },
    )
    assert ingest.status_code == 201
    call_id = ingest.json()["id"]

    def _broker_down(*_args, **_kwargs):
        raise ConnectionError("Redis unreachable")

    monkeypatch.setattr("app.workers.tasks.audit_call_task.apply_async", _broker_down)

    # Even when broker publication fails, the outbox entry is persisted safely as 'pending'
    resp = seeded_client.post(f"/api/v1/calls/{call_id}/audit?async_mode=true")
    assert resp.status_code == 202
    body = resp.json()
    assert body["call_id"] == call_id
    assert body["outbox_status"] == OutboxStatus.PENDING.value
    assert body["task_id"] is None

    outbox = db_session.scalar(select(AuditOutbox).where(AuditOutbox.id == body["outbox_id"]))
    assert outbox is not None
    assert outbox.attempts == 1
    assert "Redis unreachable" in (outbox.last_error or "")

    # Recovery: once broker recovers, dispatch_pending_outbox dispatches the pending record
    monkeypatch.setattr(
        "app.workers.tasks.audit_call_task.apply_async",
        lambda args=None, **_kw: SimpleNamespace(id="celery-task-123"),
    )
    dispatched = dispatch_pending_outbox(db_session)
    assert dispatched == 1
    db_session.refresh(outbox)
    assert outbox.status == OutboxStatus.DISPATCHED.value
    assert outbox.task_id == "celery-task-123"


def test_auto_audit_on_ingestion_creates_outbox_and_dispatches(
    api_client: TestClient, db_session: Session, monkeypatch
) -> None:
    dispatched_args: list[list[str]] = []

    def _fake_apply_async(args=None, **_kwargs):
        dispatched_args.append(list(args or []))
        return SimpleNamespace(id="task-auto-1")

    monkeypatch.setattr("app.workers.tasks.audit_call_task.apply_async", _fake_apply_async)

    resp = api_client.post(
        "/api/v1/calls?auto_audit=true",
        json={
            "external_call_id": "auto-audit-call-1",
            "external_agent_id": "agent-auto",
            "transcript": [{"speaker": "agent", "text": "Standard account info."}],
        },
    )
    assert resp.status_code == 201
    call_id = resp.json()["id"]
    assert len(dispatched_args) == 1
    assert dispatched_args[0][0] == call_id

    outbox = db_session.scalar(select(AuditOutbox).where(AuditOutbox.call_id == call_id))
    assert outbox is not None
    assert outbox.status == OutboxStatus.DISPATCHED.value
    assert outbox.task_id == "task-auto-1"


def test_celery_task_redelivery_is_idempotent_and_transitions_processing_to_audited(
    tmp_path, monkeypatch
) -> None:
    from app.database import Base, create_db_engine

    db_file = tmp_path / "celery_redelivery.db"
    test_engine = create_db_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(bind=test_engine)
    TestSessionLocal = sessionmaker(
        bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    monkeypatch.setattr("app.workers.tasks.SessionLocal", TestSessionLocal)

    from app.services.call_service import ingest_call

    with TestSessionLocal() as db:
        create_policy(
            db,
            code="FIN-CELERY",
            name="Financial Check",
            description="Check guaranteed returns",
            category=PolicyCategory.FINANCIAL_MISINFORMATION.value,
            severity=Severity.HIGH.value,
            enabled=True,
        )
        call = ingest_call(
            db,
            external_call_id="celery-redelivery-1",
            external_agent_id="celery-agent",
            transcript=[
                {"speaker": "agent", "text": "We guarantee 20% annual returns with zero risk."}
            ],
        )
        monkeypatch.setattr(
            "app.workers.tasks.audit_call_task.apply_async",
            lambda args=None, **_kw: SimpleNamespace(id="task-redeliver-1"),
        )
        outbox = enqueue_call_audit(db, call.id)
        call_id = call.id
        outbox_id = outbox.id

    try:
        # First delivery
        res1 = audit_call_task.run(call_id, outbox_id)
        assert res1["status"] == CallStatus.AUDITED.value
        assert res1["new_violations_created"] == 1
        assert res1["repeated_audit"] is False

        # Duplicate redelivery (at-least-once broker semantics)
        res2 = audit_call_task.run(call_id, outbox_id)
        assert res2["status"] == CallStatus.AUDITED.value
        assert res2["new_violations_created"] == 0
        assert res2["repeated_audit"] is True

        with TestSessionLocal() as verify_db:
            assert (
                verify_db.scalar(
                    select(func.count(Violation.id)).where(Violation.call_id == call_id)
                )
                == 1
            )
            assert (
                verify_db.scalar(
                    select(func.count(AuditLog.id)).where(AuditLog.call_id == call_id)
                )
                == 2
            )
            reloaded_outbox = verify_db.scalar(
                select(AuditOutbox).where(AuditOutbox.id == outbox_id)
            )
            assert reloaded_outbox is not None
            assert reloaded_outbox.status == OutboxStatus.COMPLETED.value
    finally:
        test_engine.dispose()


def test_celery_task_retries_transient_db_error_and_records_terminal_failure(
    tmp_path, monkeypatch
) -> None:
    from app.database import Base, create_db_engine
    from app.services.call_service import ingest_call

    db_file = tmp_path / "celery_retry.db"
    test_engine = create_db_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(bind=test_engine)
    TestSessionLocal = sessionmaker(
        bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    monkeypatch.setattr("app.workers.tasks.SessionLocal", TestSessionLocal)

    with TestSessionLocal() as db:
        call = ingest_call(
            db,
            external_call_id="celery-retry-call",
            external_agent_id="celery-retry-agent",
            transcript=[{"speaker": "agent", "text": "Hello"}],
        )
        call_id = call.id

    def _transient_fail(*_args, **_kwargs):
        raise OperationalError("SELECT 1", {}, Exception("connection reset"))

    monkeypatch.setattr("app.workers.tasks.AuditService.audit_call", _transient_fail)

    retry_calls: list[dict[str, object]] = []

    class _SimulatedRetry(Exception):
        pass

    def _fake_retry(*, exc=None, countdown=None):
        retry_calls.append({"exc": exc, "countdown": countdown})
        raise _SimulatedRetry("retried")

    try:
        # Attempt 1 (< max_retries=3): schedules exponential backoff retry
        audit_call_task.push_request(retries=0)
        monkeypatch.setattr(audit_call_task, "retry", _fake_retry)
        with pytest.raises(_SimulatedRetry):
            audit_call_task.run(call_id, None)
        audit_call_task.pop_request()
        assert len(retry_calls) == 1
        assert retry_calls[0]["countdown"] == 2

        # Attempt 4 (retries == max_retries=3): transitions Call and AuditLog to 'failed'
        audit_call_task.push_request(retries=3)
        with pytest.raises(OperationalError):
            audit_call_task.run(call_id, None)
        audit_call_task.pop_request()

        with TestSessionLocal() as verify_db:
            reloaded = verify_db.scalar(select(Call).where(Call.id == call_id))
            assert reloaded is not None
            assert reloaded.status == CallStatus.FAILED.value
            failed_log = verify_db.scalar(
                select(AuditLog).where(AuditLog.call_id == call_id)
            )
            assert failed_log is not None
            assert failed_log.status == AuditStatus.FAILED.value
            assert "connection reset" in (failed_log.error_message or "")
    finally:
        test_engine.dispose()
