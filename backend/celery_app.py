"""Celery worker entry point (production background processing).

Run with:  celery -A backend.celery_app worker --loglevel=INFO
Requires TDB_CELERY_BROKER_URL (e.g. redis://redis:6379/0) and the same TDB_* settings as the API.
"""

from __future__ import annotations

import os

from celery import Celery

from backend.config import Settings
from backend.db import build_context
from backend.logging_config import configure_logging
from backend.services.datasets import process_dataset

broker = os.environ.get("TDB_CELERY_BROKER_URL", "redis://localhost:6379/0")
celery_app = Celery("tdb", broker=broker, backend=None)
celery_app.conf.update(task_acks_late=True, worker_prefetch_multiplier=1, task_time_limit=15 * 60)

_ctx = None


def _context():
    global _ctx
    if _ctx is None:
        settings = Settings.from_env()
        configure_logging(settings.log_level)
        _ctx = build_context(settings)
    return _ctx


@celery_app.task(name="tdb.process_dataset", autoretry_for=(OSError,), retry_backoff=True, max_retries=3)
def process_dataset_task(dataset_id: str) -> None:
    process_dataset(_context(), dataset_id)
