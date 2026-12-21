"""Score the cleaner on a batch of paired files.

    python -m evaluation.benchmark_batch <folder> [--ext csv|xlsx] [--out report.md] [--label "..."]

The folder holds ``portfoliotestNa`` (clean reference) and ``portfoliotestNb`` (corrupted) files, as in the
"Synthetic Data-Quality Benchmark" batches. For every N the harness

  1. uploads the corrupted file through the real API (auth, validation, profiling, detectors),
  2. lets the human-like reviewer (evaluation/reviewer.py, blind to the answers) accept or reject each flag,
  3. exports the cleaned data through the real export endpoint,
  4. scores it against the clean reference, and, only for reporting, against ``ground_truth_issues.csv``.

Headline metric: **cell accuracy**, the share of cells in the clean reference that the cleaned export reproduces.
Because most cells are never corrupted, that number is high even if nothing is cleaned, so the report always
prints the do-nothing baseline next to it, plus how many defects were actually fixed and how many cells the
cleaner made worse.
"""

from __future__ import annotations

import argparse
import io
import re
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.config import Settings  # noqa: E402
from backend.main import create_app  # noqa: E402
from evaluation.reviewer import ACCEPT, REJECT, build_context, review  # noqa: E402

TOLERANCE = 0.005  # half a cent: a recomputed 0.01 off the reference is counted as wrong


# ----------------------------------------------------------------------------- comparison
def norm(v) -> object:
    s = "" if v is None else str(v).strip()
    if s.lower() in ("true", "false"):
        return s.lower()
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return s


def same(a, b) -> bool:
    x, y = norm(a), norm(b)
    if isinstance(x, float) and isinstance(y, float):
        return abs(x - y) <= TOLERANCE
    return x == y


def read_frame(path: Path) -> pd.DataFrame:
    if path.suffix == ".xlsx":
        return pd.read_excel(path, dtype=str, keep_default_na=False)
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def align(clean: pd.DataFrame, ref: pd.DataFrame):
    """Pair every reference row with its best cleaned row (by id, first column). Returns (matches, extra_rows, missing_rows)."""
    by_id: dict[str, list[int]] = defaultdict(list)
    for i, k in enumerate(clean.iloc[:, 0].astype(str).str.strip()):
        by_id[k].append(i)
    used: set[int] = set()
    pairs: dict[int, int | None] = {}
    for ri, k in enumerate(ref.iloc[:, 0].astype(str).str.strip()):
        cands = [c for c in by_id.get(k, []) if c not in used]
        if not cands:
            pairs[ri] = None
            continue
        best = max(cands, key=lambda c: sum(same(clean.iat[c, j], ref.iat[ri, j]) for j in range(ref.shape[1])))
        used.add(best)
        pairs[ri] = best
    # Rows whose id cell itself was corrupted find no partner above. Pair what is left by how many cells they share, so a
    # corrupted key costs one wrong cell (the key) rather than a whole missing row plus a whole extra row.
    left_ref = [ri for ri, c in pairs.items() if c is None]
    left_clean = [i for i in range(len(clean)) if i not in used]
    scored = sorted(((sum(same(clean.iat[c, j], ref.iat[ri, j]) for j in range(1, ref.shape[1])), ri, c)
                     for ri in left_ref for c in left_clean), reverse=True)
    for score, ri, c in scored:
        if score * 2 >= ref.shape[1] - 1 and pairs[ri] is None and c not in used:
            pairs[ri] = c
            used.add(c)
    extra = [i for i in range(len(clean)) if i not in used]
    return pairs, extra


def cell_score(raw: pd.DataFrame, clean: pd.DataFrame, ref: pd.DataFrame) -> dict:
    ncols = ref.shape[1]
    out = {"cells": ref.shape[0] * ncols + 0, "wrong_before": 0, "wrong_after": 0, "fixed": 0, "broken": 0,
           "extra_rows": 0, "missing_rows": 0, "by_column_wrong": Counter()}
    raw_pairs, raw_extra = align(raw, ref)
    pairs, extra = align(clean, ref)
    out["wrong_before"] = len(raw_extra) * ncols
    out["cells_before"] = ref.shape[0] * ncols + len(raw_extra) * ncols  # the uploaded file's own size, extra rows included
    out["wrong_after"] = len(extra) * ncols
    out["extra_rows"], out["cells"] = len(extra), out["cells"] + len(extra) * ncols
    for ri in range(len(ref)):
        rc, cc = raw_pairs[ri], pairs[ri]
        for j in range(ncols):
            was_ok = rc is not None and same(raw.iat[rc, j], ref.iat[ri, j])
            now_ok = cc is not None and same(clean.iat[cc, j], ref.iat[ri, j])
            out["wrong_before"] += (not was_ok)
            out["wrong_after"] += (not now_ok)
            out["fixed"] += (not was_ok) and now_ok
            out["broken"] += was_ok and (not now_ok)
            if not now_ok:
                out["by_column_wrong"][ref.columns[j]] += 1
        out["missing_rows"] += cc is None
    return out


def issue_score(gt: pd.DataFrame, clean: pd.DataFrame, ref: pd.DataFrame, flagged: set[tuple[str, str]]) -> list[dict]:
    """Per injected defect: was it resolved in the cleaned data, and did the program at least flag it?"""
    cols = list(ref.columns)
    ids = clean.iloc[:, 0].astype(str).str.strip()
    ref_ids = ref.iloc[:, 0].astype(str).str.strip()
    res = []
    for g in gt.itertuples():
        rid, col, kind = str(g.record_id).strip(), g.column, g.issue_type
        if kind in ("duplicate_row",):
            ok = int((ids == rid).sum()) == 1
        elif col in cols and rid in set(ref_ids):
            j, ri = cols.index(col), int(ref_ids[ref_ids == rid].index[0])
            rows = clean[ids == rid]
            ok = (not rows.empty) and any(same(rows.iat[k, j], ref.iat[ri, j]) for k in range(len(rows)))
        else:
            ok = False
        res.append({"issue_type": kind, "resolved": bool(ok), "flagged": (rid, col) in flagged or (rid, "*") in flagged})
    return res


# ----------------------------------------------------------------------------- program under test
def run_program(path: Path, n: int):
    tmp = Path(tempfile.mkdtemp(prefix="tdb-batch-"))
    settings = Settings(env="test", database_url=f"sqlite:///{tmp / 'app.db'}", data_dir=tmp, secret_key="bench" * 8,
                        jobs_mode="inline", log_level="ERROR", auth_rate_limit=10**6, max_upload_bytes=25 * 1024 * 1024)
    client = TestClient(create_app(settings))
    client.__enter__()
    tok = client.post("/api/auth/register", json={"email": f"bench{n}@bench.test", "password": "correct-horse-battery"}).json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    r = client.post("/api/datasets", headers=h, files={"file": (path.name, path.read_bytes())})
    r.raise_for_status()
    ds = r.json()["id"]
    detail = client.get(f"/api/datasets/{ds}", headers=h).json()
    assert detail["status"] == "ready", detail
    changes, off = [], 0
    while True:
        pg = client.get(f"/api/datasets/{ds}/changes?limit=500&offset={off}", headers=h).json()
        changes += pg["items"]
        off += 500
        if off >= pg["total"]:
            break
    return client, h, ds, detail, changes


def decide_all(client, h, ds, detail, changes) -> Counter:
    types = {c["name"]: c.get("type") for c in detail.get("schema_info", {}).get("columns", [])} if isinstance(detail.get("schema_info"), dict) else {}
    if not types:
        types = {c["name"]: c.get("type") for c in detail.get("columns", [])}
    ctx = build_context(detail["n_rows"], types, changes)
    buckets: dict[str, list[int]] = defaultdict(list)
    notes: Counter = Counter()
    for c in changes:
        decision, why = review(c, ctx)
        notes[(c["kind"], decision)] += 1
        buckets[decision].append(c["id"])
    for status in (ACCEPT, REJECT):
        ids = buckets.get(status, [])
        for i in range(0, len(ids), 5000):
            client.post(f"/api/datasets/{ds}/changes/decide", headers=h, json={"status": status, "change_ids": ids[i:i + 5000], "note": "benchmark reviewer"}).raise_for_status()
    return notes


def run_one(n: int, folder: Path, ext: str, gt_all: pd.DataFrame | None, label: str) -> dict:
    b_path, a_path = folder / f"portfoliotest{n}b.{ext}", folder / f"portfoliotest{n}a.{ext}"
    ref, raw = read_frame(a_path), read_frame(b_path)
    client, h, ds, detail, changes = run_program(b_path, n)
    notes = decide_all(client, h, ds, detail, changes)
    clean_csv = client.get(f"/api/datasets/{ds}/export/clean.csv", headers=h).text
    client.__exit__(None, None, None)
    clean = pd.read_csv(io.StringIO(clean_csv), dtype=str, keep_default_na=False)
    clean.columns = ref.columns if clean.shape[1] == ref.shape[1] else clean.columns
    assert clean.shape[1] == ref.shape[1], f"test {n}: column count changed {clean.shape[1]} vs {ref.shape[1]}"
    s = cell_score(raw, clean, ref)
    s.update(test=n, flags=len(changes), notes=notes, clean=clean, ref=ref, raw=raw, changes=changes)
    if gt_all is not None:
        rid_of = raw.iloc[:, 0].astype(str).str.strip().to_dict()
        flagged = set()
        for c in changes:
            rid = rid_of.get(c["row_id"])
            if rid is not None:
                flagged.add((rid, ref.columns[list(detail_names(detail)).index(c["column"])] if c["column"] in detail_names(detail) else c["column"]))
                flagged.add((rid, "*"))
        s["issues"] = issue_score(gt_all[gt_all.test_number.astype(str) == str(n)], clean, ref, flagged)
    return s


def detail_names(detail) -> list[str]:
    return [c["name"] for c in detail["columns"]]


# ----------------------------------------------------------------------------- report
def render(results: list[dict], label: str, ext: str) -> str:
    tot = lambda k: sum(r[k] for r in results)  # noqa: E731
    cells, wb, wa, cb = tot("cells"), tot("wrong_before"), tot("wrong_after"), tot("cells_before")
    lines = [f"# Batch benchmark: {label}", "", f"Input: corrupted `b` files (`.{ext}`) run through the real API. Reference: clean `a` files. "
             "The reviewer never sees the reference or the answer key.", "",
             f"**Cell accuracy: {100 * (1 - wa / cells):.3f}%** ({cells - wa:,} of {cells:,} cells match the clean reference). "
             f"Do-nothing baseline: {100 * (1 - wb / cb):.3f}%. Target: 99.8%.", "",
             f"- Cells fixed: **{tot('fixed')}**, cells made worse: **{tot('broken')}**, still wrong: **{wa}**, extra rows left: {tot('extra_rows')}, missing rows: {tot('missing_rows')}", ""]
    if all("issues" in r for r in results):
        iss = [i for r in results for i in r["issues"]]
        res = sum(i["resolved"] for i in iss)
        fl = sum(i["flagged"] for i in iss)
        lines += [f"- Injected defects fixed in the cleaned data: **{res} of {len(iss)} ({100 * res / len(iss):.1f}%)**; flagged by the program: {fl} of {len(iss)} ({100 * fl / len(iss):.1f}%)", ""]
    lines += ["| Test | Rows | Flags | Wrong before | Wrong after | Fixed | Made worse | Cell accuracy |", "|---|---|---|---|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r['test']} | {len(r['ref'])} | {r['flags']} | {r['wrong_before']} | {r['wrong_after']} | {r['fixed']} | {r['broken']} | {100 * (1 - r['wrong_after'] / r['cells']):.2f}% |")
    if all("issues" in r for r in results):
        by: dict[str, list[bool]] = defaultdict(list)
        fl: dict[str, list[bool]] = defaultdict(list)
        for r in results:
            for i in r["issues"]:
                by[i["issue_type"]].append(i["resolved"])
                fl[i["issue_type"]].append(i["flagged"])
        lines += ["", "## By defect type", "", "| Defect | Count | Flagged | Fixed |", "|---|---|---|---|"]
        for k in sorted(by, key=lambda k: -len(by[k])):
            lines.append(f"| {k} | {len(by[k])} | {sum(fl[k])} | {sum(by[k])} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("--ext", default="csv", choices=["csv", "xlsx"])
    ap.add_argument("--out", type=Path)
    ap.add_argument("--label", default="batch")
    ap.add_argument("--dump", type=Path, help="write per-cell errors to this CSV for analysis")
    ap.add_argument("--min-accuracy", type=float, help="exit non-zero if overall cell accuracy (percent) is below this")
    args = ap.parse_args()
    gt_path = args.folder / "ground_truth_issues.csv"
    gt = pd.read_csv(gt_path, dtype=str, keep_default_na=False) if gt_path.exists() else None
    ns = sorted(int(m.group(1)) for p in args.folder.glob(f"portfoliotest*b.{args.ext}") if (m := re.search(r"test(\d+)b", p.name)))
    results = [run_one(n, args.folder, args.ext, gt, args.label) for n in ns]
    report = render(results, args.label, args.ext)
    print(report)
    if args.out:
        args.out.write_text(report)
    cells, wrong = sum(r["cells"] for r in results), sum(r["wrong_after"] for r in results)
    accuracy = 100 * (1 - wrong / cells)
    broken = sum(r["broken"] for r in results)
    if args.dump:
        rows = []
        for r in results:
            pairs, _ = align(r["clean"], r["ref"])
            for ri in range(len(r["ref"])):
                cc = pairs[ri]
                for j, col in enumerate(r["ref"].columns):
                    got = None if cc is None else r["clean"].iat[cc, j]
                    if got is None or not same(got, r["ref"].iat[ri, j]):
                        rows.append({"test": r["test"], "id": r["ref"].iat[ri, 0], "column": col, "expected": r["ref"].iat[ri, j], "cleaned": got})
        pd.DataFrame(rows).to_csv(args.dump, index=False)
    if args.min_accuracy is not None and accuracy < args.min_accuracy:
        raise SystemExit(f"cell accuracy {accuracy:.3f}% is below the required {args.min_accuracy}%")
    if args.min_accuracy is not None and broken:
        raise SystemExit(f"{broken} cells that were correct before cleaning were made wrong")


if __name__ == "__main__":
    main()
