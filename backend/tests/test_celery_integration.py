"""Background processing through a real Celery worker and Redis.

Skipped unless a broker is available:  TDB_TEST_REDIS_URL=redis://127.0.0.1:6379/0 pytest backend/tests/test_celery_integration.py
The worker is a separate OS process that shares only the database and the data directory with the API,
exactly like the docker-compose deployment.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.tests.conftest import ROOT, SMALL_CSV, register

REDIS_URL = os.environ.get("TDB_TEST_REDIS_URL")
pytestmark = pytest.mark.skipif(not REDIS_URL, reason="TDB_TEST_REDIS_URL not set")


@pytest.fixture
def worker(settings):
    env = {**os.environ, "TDB_ENV": "test", "TDB_DATABASE_URL": settings.database_url, "TDB_DATA_DIR": str(settings.data_dir),
           "TDB_SECRET_KEY": settings.secret_key, "TDB_CELERY_BROKER_URL": REDIS_URL, "TDB_LOG_LEVEL": "WARNING"}
    if settings.readonly_database_url:
        env["TDB_READONLY_DATABASE_URL"] = settings.readonly_database_url
    proc = subprocess.Popen([sys.executable, "-m", "celery", "-A", "backend.celery_app", "worker", "--pool=solo", "--loglevel=WARNING"],
                            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(3)  # let it connect; tasks wait in Redis anyway, so this only avoids a slow first poll
    yield proc
    proc.terminate()
    proc.wait(timeout=10)


def test_upload_is_processed_by_a_separate_worker(settings, worker):
    from backend.celery_app import celery_app

    celery_app.conf.broker_url = REDIS_URL
    app = create_app(settings.with_overrides(jobs_mode="celery", celery_broker_url=REDIS_URL))
    with TestClient(app) as client:
        auth = register(client)
        ds = client.post("/api/datasets", headers=auth, files={"file": ("data.csv", SMALL_CSV.encode())}).json()
        assert ds["status"] in {"queued", "processing", "ready"}
        deadline = time.time() + 40
        while ds["status"] != "ready" and time.time() < deadline:
            time.sleep(0.5)
            ds = client.get(f"/api/datasets/{ds['id']}", headers=auth).json()
        assert ds["status"] == "ready", ds
        by_kind = {k["kind"]: k["total"] for k in ds["summary"]["by_kind"]}
        assert by_kind["duplicate_row"] == 1 and by_kind["date_format"] >= 4
