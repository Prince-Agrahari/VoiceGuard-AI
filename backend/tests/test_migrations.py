"""Alembic migration upgrade/downgrade verification against SQLite."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

from app.database import create_db_engine


def test_alembic_upgrade_and_downgrade_sqlite(tmp_path) -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    db_path = tmp_path / "alembic_test.db"
    db_url = f"sqlite:///{db_path}"

    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(alembic_cfg, "head")

    check_engine = create_db_engine(db_url)
    try:
        tables = set(inspect(check_engine).get_table_names())
        assert {
            "agents",
            "calls",
            "policies",
            "violations",
            "audit_logs",
            "audit_outbox",
        }.issubset(tables)
    finally:
        check_engine.dispose()

    command.downgrade(alembic_cfg, "base")

    check_engine_after = create_db_engine(db_url)
    try:
        tables_after = set(inspect(check_engine_after).get_table_names())
        assert not (
            {
                "agents",
                "calls",
                "policies",
                "violations",
                "audit_logs",
                "audit_outbox",
            }
            & tables_after
        )
    finally:
        check_engine_after.dispose()
