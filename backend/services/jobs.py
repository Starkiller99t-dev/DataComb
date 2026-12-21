"""Background processing for uploads.

Three modes, one entry point (``enqueue_processing``):

* ``inline`` – run synchronously (tests, tiny deployments).
* ``thread`` – in-process thread pool (default for local dev; no Redis needed).
* ``celery`` – Redis + Celery worker (production; see backend/celery_app.py).
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

from backend.db import AppContext
from backend.services.datasets import process_dataset

log = logging.getLogger("tdb.jobs")

_pool: ThreadPoolExecutor | None = None


def _get_pool() -> ThreadPoolExecutor:
    global _pool
    if _pool is None:
        _pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="tdb-job")
    return _pool


def enqueue_processing(ctx: AppContext, dataset_id: str) -> None:
    mode = ctx.settings.jobs_mode
    if mode == "inline":
        process_dataset(ctx, dataset_id)
    elif mode == "celery":
        from backend.celery_app import process_dataset_task

        process_dataset_task.delay(dataset_id)
    else:
        _get_pool().submit(process_dataset, ctx, dataset_id)
    log.info("processing enqueued", extra={"fields": {"dataset_id": dataset_id, "mode": mode}})
