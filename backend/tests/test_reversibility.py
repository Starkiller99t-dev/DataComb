"""The core promise: every change is traceable and reversible, even after approve/reject."""

import hashlib

import pandas as pd
from sqlalchemy import text

from backend.tests.conftest import upload


def raw_digest(client, ds_id: str) -> str:
    df = pd.read_sql(text(f'SELECT * FROM "raw_{ds_id}" ORDER BY _row_id'), client.ctx.engine)
    return hashlib.sha256(df.to_csv(index=False).encode()).hexdigest()


def clean_rows(client, auth, ds_id: str):
    r = client.get(f"/api/datasets/{ds_id}/rows?view=clean&limit=100", headers=auth)
    assert r.status_code == 200, r.text
    return r.json()["rows"]


def decide(client, auth, ds_id, **body):
    r = client.post(f"/api/datasets/{ds_id}/changes/decide", headers=auth, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_summary_reports_headline_counts(client, auth, small_ds):
    d = client.get(f"/api/datasets/{small_ds}", headers=auth).json()
    by = {k["kind"]: k for k in d["summary"]["by_kind"]}
    assert by["duplicate_row"]["total"] == 1
    assert by["date_format"]["pending"] == 4
    assert "1 duplicate records detected" in by["duplicate_row"]["text"]
    assert d["quality"]["headlines"]


def test_nothing_is_applied_until_accepted(client, auth, small_ds):
    rows = clean_rows(client, auth, small_ds)
    assert len(rows) == 12  # duplicate still present
    assert rows[1]["region"] == "north"  # unfixed variant is untouched


def test_accept_applies_and_revert_restores(client, auth, small_ds):
    before = raw_digest(client, small_ds)
    res = decide(client, auth, small_ds, status="accepted", kinds=["duplicate_row", "category_variant"])
    assert res["updated"] == 2
    rows = clean_rows(client, auth, small_ds)
    assert len(rows) == 11 and rows[1]["region"] == "North"

    # revert one decision after the fact: pending again, data goes back
    ch = client.get(f"/api/datasets/{small_ds}/changes?kind=category_variant&status=accepted", headers=auth).json()
    cid = ch["items"][0]["id"]
    decide(client, auth, small_ds, status="pending", change_ids=[cid])
    assert clean_rows(client, auth, small_ds)[1]["region"] == "north"

    # reject then accept the same change: last decision wins
    decide(client, auth, small_ds, status="rejected", change_ids=[cid])
    assert clean_rows(client, auth, small_ds)[1]["region"] == "north"
    decide(client, auth, small_ds, status="accepted", change_ids=[cid])
    assert clean_rows(client, auth, small_ds)[1]["region"] == "North"

    # the full trail is kept, in order
    hist = client.get(f"/api/datasets/{small_ds}/changes/{cid}/history", headers=auth).json()
    assert [(h["from_status"], h["to_status"]) for h in hist] == [
        ("pending", "accepted"), ("accepted", "pending"), ("pending", "rejected"), ("rejected", "accepted")]
    assert raw_digest(client, small_ds) == before  # raw data never touched


def test_rejecting_a_duplicate_keeps_the_row(client, auth, small_ds):
    decide(client, auth, small_ds, status="rejected", kinds=["duplicate_row"])
    assert len(clean_rows(client, auth, small_ds)) == 12


def test_row_diff_shows_raw_clean_and_changes(client, auth, small_ds):
    decide(client, auth, small_ds, status="accepted", kinds=["date_format"])
    r = client.get(f"/api/datasets/{small_ds}/rows/1", headers=auth).json()
    assert r["raw"]["order_date"] == "01/06/2024"
    assert r["clean"]["order_date"] == "2024-06-01"
    assert any(c["kind"] == "date_format" and c["status"] == "accepted" for c in r["changes"])
    assert r["removed"] is False
    decide(client, auth, small_ds, status="accepted", kinds=["duplicate_row"])
    assert client.get(f"/api/datasets/{small_ds}/rows/3", headers=auth).json()["removed"] is True


def test_unaccepted_formatting_is_reported_not_hidden(client, auth, small_ds):
    """If the user rejects a date/number fix, the unreadable value becomes NULL in analysis and we say so."""
    d = client.get(f"/api/datasets/{small_ds}", headers=auth).json()
    assert d["summary"]["unresolved"].get("order_date", 0) == 4
    assert d["summary"]["unresolved"].get("revenue", 0) == 1


def test_bulk_decide_requires_a_target(client, auth, small_ds):
    r = client.post(f"/api/datasets/{small_ds}/changes/decide", headers=auth, json={"status": "accepted"})
    assert r.status_code == 422
    r = client.post(f"/api/datasets/{small_ds}/changes/decide", headers=auth, json={"status": "bogus", "select_all": True})
    assert r.status_code == 422


def test_clean_export_and_audit_export(client, auth, small_ds):
    decide(client, auth, small_ds, status="accepted", select_all=True)
    clean = client.get(f"/api/datasets/{small_ds}/export/clean.csv", headers=auth)
    assert clean.status_code == 200 and clean.text.splitlines()[0].startswith("id,")
    assert len(clean.text.strip().splitlines()) == 1 + 11
    audit = client.get(f"/api/datasets/{small_ds}/export/audit.csv", headers=auth).text
    assert "accepted" in audit and "duplicate_row" in audit


def test_csv_formula_injection_is_neutralised(client, auth):
    csv_text = "name,amount\n=HYPERLINK(\"http://evil\"),1\nok,2\n"
    ds = upload(client, auth, csv_text).json()["id"]
    out = client.get(f"/api/datasets/{ds}/export/clean.csv", headers=auth).text
    assert "'=HYPERLINK" in out


def test_bulk_accept_pending_does_not_override_earlier_rejections(client, auth, small_ds):
    ch = client.get(f"/api/datasets/{small_ds}/changes?kind=date_format&limit=10", headers=auth).json()["items"]
    keep_rejected = ch[0]["id"]
    decide(client, auth, small_ds, status="rejected", change_ids=[keep_rejected])
    res = decide(client, auth, small_ds, status="accepted", kinds=["date_format"], from_status="pending")
    assert res["updated"] == 3  # four date fixes, one was already rejected and stays rejected
    after = {c["id"]: c["status"] for c in client.get(f"/api/datasets/{small_ds}/changes?kind=date_format", headers=auth).json()["items"]}
    assert after[keep_rejected] == "rejected" and sorted(after.values()).count("accepted") == 3


def test_detail_exposes_fresh_analyst_schema(client, auth, small_ds):
    decide(client, auth, small_ds, status="accepted", kinds=["category_variant"])
    d = client.get(f"/api/datasets/{small_ds}", headers=auth).json()
    region = next(c for c in d["schema_info"]["columns"] if c["name"] == "region")
    assert "north" not in region["values"] and "North" in region["values"]  # reflects the accepted fix


def test_timestamps_carry_a_utc_offset(client, auth, small_ds):
    """A naive timestamp would be read as local time by browsers and shift the audit trail."""
    from datetime import datetime

    cid = client.get(f"/api/datasets/{small_ds}/changes?kind=category_variant&limit=1", headers=auth).json()["items"][0]["id"]
    decide(client, auth, small_ds, status="accepted", change_ids=[cid])
    hist = client.get(f"/api/datasets/{small_ds}/changes/{cid}/history", headers=auth).json()
    created = client.get(f"/api/datasets/{small_ds}", headers=auth).json()["created_at"]
    for stamp in (hist[0]["at"], created):
        parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        assert parsed.tzinfo is not None and parsed.utcoffset().total_seconds() == 0, stamp
