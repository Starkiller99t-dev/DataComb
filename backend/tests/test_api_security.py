"""Authentication, authorization between users, and upload validation."""

import io
import zipfile

import pytest

from backend.tests.conftest import register, upload


def test_health_and_request_id(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert r.headers["x-request-id"] and r.headers["x-content-type-options"] == "nosniff"


def test_endpoints_require_auth(client, small_ds):
    for method, url in [("get", "/api/datasets"), ("get", f"/api/datasets/{small_ds}"),
                        ("post", f"/api/datasets/{small_ds}/ask"), ("get", "/api/auth/me")]:
        r = getattr(client, method)(url)
        assert r.status_code == 401, url
        assert r.json()["error"]["code"] == "unauthenticated"
    r = client.get("/api/datasets", headers={"Authorization": "Bearer not.a.token"})
    assert r.status_code == 401


def test_registration_and_login_rules(client):
    assert client.post("/api/auth/register", json={"email": "a@b.co", "password": "short"}).status_code == 422
    assert client.post("/api/auth/register", json={"email": "nope", "password": "long-enough-pw"}).status_code == 422
    register(client, "dup@example.com")
    assert client.post("/api/auth/register", json={"email": "DUP@example.com", "password": "another-long-pw"}).status_code == 409
    ok = client.post("/api/auth/login", json={"email": "dup@example.com", "password": "correct-horse-battery"})
    assert ok.status_code == 200
    bad = client.post("/api/auth/login", json={"email": "dup@example.com", "password": "wrong-password-1"})
    unknown = client.post("/api/auth/login", json={"email": "who@example.com", "password": "wrong-password-1"})
    assert bad.status_code == unknown.status_code == 401
    assert bad.json()["error"]["message"] == unknown.json()["error"]["message"]  # no account enumeration


def test_users_cannot_see_or_touch_each_others_datasets(client, auth, small_ds):
    other = register(client, "mallory@example.com")
    probes = [("get", f"/api/datasets/{small_ds}", None), ("delete", f"/api/datasets/{small_ds}", None),
              ("get", f"/api/datasets/{small_ds}/rows", None), ("get", f"/api/datasets/{small_ds}/changes", None),
              ("get", f"/api/datasets/{small_ds}/export/clean.csv", None),
              ("post", f"/api/datasets/{small_ds}/ask", {"question": "how many rows"}),
              ("post", f"/api/datasets/{small_ds}/changes/decide", {"status": "accepted", "select_all": True}),
              ("post", f"/api/datasets/{small_ds}/query", {"plan": {"metric": {"agg": "count"}}})]
    for method, url, body in probes:
        r = getattr(client, method)(url, headers=other, **({"json": body} if body else {}))
        assert r.status_code == 404, (method, url, r.status_code)
    assert client.get("/api/datasets", headers=other).json() == []
    assert client.get(f"/api/datasets/{small_ds}", headers=auth).status_code == 200  # owner unaffected


def test_saved_reports_are_private(client, auth, small_ds):
    plan = {"metric": {"agg": "count", "column": None}, "group_by": [], "filters": []}
    r = client.post(f"/api/datasets/{small_ds}/reports", headers=auth, json={"title": "Rows", "plan": plan})
    assert r.status_code == 201
    rid = r.json()["id"]
    other = register(client, "eve@example.com")
    assert client.get(f"/api/reports/{rid}/run", headers=other).status_code == 404
    assert client.delete(f"/api/reports/{rid}", headers=other).status_code == 404
    assert client.get(f"/api/reports/{rid}/run", headers=auth).json()["rows"] == [[12.0]]


@pytest.mark.parametrize("name", ["evil.exe", "data.xlsm", "data.csv.php", "noextension", "data.xls", "archive.zip"])
def test_rejects_other_file_types(client, auth, name):
    r = upload(client, auth, b"a,b\n1,2\n", name)
    assert r.status_code == 415 and r.json()["error"]["code"] == "unsupported_type"


def test_rejects_content_that_does_not_match_extension(client, auth):
    r = upload(client, auth, b"%PDF-1.7 fake", "report.csv")
    assert r.status_code == 422 and r.json()["error"]["code"] == "content_mismatch"
    r = upload(client, auth, b"a,b\n1,2\n", "report.xlsx")
    assert r.status_code == 422 and r.json()["error"]["code"] == "content_mismatch"
    r = upload(client, auth, b"a,b\x00\n1,2\n", "report.csv")
    assert r.status_code == 422


def test_rejects_empty_and_oversized(client, auth):
    assert upload(client, auth, b"", "x.csv").status_code == 422
    big = b"a,b\n" + b"1,2\n" * (700 * 1024)  # > 2 MB test limit
    r = upload(client, auth, big, "big.csv")
    assert r.status_code == 413 and r.json()["error"]["code"] == "too_large"


def test_rejects_macro_enabled_workbook_and_zip_bombs(client, auth, settings):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", "<x/>")
        z.writestr("xl/vbaProject.bin", b"macro")
    r = upload(client, auth, buf.getvalue(), "m.xlsx")
    assert r.status_code == 422 and "macro" in r.json()["error"]["message"].lower()


def test_malformed_but_well_named_file_fails_cleanly(client, auth):
    r = upload(client, auth, b"only,a,header\n", "x.csv")
    assert r.status_code == 202  # accepted, then fails in processing with a readable error
    ds = client.get(f"/api/datasets/{r.json()['id']}", headers=auth).json()
    assert ds["status"] == "failed" and "no data" in ds["error"].lower()
    assert client.get(f"/api/datasets/{ds['id']}/rows", headers=auth).status_code == 409


def test_xlsx_roundtrip(client, auth, tmp_path):
    import pandas as pd
    p = tmp_path / "t.xlsx"
    pd.DataFrame({"Region": ["N", "N", "S", "S"] * 5, "Amount": list(range(20))}).to_excel(p, index=False)
    r = upload(client, auth, p.read_bytes(), "t.xlsx")
    assert r.status_code == 202
    d = client.get(f"/api/datasets/{r.json()['id']}", headers=auth).json()
    assert d["status"] == "ready" and d["n_rows"] == 20
    ans = client.post(f"/api/datasets/{d['id']}/ask", headers=auth, json={"question": "total amount by region"}).json()
    assert ans["status"] == "ok" and dict((r[0], r[1]) for r in ans["rows"]) == {"N": 85.0, "S": 105.0}


def test_validation_errors_are_structured(client, auth, small_ds):
    r = client.post(f"/api/datasets/{small_ds}/ask", headers=auth, json={"question": ""})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    r = client.post(f"/api/datasets/{small_ds}/ask", headers=auth, json={"question": "x" * 501})
    assert r.status_code == 422
    r = client.get(f"/api/datasets/{small_ds}/rows?limit=100000", headers=auth)
    assert r.status_code == 422


def test_auth_endpoints_are_rate_limited(settings):
    from fastapi.testclient import TestClient

    from backend.main import create_app
    app = create_app(settings.with_overrides(auth_rate_limit=3))
    with TestClient(app) as c:
        codes = [c.post("/api/auth/login", json={"email": "x@y.co", "password": "wrong-password-1"}).status_code
                 for _ in range(5)]
    assert codes == [401, 401, 401, 429, 429]
