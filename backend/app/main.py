"""FastAPI application entrypoint."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.health import router as health_router
from app.api.router import api_v1_router
from app.config import settings
from app.database import SessionLocal
from app.services.exceptions import (
    DuplicateResourceError,
    ResourceNotFoundError,
    ValidationDomainError,
)
from app.services.policy_defaults import seed_default_policies

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Optionally seed baseline policies when explicitly configured."""
    if settings.seed_default_policies:
        db = SessionLocal()
        try:
            seed_default_policies(db)
        except Exception:
            logger.exception("Failed to seed default policies during startup")
            db.rollback()
        finally:
            db.close()
    yield


app = FastAPI(title=settings.app_name, version="0.2.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


@app.exception_handler(ResourceNotFoundError)
async def handle_not_found(
    _request: Request, exc: ResourceNotFoundError
) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content={"detail": str(exc)},
    )


@app.exception_handler(DuplicateResourceError)
async def handle_duplicate(
    _request: Request, exc: DuplicateResourceError
) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={"detail": str(exc)},
    )


@app.exception_handler(ValidationDomainError)
async def handle_validation_domain_error(
    _request: Request, exc: ValidationDomainError
) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={"detail": str(exc)},
    )


app.include_router(health_router)
app.include_router(api_v1_router)
