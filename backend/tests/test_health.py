"""Health endpoint and worker configuration tests."""

import os

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.workers.celery_app import celery_app

client = TestClient(app)


def test_settings_are_read_from_the_environment() -> None:
    assert settings.database_url == os.environ["DATABASE_URL"]
    assert settings.redis_url == os.environ["REDIS_URL"]
    assert settings.celery_broker_url == os.environ["CELERY_BROKER_URL"]
    assert settings.celery_result_backend == os.environ["CELERY_RESULT_BACKEND"]


def test_health_returns_ok() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "VoiceGuard AI"}


def test_health_allows_configured_frontend_origin() -> None:
    response = client.get("/health", headers={"Origin": "http://localhost:5173"})

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_health_db_reports_disconnected_when_postgres_is_unreachable() -> None:
    response = client.get("/health/db")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "database": "disconnected"}


def test_health_db_reports_connected_when_check_succeeds(monkeypatch) -> None:
    monkeypatch.setattr("app.api.health.check_database", lambda: None)

    response = client.get("/health/db")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "connected"}


def test_celery_uses_redis_broker_and_registers_ping() -> None:
    assert celery_app.conf.broker_url == os.environ["CELERY_BROKER_URL"]
    assert celery_app.conf.result_backend == os.environ["CELERY_RESULT_BACKEND"]
    assert "voiceguard.ping" in celery_app.tasks
