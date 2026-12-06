"""Test environment defaults and isolated SQLite database fixtures.

These values exist only so the application can be imported without a developer
.env file. They are not application defaults and are not used by Docker.
"""

from collections.abc import Generator
import os

os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+psycopg://voiceguard:voiceguard@127.0.0.1:1/voiceguard",
)
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6379/0")
os.environ.setdefault("CELERY_BROKER_URL", "redis://127.0.0.1:6379/0")
os.environ.setdefault("CELERY_RESULT_BACKEND", "redis://127.0.0.1:6379/1")
os.environ.setdefault("CORS_ORIGINS", "http://localhost:5173")

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.database import Base, create_db_engine, get_db
from app.main import app as fastapi_app
from app import models as _models  # noqa: F401
from app.services.policy_defaults import seed_default_policies


@pytest.fixture()
def db_session(tmp_path) -> Generator[Session, None, None]:
    """Provide an isolated SQLite database session per test."""
    db_file = tmp_path / "test_voiceguard.db"
    test_engine = create_db_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(bind=test_engine)
    TestingSessionLocal = sessionmaker(
        bind=test_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=test_engine)
        test_engine.dispose()


@pytest.fixture()
def api_client(db_session: Session) -> Generator[TestClient, None, None]:
    """FastAPI TestClient backed by the isolated SQLite test session."""

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    fastapi_app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(fastapi_app) as test_client:
            yield test_client
    finally:
        fastapi_app.dependency_overrides.clear()


@pytest.fixture()
def seeded_client(
    api_client: TestClient, db_session: Session
) -> TestClient:
    """TestClient pre-seeded with the six baseline safety policies."""
    seed_default_policies(db_session)
    return api_client
