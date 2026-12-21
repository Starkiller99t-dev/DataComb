from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend.config import Settings  # noqa: E402
from backend.main import create_app  # noqa: E402

SMALL_CSV = """id,order_date,region,product,quantity,revenue
1,2024-01-05,North,Widget,2,20
2,01/06/2024,north,Widget,3,30
3,"Jan 7, 2024",South,Gadget,1,50
1,2024-01-05,North,Widget,2,20
5,2024-02-10,South,Gadget,,50
6,15/02/2024,East,Gizmo,4,"$1,000.00"
7,2024-03-01,East,Gizmo,5,N/A
8,03/02/2024,West,Doohickey,1,99
9,2024-03-05,North,Widget,6,60
10,2024-03-06,South,Gadget,2,100
11,2024-03-07,East,Gizmo,3,45
12,2024-03-08,West,Widget,1,10
"""


# Run the whole suite against PostgreSQL (real roles, real init script):
#   TDB_TEST_PG_ADMIN_URL=postgresql://postgres@127.0.0.1:5544/tdb_test \
#   TDB_TEST_PG_URL=postgresql+psycopg2://tdb_app:apppw@127.0.0.1:5544/tdb_test \
#   TDB_TEST_PG_RO_URL=postgresql+psycopg2://tdb_readonly:ropw@127.0.0.1:5544/tdb_test pytest backend/tests
PG_ADMIN_URL = os.environ.get("TDB_TEST_PG_ADMIN_URL")
PG_URL = os.environ.get("TDB_TEST_PG_URL")
PG_RO_URL = os.environ.get("TDB_TEST_PG_RO_URL")


def _reset_postgres(admin_url: str) -> None:
    """Empty the database and re-apply infrastructure/init_readonly.sql, exactly as a deploy would."""
    base = ["psql", admin_url, "-q", "-v", "ON_ERROR_STOP=1"]
    subprocess.run(base + ["-c", "DROP SCHEMA IF EXISTS analysis CASCADE; DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;"],
                   check=True, capture_output=True)
    subprocess.run(base + ["-v", "app_password=apppw", "-v", "ro_password=ropw",
                           "-f", str(ROOT / "infrastructure" / "init_readonly.sql")], check=True, capture_output=True)


@pytest.fixture
def settings(tmp_path) -> Settings:
    common = dict(env="test", data_dir=tmp_path, secret_key="test-secret-key-test-secret-key-123456", jobs_mode="inline",
                  max_upload_bytes=2 * 1024 * 1024, log_level="WARNING", auth_rate_limit=1000)
    if PG_URL:
        _reset_postgres(PG_ADMIN_URL)
        return Settings(database_url=PG_URL, readonly_database_url=PG_RO_URL, **common)
    return Settings(database_url=f"sqlite:///{tmp_path / 'app.db'}", **common)


@pytest.fixture
def client(settings):
    app = create_app(settings)
    with TestClient(app) as c:
        c.ctx = app.state.ctx
        yield c


def register(client: TestClient, email: str = "tomas@example.com", password: str = "correct-horse-battery") -> dict:
    r = client.post("/api/auth/register", json={"email": email, "password": password})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def auth(client):
    return register(client)


def upload(client, headers, content: bytes | str, filename: str = "data.csv"):
    if isinstance(content, str):
        content = content.encode()
    return client.post("/api/datasets", headers=headers, files={"file": (filename, content)})


@pytest.fixture
def small_ds(client, auth) -> str:
    r = upload(client, auth, SMALL_CSV)
    assert r.status_code == 202, r.text
    ds = client.get(f"/api/datasets/{r.json()['id']}", headers=auth).json()
    assert ds["status"] == "ready", ds
    return ds["id"]
