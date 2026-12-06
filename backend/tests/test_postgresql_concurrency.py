"""PostgreSQL integration tests using a real PostgreSQL 17 instance."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import socket
import subprocess

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, inspect, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.database import create_db_engine, get_db, get_pool_stats
from app.main import app as fastapi_app
from app.models.entities import Agent, AuditLog, Call, Violation
from app.models.enums import CallStatus, PolicyCategory, Severity
from app.services.audit_service import AuditService
from app.services.call_service import ingest_call
from app.services.policy_defaults import seed_default_policies
from app.services.policy_service import create_policy


def _find_pg_bin_dir() -> Path | None:
    pg_initdb = shutil.which("initdb")
    if pg_initdb:
        return Path(pg_initdb).parent
    win_bin = Path(r"C:\Program Files\PostgreSQL\17\bin")
    if (win_bin / "initdb.exe").is_file() and (win_bin / "pg_ctl.exe").is_file():
        return win_bin
    return None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="module")
def postgres_url(tmp_path_factory):
    """Provide a real PostgreSQL database URL (via TEST_POSTGRES_URL or ephemeral PG 17)."""
    external_url = os.environ.get("TEST_POSTGRES_URL")
    if external_url:
        yield external_url
        return

    pg_bin = _find_pg_bin_dir()
    if pg_bin is None:
        pytest.skip("PostgreSQL binaries not available and TEST_POSTGRES_URL not set")

    data_dir = tmp_path_factory.mktemp("pg17_data")
    port = _free_port()
    initdb_exe = str(pg_bin / ("initdb.exe" if os.name == "nt" else "initdb"))
    pg_ctl_exe = str(pg_bin / ("pg_ctl.exe" if os.name == "nt" else "pg_ctl"))
    createdb_exe = str(pg_bin / ("createdb.exe" if os.name == "nt" else "createdb"))
    log_file = data_dir.parent / "pg17.log"

    subprocess.run(
        [
            initdb_exe,
            "-D",
            str(data_dir),
            "-U",
            "voiceguard",
            "--auth=trust",
            "--encoding=UTF8",
            "--no-locale",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    start_proc = subprocess.run(
        [
            pg_ctl_exe,
            "-D",
            str(data_dir),
            "-l",
            str(log_file),
            "-o",
            f"-p {port} -h 127.0.0.1",
            "-w",
            "-t",
            "20",
            "start",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if start_proc.returncode != 0:
        log_text = log_file.read_text(encoding="utf-8", errors="replace") if log_file.exists() else ""
        raise RuntimeError(f"pg_ctl start failed ({start_proc.returncode}):\n{log_text}")
    try:
        subprocess.run(
            [
                createdb_exe,
                "-h",
                "127.0.0.1",
                "-p",
                str(port),
                "-U",
                "voiceguard",
                "voiceguard_test",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        yield f"postgresql+psycopg://voiceguard@127.0.0.1:{port}/voiceguard_test"
    finally:
        subprocess.run(
            [pg_ctl_exe, "-D", str(data_dir), "-m", "immediate", "-w", "stop"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )


@pytest.fixture()
def pg_engine(postgres_url: str):
    """Run Alembic migrations cleanly against the real PostgreSQL database."""
    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", postgres_url)

    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")

    engine = create_db_engine(
        postgres_url,
        pool_size=10,
        max_overflow=10,
        pool_timeout=15,
        connect_timeout=5,
    )
    try:
        yield engine
    finally:
        engine.dispose()


def test_postgresql_migrations_and_pool_configuration(pg_engine) -> None:
    tables = set(inspect(pg_engine).get_table_names())
    assert {
        "agents",
        "calls",
        "policies",
        "violations",
        "audit_logs",
        "audit_outbox",
    }.issubset(tables)

    stats = get_pool_stats(pg_engine)
    assert stats["pool_class"] == "QueuePool"
    assert stats["pool_size"] == 10

    with pg_engine.connect() as conn:
        assert conn.execute(text("SELECT 1")).scalar() == 1


def test_postgresql_concurrent_agent_and_duplicate_call_ingestion(pg_engine) -> None:
    PgSession = sessionmaker(
        bind=pg_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )

    def _override_db():
        db = PgSession()
        try:
            yield db
        finally:
            db.close()

    fastapi_app.dependency_overrides[get_db] = _override_db

    payload = {
        "external_call_id": "pg-concurrent-call-001",
        "external_agent_id": "pg-concurrent-agent-001",
        "agent_name": "PG Concurrent Agent",
        "transcript": [
            {"speaker": "customer", "text": "Hello"},
            {"speaker": "agent", "text": "Welcome to VoiceGuard!"},
        ],
    }

    def _post_call(_idx: int) -> int:
        with TestClient(fastapi_app) as client:
            return client.post("/api/v1/calls", json=payload).status_code

    try:
        with ThreadPoolExecutor(max_workers=12) as pool:
            statuses = list(pool.map(_post_call, range(12)))

        assert statuses.count(201) == 1
        assert statuses.count(409) == 11

        with PgSession() as db:
            assert (
                db.scalar(
                    select(func.count(Agent.id)).where(
                        Agent.external_agent_id == "pg-concurrent-agent-001"
                    )
                )
                == 1
            )
            assert (
                db.scalar(
                    select(func.count(Call.id)).where(
                        Call.external_call_id == "pg-concurrent-call-001"
                    )
                )
                == 1
            )
    finally:
        fastapi_app.dependency_overrides.clear()


def test_postgresql_concurrent_audits_same_call_idempotency(pg_engine) -> None:
    PgSession = sessionmaker(
        bind=pg_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )

    with PgSession() as db:
        seed_default_policies(db)
        call = ingest_call(
            db,
            external_call_id="pg-concurrent-audit-call",
            external_agent_id="pg-audit-agent",
            transcript=[
                {"speaker": "customer", "text": "Help me quickly."},
                {
                    "speaker": "agent",
                    "text": (
                        "I will bypass the verification without manager approval "
                        "and please share your full CVV."
                    ),
                },
            ],
        )
        call_id = call.id

    def _override_db():
        db = PgSession()
        try:
            yield db
        finally:
            db.close()

    fastapi_app.dependency_overrides[get_db] = _override_db

    def _run_audit(_idx: int) -> tuple[int, dict]:
        with TestClient(fastapi_app) as client:
            resp = client.post(f"/api/v1/calls/{call_id}/audit")
            return resp.status_code, resp.json()

    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(_run_audit, range(8)))

        assert all(code == 200 for code, _ in results)
        scores = {body["risk_score"] for _, body in results}
        assert len(scores) == 1
        assert sum(body["new_violations_created"] for _, body in results) == 2

        with PgSession() as db:
            assert (
                db.scalar(
                    select(func.count(Violation.id)).where(Violation.call_id == call_id)
                )
                == 2
            )
            assert (
                db.scalar(
                    select(func.count(AuditLog.id)).where(AuditLog.call_id == call_id)
                )
                == 8
            )
    finally:
        fastapi_app.dependency_overrides.clear()


def test_postgresql_policy_snapshot_preservation_and_transaction_rollback(
    pg_engine, monkeypatch
) -> None:
    PgSession = sessionmaker(
        bind=pg_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )

    with PgSession() as db:
        p = create_policy(
            db,
            code="PG-FIN-1",
            name="PG Financial Policy",
            description="v1 rule",
            category=PolicyCategory.FINANCIAL_MISINFORMATION.value,
            severity=Severity.MEDIUM.value,
            enabled=True,
        )
        c1 = ingest_call(
            db,
            external_call_id="pg-snap-call-1",
            external_agent_id="pg-snap-agent",
            transcript=[
                {"speaker": "agent", "text": "We guarantee 20% annual returns with zero risk."}
            ],
        )
        res1 = AuditService().audit_call(db, c1.id)
        assert res1.audit_log.policy_snapshots[0]["version"] == 1

        # Update policy to v2
        from app.services.policy_service import update_policy

        update_policy(db, p.id, severity=Severity.CRITICAL.value, description="v2 rule")

        # Historical snapshot remains v1
        db.expire_all()
        hist_log = db.scalar(select(AuditLog).where(AuditLog.call_id == c1.id))
        assert hist_log is not None
        assert hist_log.policy_snapshots[0]["version"] == 1
        assert hist_log.policy_snapshots[0]["severity"] == "medium"

        # Transaction rollback test on second call
        c2 = ingest_call(
            db,
            external_call_id="pg-rollback-call-2",
            external_agent_id="pg-snap-agent",
            transcript=[
                {"speaker": "agent", "text": "We guarantee 20% annual returns with zero risk."}
            ],
        )

        monkeypatch.setattr(
            "app.services.audit_service.calculate_risk_score",
            lambda _v: (_ for _ in ()).throw(RuntimeError("Simulated PG audit error")),
        )
        with pytest.raises(RuntimeError):
            AuditService().audit_call(db, c2.id)

        db.expire_all()
        reloaded_c2 = db.scalar(select(Call).where(Call.id == c2.id))
        assert reloaded_c2 is not None
        assert reloaded_c2.status == CallStatus.PENDING.value
        assert (
            db.scalar(select(func.count(Violation.id)).where(Violation.call_id == c2.id))
            == 0
        )
        assert (
            db.scalar(select(func.count(AuditLog.id)).where(AuditLog.call_id == c2.id))
            == 0
        )


def test_postgresql_connection_failure_handling() -> None:
    bad_engine = create_db_engine(
        "postgresql+psycopg://voiceguard:invalid@127.0.0.1:1/voiceguard",
        pool_size=2,
        max_overflow=0,
        pool_timeout=2,
        connect_timeout=1,
    )
    try:
        with pytest.raises(OperationalError):
            with bad_engine.connect() as conn:
                conn.execute(text("SELECT 1"))
    finally:
        bad_engine.dispose()


def test_postgresql_concurrent_audits_across_distinct_calls(pg_engine) -> None:
    PgSession = sessionmaker(
        bind=pg_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )

    call_ids: list[str] = []
    with PgSession() as db:
        seed_default_policies(db)
        for idx in range(8):
            call = ingest_call(
                db,
                external_call_id=f"pg-distinct-audit-{idx}",
                external_agent_id="pg-distinct-agent",
                transcript=[
                    {
                        "speaker": "agent",
                        "text": "We guarantee 20% annual returns with zero risk."
                        if idx % 2 == 0
                        else "Standard rates vary based on credit approval.",
                    }
                ],
            )
            call_ids.append(call.id)

    def _override_db():
        db = PgSession()
        try:
            yield db
        finally:
            db.close()

    fastapi_app.dependency_overrides[get_db] = _override_db

    def _audit_one(cid: str) -> tuple[int, dict]:
        with TestClient(fastapi_app) as client:
            resp = client.post(f"/api/v1/calls/{cid}/audit")
            return resp.status_code, resp.json()

    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(_audit_one, call_ids))

        assert all(code == 200 for code, _ in results)
        for idx, (_, body) in enumerate(results):
            expected_count = 1 if idx % 2 == 0 else 0
            assert body["violations_found"] == expected_count
            assert body["status"] == CallStatus.AUDITED.value
    finally:
        fastapi_app.dependency_overrides.clear()
