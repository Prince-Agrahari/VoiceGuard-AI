"""Aggregated /api/v1 router."""

from fastapi import APIRouter

from app.api.analytics import router as analytics_router
from app.api.calls import router as calls_router
from app.api.policies import router as policies_router
from app.api.violations import router as violations_router

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(calls_router)
api_v1_router.include_router(policies_router)
api_v1_router.include_router(violations_router)
api_v1_router.include_router(analytics_router)
