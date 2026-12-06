"""SQLAlchemy engine and session factory supporting PostgreSQL and SQLite."""

from collections.abc import Generator
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import QueuePool, StaticPool

from app.config import settings


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


def create_db_engine(
    database_url: str,
    *,
    pool_size: int | None = None,
    max_overflow: int | None = None,
    pool_timeout: int | None = None,
    pool_recycle: int | None = None,
    connect_timeout: int | None = None,
) -> Engine:
    """Create a SQLAlchemy engine configured for SQLite or PostgreSQL."""
    if database_url.startswith("sqlite"):
        kwargs: dict[str, Any] = {
            "connect_args": {"check_same_thread": False, "timeout": 30},
            "pool_pre_ping": True,
        }
        if ":memory:" in database_url:
            kwargs["poolclass"] = StaticPool
        db_engine = create_engine(database_url, **kwargs)

        @event.listens_for(db_engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.close()

        return db_engine

    return create_engine(
        database_url,
        poolclass=QueuePool,
        pool_pre_ping=True,
        pool_size=pool_size if pool_size is not None else settings.db_pool_size,
        max_overflow=max_overflow if max_overflow is not None else settings.db_max_overflow,
        pool_timeout=pool_timeout if pool_timeout is not None else settings.db_pool_timeout,
        pool_recycle=pool_recycle if pool_recycle is not None else settings.db_pool_recycle,
        connect_args={
            "connect_timeout": (
                connect_timeout if connect_timeout is not None else settings.db_connect_timeout
            )
        },
    )


def get_pool_stats(target_engine: Engine) -> dict[str, Any]:
    """Return current SQLAlchemy pool utilization metrics when supported."""
    pool = target_engine.pool
    stats: dict[str, Any] = {"pool_class": type(pool).__name__}
    if isinstance(pool, QueuePool):
        stats.update(
            {
                "pool_size": pool.size(),
                "checked_in": pool.checkedin(),
                "checked_out": pool.checkedout(),
                "overflow": pool.overflow(),
            }
        )
    return stats


engine = create_db_engine(settings.database_url)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


def get_db() -> Generator[Session, None, None]:
    """Yield a request-scoped database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
