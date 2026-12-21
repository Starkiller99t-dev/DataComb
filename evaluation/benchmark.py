"""Measure ingestion and query performance on generated datasets.

    python -m evaluation.benchmark 10000 50000 200000

Reports wall-clock time for the full ingest pipeline (parse, profile, detect, persist, build the cleaned table)
and per-query latency (median / p95 over repeated runs) on SQLite, single process, no tuning.
"""

from __future__ import annotations

import json
import platform
import resource
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.config import Settings  # noqa: E402
from backend.db import build_context  # noqa: E402
from backend.models.orm import Dataset, User  # noqa: E402
from backend.services import datasets as D  # noqa: E402
from backend.services.analyst import service as A  # noqa: E402
from evaluation.sample_data import build_sample  # noqa: E402

QUERIES = ["total revenue", "total revenue by region", "top 5 customers by revenue", "median revenue by product",
           "revenue by month", "compare total revenue 2023 vs 2024"]


def run(n: int) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="tdb-bench-"))
    ctx = build_context(Settings(env="test", database_url=f"sqlite:///{tmp / 'app.db'}", data_dir=tmp, secret_key="b",
                                 jobs_mode="inline", log_level="ERROR", max_upload_bytes=10**9))
    with ctx.session() as se:
        u = User(email="b@example.com", password_hash="x")
        se.add(u)
        se.commit()
        uid = u.id
    messy, _, _ = build_sample(n, seed=3)
    payload = messy.to_csv(index=False).encode()
    ds = D.create_dataset(ctx, uid, "bench.csv", payload)
    t0 = time.perf_counter()
    D.process_dataset(ctx, ds.id)
    ingest_s = time.perf_counter() - t0
    with ctx.session() as se:
        ds = se.get(Dataset, ds.id)
    assert ds.status == "ready", ds.error
    t0 = time.perf_counter()
    D.decide(ctx, ds.id, uid, "accepted", select_all=True)
    decide_s = time.perf_counter() - t0
    t0 = time.perf_counter()
    D.rebuild_clean(ctx, ds.id)
    rebuild_s = time.perf_counter() - t0
    with ctx.session() as se:
        ds = se.get(Dataset, ds.id)
    lat = {}
    for q in QUERIES:
        ts = []
        for _ in range(15):
            t = time.perf_counter()
            out = A.ask(ctx, ds, q, {"date": "order_date"})
            ts.append((time.perf_counter() - t) * 1000)
            assert out["status"] == "ok", (q, out)
        ts.sort()
        lat[q] = {"median_ms": round(statistics.median(ts), 1), "p95_ms": round(ts[int(len(ts) * 0.95) - 1], 1)}
    with ctx.session() as se:
        from sqlalchemy import func, select

        from backend.models.orm import Change
        n_changes = se.scalar(select(func.count(Change.id)).where(Change.dataset_id == ds.id))
    return {"rows": len(messy), "file_mb": round(len(payload) / 1e6, 1), "ingest_s": round(ingest_s, 2),
            "rows_per_s": round(len(messy) / ingest_s), "changes_proposed": n_changes,
            "accept_all_s": round(decide_s, 2), "rebuild_clean_s": round(rebuild_s, 2),
            "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024), "queries": lat}


if __name__ == "__main__":
    sizes = [int(x) for x in sys.argv[1:]] or [10_000, 50_000]
    results = []
    for n in sizes:
        r = run(n)
        results.append(r)
        print(json.dumps(r))
    out = {"python": platform.python_version(), "machine": platform.machine(), "results": results}
    (Path(__file__).parent / "benchmark_results.json").write_text(json.dumps(out, indent=1))
