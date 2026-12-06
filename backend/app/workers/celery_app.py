"""Celery application configured from environment variables."""

from celery import Celery

from app.config import settings

celery_app = Celery(
    "voiceguard",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    broker_connection_retry_on_startup=True,
    result_backend_transport_options={"retry_on_timeout": True},
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_soft_time_limit=60,
    task_time_limit=120,
    broker_transport_options={"visibility_timeout": 3600},
)

celery_app.autodiscover_tasks(["app.workers"], force=True)
