"""Liveness and database readiness endpoints."""

import logging

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse

from app.config import settings
from app.schemas.health import DatabaseHealthResponse, HealthResponse
from app.services.health import check_database

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok", service=settings.app_name)


@router.get(
    "/health/db",
    response_model=DatabaseHealthResponse,
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": DatabaseHealthResponse,
            "description": "PostgreSQL is unreachable",
        }
    },
)
def health_db() -> DatabaseHealthResponse | JSONResponse:
    try:
        check_database()
    except Exception:
        logger.exception("Database health endpoint failed")
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=DatabaseHealthResponse(
                status="unavailable",
                database="disconnected",
            ).model_dump(),
        )
    return DatabaseHealthResponse(status="ok", database="connected")
