"""Dataset lifecycle: ingest -> analyse -> ledger -> cleaned (analysis) table.

Invariants worth knowing:

* ``raw_<id>`` is written once and never updated.
* Decisions only change ``changes.status`` (+ an append-only ``change_events`` row).
* The cleaned table is *derived* and rebuilt lazily (``clean_stale``) from raw + accepted changes.
"""

from __future__ import annotations

import csv
import io
import logging
import threading
import time
import uuid
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path

import pandas as pd
from sqlalchemy import delete, func, insert, select, text, update

from backend.db import AppContext
from backend.models.orm import Change, ChangeEvent, Dataset, SavedReport, utcnow
from backend.processing.detectors import analyze
from backend.processing.ingest import IngestError, file_type_for, parse_upload, sniff
from backend.processing.ledger import apply_accepted, coerce_for_analysis

log = logging.getLogger("tdb.datasets")

VALID_STATUSES = ("pending", "accepted", "rejected")
CATEGORICAL_VALUE_CAP = 200
TEXT_VALUE_CAP = 1000

_locks: dict[str, threading.Lock] = defaultdict(threading.Lock)


class NotFound(Exception):
    pass


# --------------------------------------------------------------- helpers


def qualified(ctx: AppContext, table: str) -> str:
    schema = ctx.settings.analysis_schema
    return f'"{schema}"."{table}"' if schema else f'"{table}"'


def get_owned(session, owner_id: int, dataset_id: str) -> Dataset:
    ds = session.get(Dataset, dataset_id)
    if ds is None or ds.owner_id != owner_id:  # 404 either way: don't reveal other users' ids
        raise NotFound(dataset_id)
    return ds


def _upload_path(ctx: AppContext, ds: Dataset) -> Path:
    return ctx.settings.uploads_dir / str(ds.owner_id) / f"{ds.id}.{ds.file_type}"


def escape_cell(v):
    """Neutralise spreadsheet formula injection in text cells of exported CSVs."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


# ---------------------------------------------------------------- create


def create_dataset(ctx: AppContext, owner_id: int, filename: str, content: bytes) -> Dataset:
    safe_name = Path(filename or "upload").name[:255]
    kind = file_type_for(safe_name)
    sniff(content, kind, ctx.settings)
    ds = Dataset(
        id=uuid.uuid4().hex, owner_id=owner_id, name=Path(safe_name).stem[:200] or "dataset",
        original_filename=safe_name, file_type=kind, size_bytes=len(content), status="processing",
    )
    path = _upload_path(ctx, ds)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    with ctx.session() as s:
        s.add(ds)
        s.commit()
    return ds


# --------------------------------------------------------------- process


def _fail(ctx: AppContext, dataset_id: str, message: str) -> None:
    with ctx.session() as s:
        s.execute(update(Dataset).where(Dataset.id == dataset_id).values(status="failed", error=message[:500]))
        s.commit()


def process_dataset(ctx: AppContext, dataset_id: str) -> None:
    t0 = time.perf_counter()
    with ctx.session() as s:
        ds = s.get(Dataset, dataset_id)
        if ds is None:
            return
    try:
        parsed = parse_upload(_upload_path(ctx, ds).read_bytes(), ds.original_filename, ctx.settings)
        analysis = analyze(parsed.frame, ctx.settings)
        t_analyse = time.perf_counter()
        parsed.frame.to_sql(ds.raw_table, ctx.engine, index=True, index_label="_row_id",
                            if_exists="replace", chunksize=5000)
        types = {p["name"]: p["type"] for p in analysis.columns}
        columns = [{"name": c["name"], "label": c["label"], "type": types[c["name"]]} for c in parsed.columns]
        now = utcnow()
        rows = [
            dict(dataset_id=dataset_id, kind=c.kind, action=c.action, row_id=c.row_id, column=c.column,
                 old_value=c.old_value, new_value=c.new_value, confidence=c.confidence, reason=c.reason,
                 group_key=c.group_key, status="pending", created_at=now, updated_at=now)
            for c in analysis.changes
        ]
        with ctx.session() as s:
            s.execute(delete(Change).where(Change.dataset_id == dataset_id))
            for i in range(0, len(rows), 2000):
                s.execute(insert(Change), rows[i:i + 2000])
            s.execute(update(Dataset).where(Dataset.id == dataset_id).values(
                n_rows=analysis.n_rows, n_cols=len(columns), columns=columns,
                quality={**analysis.quality, "columns": analysis.columns},
                status="ready", error=None, clean_stale=True))
            s.commit()
        rebuild_clean(ctx, dataset_id)
        log.info("dataset processed", extra={"fields": {
            "dataset_id": dataset_id, "rows": analysis.n_rows, "cols": len(columns),
            "changes": len(rows), "analyse_ms": round((t_analyse - t0) * 1000),
            "total_ms": round((time.perf_counter() - t0) * 1000)}})
    except IngestError as e:
        log.warning("ingest rejected", extra={"fields": {"dataset_id": dataset_id, "code": e.code}})
        _fail(ctx, dataset_id, str(e))
    except Exception:
        log.exception("dataset processing failed", extra={"fields": {"dataset_id": dataset_id}})
        _fail(ctx, dataset_id, "Processing failed unexpectedly. The file may be malformed.")


def rebuild_clean(ctx: AppContext, dataset_id: str, force: bool = False) -> Dataset:
    with _locks[dataset_id]:
        with ctx.session() as s:
            ds = s.get(Dataset, dataset_id)
            if ds is None:
                raise NotFound(dataset_id)
            if not ds.clean_stale and not force and ds.schema_info:
                return ds
            accepted = s.execute(
                select(Change.action, Change.row_id, Change.column, Change.new_value, Change.status)
                .where(Change.dataset_id == dataset_id, Change.status == "accepted")
            ).all()
        raw = pd.read_sql(text(f'SELECT * FROM "{ds.raw_table}"'), ctx.engine, index_col="_row_id")
        types = {c["name"]: c["type"] for c in ds.columns}
        typed, unresolved = coerce_for_analysis(apply_accepted(raw, accepted), types)
        out = typed.reset_index()
        out.to_sql(ds.clean_table, ctx.analysis_engine, schema=ctx.settings.analysis_schema,
                   index=False, if_exists="replace", chunksize=5000)
        schema_info = _build_schema(ds, typed, unresolved, ctx)
        with ctx.session() as s:
            s.execute(update(Dataset).where(Dataset.id == dataset_id).values(
                schema_info=schema_info, clean_stale=False, clean_version=Dataset.clean_version + 1))
            s.commit()
            return s.get(Dataset, dataset_id)


def _build_schema(ds: Dataset, typed: pd.DataFrame, unresolved: dict, ctx: AppContext) -> dict:
    cols = []
    for c in ds.columns:
        name, ctype = c["name"], c["type"]
        entry = {"name": name, "label": c["label"], "type": ctype}
        series = typed[name].dropna()
        entry["distinct"] = int(series.nunique())
        if ctype == "numeric" and len(series):
            entry["min"], entry["max"] = float(series.min()), float(series.max())
        elif ctype == "date" and len(series):
            entry["min"], entry["max"] = str(series.min()), str(series.max())
        elif ctype in ("categorical", "text", "identifier"):
            uniq = series.astype(str).unique().tolist()
            cap = CATEGORICAL_VALUE_CAP if ctype == "categorical" else TEXT_VALUE_CAP
            if len(uniq) <= cap:
                entry["values"] = sorted(uniq)
                if ctype == "categorical":
                    entry["counts"] = {str(k): int(v) for k, v in series.astype(str).value_counts().items()}
        cols.append(entry)
    return {
        "table": ds.clean_table, "schema": ctx.settings.analysis_schema,
        "row_count": int(len(typed)), "columns": cols, "unresolved": unresolved,
    }


def ensure_fresh(ctx: AppContext, dataset_id: str) -> Dataset:
    return rebuild_clean(ctx, dataset_id)


# ---------------------------------------------------------------- changes


def _change_filters(q, dataset_id, kind, status, column, min_confidence, group_key):
    q = q.where(Change.dataset_id == dataset_id)
    if kind:
        q = q.where(Change.kind == kind)
    if status:
        q = q.where(Change.status == status)
    if column:
        q = q.where(Change.column == column)
    if min_confidence is not None:
        q = q.where(Change.confidence >= min_confidence)
    if group_key:
        q = q.where(Change.group_key == group_key)
    return q


def list_changes(ctx, dataset_id, *, kind=None, status=None, column=None, min_confidence=None,
                 group_key=None, limit=100, offset=0):
    with ctx.session() as s:
        total = s.scalar(_change_filters(select(func.count(Change.id)), dataset_id, kind, status, column,
                                         min_confidence, group_key))
        q = _change_filters(select(Change), dataset_id, kind, status, column, min_confidence, group_key)
        items = s.scalars(q.order_by(Change.kind, Change.column, Change.row_id, Change.id)
                          .limit(limit).offset(offset)).all()
    return total or 0, items


def decide(ctx, dataset_id, actor_id, status, *, change_ids=None, kind=None, kinds=None, min_confidence=None,
           group_key=None, column=None, note=None, select_all=False, from_status=None) -> int:
    if status not in VALID_STATUSES:
        raise ValueError("invalid status")
    with ctx.session() as s:
        q = select(Change.id, Change.status).where(Change.dataset_id == dataset_id, Change.status != status)
        if from_status:
            q = q.where(Change.status == from_status)
        if change_ids is not None:
            q = q.where(Change.id.in_(change_ids))
        if kinds:
            q = q.where(Change.kind.in_(kinds))
        if kind:
            q = q.where(Change.kind == kind)
        if min_confidence is not None:
            q = q.where(Change.confidence >= min_confidence)
        if group_key:
            q = q.where(Change.group_key == group_key)
        if column:
            q = q.where(Change.column == column)
        if change_ids is None and not (kinds or kind or min_confidence is not None or group_key or column or select_all):
            raise ValueError("bulk decision needs a filter or select_all")
        targets = s.execute(q).all()
        now = utcnow()
        for i in range(0, len(targets), 500):
            chunk = targets[i:i + 500]
            ids = [t.id for t in chunk]
            s.execute(update(Change).where(Change.id.in_(ids)).values(status=status, updated_at=now))
            s.execute(insert(ChangeEvent), [
                dict(change_id=t.id, dataset_id=dataset_id, from_status=t.status, to_status=status,
                     actor_id=actor_id, note=(note or None), at=now) for t in chunk])
        if targets:
            s.execute(update(Dataset).where(Dataset.id == dataset_id).values(clean_stale=True))
        s.commit()
    return len(targets)


def change_history(ctx, dataset_id, change_id):
    with ctx.session() as s:
        exists = s.scalar(select(Change.id).where(Change.id == change_id, Change.dataset_id == dataset_id))
        if exists is None:
            raise NotFound(str(change_id))
        return s.scalars(select(ChangeEvent).where(ChangeEvent.change_id == change_id)
                         .order_by(ChangeEvent.id)).all()


LABELS = {
    "duplicate_row": "duplicate records",
    "missing_value": "missing values with a proposed fill",
    "missing_token": "placeholder missing values",
    "date_format": "inconsistent date formats",
    "invalid_date": "invalid dates",
    "number_format": "formatted numbers",
    "invalid_number": "invalid numbers",
    "implausible_value": "implausible values",
    "category_variant": "spelling/case variants",
    "outlier": "suspicious outliers",
    "whitespace": "values with stray whitespace",
    "unit_conversion": "values in another unit",
    "sign_error": "values with a flipped sign",
    "sentinel": "placeholder codes",
    "derived_value": "values recomputed from the table's own rules",
    "inconsistent_value": "rows that contradict the table's rules",
    "key_conflict": "conflicting ids",
    "invalid_boolean": "invalid true/false values",
}


def summary(ctx, ds: Dataset) -> dict:
    with ctx.session() as s:
        rows = s.execute(select(Change.kind, Change.status, func.count()).where(Change.dataset_id == ds.id)
                         .group_by(Change.kind, Change.status)).all()
    by_kind: dict[str, dict[str, int]] = {}
    totals = {"pending": 0, "accepted": 0, "rejected": 0}
    for kind, status, n in rows:
        d = by_kind.setdefault(kind, {"total": 0, "pending": 0, "accepted": 0, "rejected": 0})
        d[status] += n
        d["total"] += n
        totals[status] += n
    items = []
    for kind, d in sorted(by_kind.items()):
        label = LABELS.get(kind, kind)
        items.append({"kind": kind, "label": label, **d,
                      "text": f"{d['total']} {label} detected: {d['accepted']} applied, "
                              f"{d['rejected']} rejected, {d['pending']} pending."})
    missing = (ds.quality or {}).get("missing_cells", 0)
    return {
        "missing_cells": missing,
        "by_kind": items,
        "totals": totals,
        "clean_version": ds.clean_version,
        "clean_stale": ds.clean_stale,
        "unresolved": (ds.schema_info or {}).get("unresolved", {}),
    }


# ------------------------------------------------------------------- rows


def page_rows(ctx, ds: Dataset, view: str, limit: int, offset: int) -> dict:
    if view == "raw":
        engine, table = ctx.engine, f'"{ds.raw_table}"'
    else:
        ds = ensure_fresh(ctx, ds.id)
        engine, table = ctx.analysis_engine, qualified(ctx, ds.clean_table)
    df = pd.read_sql(text(f"SELECT * FROM {table} ORDER BY _row_id LIMIT :l OFFSET :o"), engine,
                     params={"l": limit, "o": offset})
    df = df.astype(object).where(df.notna(), None)
    return {"view": view, "columns": list(df.columns), "rows": df.to_dict(orient="records")}


def get_row(ctx, ds: Dataset, row_id: int) -> dict:
    ds = ensure_fresh(ctx, ds.id)
    raw = pd.read_sql(text(f'SELECT * FROM "{ds.raw_table}" WHERE _row_id = :r'), ctx.engine, params={"r": row_id})
    if raw.empty:
        raise NotFound(str(row_id))
    clean = pd.read_sql(text(f"SELECT * FROM {qualified(ctx, ds.clean_table)} WHERE _row_id = :r"),
                        ctx.analysis_engine, params={"r": row_id})

    def rec(df):
        return None if df.empty else {k: (None if pd.isna(v) else v) for k, v in df.iloc[0].to_dict().items()}

    with ctx.session() as s:
        changes = s.scalars(select(Change).where(Change.dataset_id == ds.id, Change.row_id == row_id)
                            .order_by(Change.id)).all()
    return {"row_id": row_id, "raw": rec(raw), "clean": rec(clean), "removed": clean.empty, "changes": changes}


# ---------------------------------------------------------------- exports


def iter_clean_csv(ctx, ds: Dataset) -> Iterator[str]:
    ds = ensure_fresh(ctx, ds.id)
    labels = {c["name"]: c["label"] for c in ds.columns}
    first = True
    for chunk in pd.read_sql(text(f"SELECT * FROM {qualified(ctx, ds.clean_table)} ORDER BY _row_id"),
                             ctx.analysis_engine, chunksize=5000):
        chunk = chunk[[c for c in chunk.columns if not c.startswith("_")]]
        buf = io.StringIO()
        w = csv.writer(buf)
        if first:
            w.writerow([labels.get(c, c) for c in chunk.columns])
            first = False
        for rec in chunk.itertuples(index=False):
            w.writerow(["" if pd.isna(v) else escape_cell(v) for v in rec])
        yield buf.getvalue()


def iter_audit_csv(ctx, ds: Dataset) -> Iterator[str]:
    buf = io.StringIO()
    csv.writer(buf).writerow(["change_id", "sheet_row", "column", "kind", "old_value", "new_value",
                              "confidence", "status", "reason", "last_updated"])
    yield buf.getvalue()
    offset = 0
    while True:
        _, items = list_changes(ctx, ds.id, limit=2000, offset=offset)
        if not items:
            return
        buf = io.StringIO()
        w = csv.writer(buf)
        for c in items:
            w.writerow([c.id, c.row_id + 2, c.column, c.kind, escape_cell(c.old_value or ""),
                        escape_cell(c.new_value or ""), c.confidence, c.status, escape_cell(c.reason),
                        c.updated_at.isoformat() if c.updated_at else ""])
        yield buf.getvalue()
        offset += 2000


# ----------------------------------------------------------------- delete


def delete_dataset(ctx, ds: Dataset) -> None:
    with ctx.engine.begin() as conn:
        conn.execute(text(f'DROP TABLE IF EXISTS "{ds.raw_table}"'))
    with ctx.analysis_engine.begin() as conn:
        conn.execute(text(f"DROP TABLE IF EXISTS {qualified(ctx, ds.clean_table)}"))
    with ctx.session() as s:
        s.execute(delete(ChangeEvent).where(ChangeEvent.dataset_id == ds.id))
        s.execute(delete(SavedReport).where(SavedReport.dataset_id == ds.id))
        s.execute(delete(Change).where(Change.dataset_id == ds.id))
        s.execute(delete(Dataset).where(Dataset.id == ds.id))
        s.commit()
    _upload_path(ctx, ds).unlink(missing_ok=True)
