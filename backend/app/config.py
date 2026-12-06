"""Environment-based application settings.

Credentials and service URLs are read from the process environment or a local
.env file. This module does not embed connection passwords.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _env_files() -> tuple[Path, ...]:
    backend_root = Path(__file__).resolve().parents[1]
    repo_root = Path(__file__).resolve().parents[2]
    candidates = (
        Path.cwd() / ".env",
        repo_root / ".env",
        backend_root / ".env",
    )
    seen: set[Path] = set()
    existing: list[Path] = []
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved in seen or not resolved.is_file():
            continue
        seen.add(resolved)
        existing.append(resolved)
    return tuple(existing)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_env_files() or None,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "VoiceGuard AI"
    app_env: str = "development"
    log_level: str = "INFO"

    database_url: str = Field(validation_alias="DATABASE_URL")
    db_pool_size: int = Field(default=10, ge=1, validation_alias="DB_POOL_SIZE")
    db_max_overflow: int = Field(default=20, ge=0, validation_alias="DB_MAX_OVERFLOW")
    db_pool_timeout: int = Field(default=30, ge=1, validation_alias="DB_POOL_TIMEOUT")
    db_pool_recycle: int = Field(default=1800, ge=60, validation_alias="DB_POOL_RECYCLE")
    db_connect_timeout: int = Field(default=5, ge=1, validation_alias="DB_CONNECT_TIMEOUT")
    redis_url: str = Field(validation_alias="REDIS_URL")
    celery_broker_url: str = Field(validation_alias="CELERY_BROKER_URL")
    celery_result_backend: str = Field(validation_alias="CELERY_RESULT_BACKEND")
    cors_origins: str = Field(default="http://localhost:5173", validation_alias="CORS_ORIGINS")
    max_transcript_chars: int = Field(default=100_000, ge=100, validation_alias="MAX_TRANSCRIPT_CHARS")
    max_transcript_turns: int = Field(default=1_000, ge=1, validation_alias="MAX_TRANSCRIPT_TURNS")
    seed_default_policies: bool = Field(default=False, validation_alias="SEED_DEFAULT_POLICIES")

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
