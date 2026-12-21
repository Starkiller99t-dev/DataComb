"""Analyst facade: question (or validated plan) -> parsed plan -> SQL -> read-only execution -> answer."""

from __future__ import annotations

import hashlib
import json
import logging

from backend.db import AppContext
from backend.models.orm import Dataset
from backend.services import datasets as ds_service
from backend.services.analyst.compiler import compile_plan
from backend.services.analyst.executor import QueryTimeout, execute
from backend.services.analyst.explain import chart_for, describe, explain
from backend.services.analyst.parser import Clarify, Ok, Refuse, parse
from backend.services.analyst.plan import PlanError, QueryPlan, validate_plan

log = logging.getLogger("tdb.analyst")


def plan_hash(plan: QueryPlan) -> str:
    return hashlib.sha256(json.dumps(plan.to_dict(), sort_keys=True, default=str).encode()).hexdigest()[:12]


def _answer(ctx: AppContext, ds: Dataset, plan: QueryPlan, assumptions: list[str], question: str | None) -> dict:
    schema = ds.schema_info
    limit = ctx.settings.query_row_limit
    labels = {c["name"]: c["label"] for c in schema["columns"]}
    try:
        validate_plan(plan, schema, limit)
        cq = compile_plan(plan, schema, limit)
        res = execute(ctx, cq, plan.limit or limit)
        nk = len(res.columns) - 1
        res.rows = [["(missing)" if (j < nk and v is None) else v for j, v in enumerate(r)] for r in res.rows]
        matched = res.rows and execute(ctx, compile_plan(plan, schema, limit, count_only=True), limit).rows[0][0] or 0
    except PlanError as e:
        return {"status": "refused", "code": "invalid_plan", "message": f"That query isn't valid: {e}.", "suggestions": []}
    except QueryTimeout as e:
        return {"status": "error", "code": "timeout", "message": str(e)}
    headline, notes = explain(plan, res, labels, assumptions, schema.get("unresolved", {}), int(matched))
    log.info("analyst answered", extra={"fields": {
        "dataset_id": ds.id, "plan": plan_hash(plan), "rows": len(res.rows), "ms": res.elapsed_ms}})
    return {
        "status": "ok",
        "question": question,
        "interpretation": describe(plan, labels),
        "answer": headline,
        "notes": notes,
        "plan": plan.to_dict(),
        "plan_hash": plan_hash(plan),
        "sql": cq.sql,
        "sql_params": cq.params,
        "columns": res.columns,
        "rows": res.rows,
        "truncated": res.truncated,
        "chart": chart_for(plan, res, labels),
        "data_version": ds.clean_version,
        "elapsed_ms": res.elapsed_ms,
    }


def ask(ctx: AppContext, ds: Dataset, question: str, hints: dict | None = None) -> dict:
    ds = ds_service.ensure_fresh(ctx, ds.id)
    out = parse(question, ds.schema_info, ctx.settings.query_row_limit, hints)
    if isinstance(out, Refuse):
        log.info("analyst refused", extra={"fields": {"dataset_id": ds.id, "code": out.code}})
        return {"status": "refused", "code": out.code, "message": out.message, "suggestions": out.suggestions,
                "question": question}
    if isinstance(out, Clarify):
        return {"status": "clarify", "slot": out.slot, "message": out.message, "options": out.options,
                "question": question}
    assert isinstance(out, Ok)
    ans = _answer(ctx, ds, out.plan, out.assumptions, question)
    ans["anchor_date"] = out.anchor
    return ans


def run_plan(ctx: AppContext, ds: Dataset, plan_dict: dict) -> dict:
    """Re-run a structured plan (filters/compare edited in the UI, or a saved report). Validated like any other."""
    ds = ds_service.ensure_fresh(ctx, ds.id)
    try:
        plan = QueryPlan.from_dict(plan_dict)
    except (KeyError, TypeError):
        return {"status": "refused", "code": "invalid_plan", "message": "Malformed plan.", "suggestions": []}
    return _answer(ctx, ds, plan, [], None)
