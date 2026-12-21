"""Template-based explanations and chart specs. Pure functions of (plan, result): deterministic."""

from __future__ import annotations

from backend.services.analyst.executor import QueryResult
from backend.services.analyst.plan import QueryPlan

AGG_PHRASE = {
    "sum": "total {c}", "avg": "average {c}", "median": "median {c}", "min": "minimum {c}",
    "max": "maximum {c}", "count": "number of rows", "count_distinct": "number of distinct {c}",
}
OP_TEXT = {"eq": "is", "ne": "is not", "in": "is one of", "not_in": "is not one of", "gt": ">", "gte": ">=",
           "lt": "<", "lte": "<=", "between": "is between"}


def fmt(v) -> str:
    if v is None:
        return "n/a"
    if isinstance(v, float):
        return f"{v:,.0f}" if v == int(v) else f"{v:,.2f}"
    return str(v)


def metric_phrase(plan: QueryPlan, labels: dict[str, str]) -> str:
    c = labels.get(plan.metric.column or "", plan.metric.column or "").lower()
    return AGG_PHRASE[plan.metric.agg].format(c=c)


def filter_phrase(f, labels) -> str:
    col = labels.get(f.column, f.column)
    v = f.value
    if f.op == "between":
        return f"{col} {OP_TEXT['between']} {v[0]} and {v[1]}"
    if isinstance(v, list):
        v = ", ".join(str(x) for x in v)
    return f"{col} {OP_TEXT[f.op]} {v}"


def describe(plan: QueryPlan, labels: dict[str, str]) -> str:
    s = metric_phrase(plan, labels).capitalize()
    if plan.group_by:
        s += " by " + " and ".join(
            (f"{labels.get(g.column, g.column).lower()} ({g.grain})" if g.grain else labels.get(g.column, g.column).lower())
            for g in plan.group_by)
    if plan.compare:
        a, b = plan.compare["periods"]
        s += f", comparing {a.label} with {b.label}"
    if plan.filters:
        s += ", where " + "; ".join(filter_phrase(f, labels) for f in plan.filters)
    return s


def explain(plan: QueryPlan, res: QueryResult, labels: dict[str, str], assumptions: list[str],
            unresolved: dict[str, int], matched_rows: int) -> tuple[str, list[str]]:
    """Returns (headline, notes)."""
    notes = list(assumptions)
    what = metric_phrase(plan, labels)
    nk = len(res.columns) - 1
    if not res.rows or all(r[-1] is None for r in res.rows):
        head = f"No data matched: {describe(plan, labels)}."
    elif nk == 0:
        head = f"The {what} is {fmt(res.rows[0][-1])}"
        head += f" (across {matched_rows:,} matching rows)." if plan.metric.agg != "count" else "."
    elif plan.compare and len(plan.group_by) == 0:
        d = {r[0]: r[1] for r in res.rows}
        a, b = plan.compare["periods"]
        va, vb = d.get(a.label), d.get(b.label)
        head = f"The {what}: {a.label} = {fmt(va)}, {b.label} = {fmt(vb)}"
        if va not in (None, 0) and vb is not None:
            diff = vb - va
            head += f". Change from {a.label} to {b.label}: {'+' if diff >= 0 else ''}{fmt(diff)} ({diff / va:+.1%})."
        else:
            head += "."
    else:
        top = max(res.rows, key=lambda r: (r[-1] is not None, r[-1] if r[-1] is not None else 0))
        key = " / ".join(str(x) for x in top[:-1])
        head = f"{describe(plan, labels)}: {len(res.rows)} result row(s)"
        head += f"; highest is {key} at {fmt(top[-1])}." if len(res.rows) > 1 else f" ({key}: {fmt(top[-1])})."
    for col, n in unresolved.items():
        if col in {f.column for f in plan.filters} | ({plan.metric.column} if plan.metric.column else set()):
            notes.append(f"{n} value(s) in {labels.get(col, col)} could not be read and are excluded. "
                         "Review the flagged changes in the Cleaning tab.")
    if res.truncated:
        notes.append("Results were truncated at the row limit.")
    return head, notes


def chart_for(plan: QueryPlan, res: QueryResult, labels: dict[str, str]) -> dict:
    ycol = metric_phrase(plan, labels).capitalize()
    nk = len(res.columns) - 1
    if not res.rows:
        return {"type": "empty"}
    if nk == 0:
        return {"type": "kpi", "label": ycol, "value": res.rows[0][-1]}
    if plan.compare:
        groups = [labels.get(g.column, g.column) for g in plan.group_by]
        if not groups:
            return {"type": "bar", "x": [str(r[0]) for r in res.rows], "series": [{"name": ycol, "y": [r[1] for r in res.rows]}],
                    "x_title": "Period", "y_title": ycol}
        xs = sorted({" / ".join(str(v) for v in r[1:-1]) for r in res.rows})
        periods = [p.label for p in plan.compare["periods"]]
        series = []
        for p in periods:
            lookup = {" / ".join(str(v) for v in r[1:-1]): r[-1] for r in res.rows if r[0] == p}
            series.append({"name": p, "y": [lookup.get(x) for x in xs]})
        return {"type": "bar", "x": xs, "series": series, "x_title": " / ".join(groups), "y_title": ycol}
    is_time = any(g.grain for g in plan.group_by)
    if len(plan.group_by) == 1:
        kind = "line" if is_time else "bar"
        return {"type": kind, "x": [str(r[0]) for r in res.rows], "series": [{"name": ycol, "y": [r[1] for r in res.rows]}],
                "x_title": labels.get(plan.group_by[0].column, plan.group_by[0].column), "y_title": ycol}
    # two dimensions: first = series, second = x
    xs = sorted({str(r[1]) for r in res.rows})
    names = sorted({str(r[0]) for r in res.rows})
    series = [{"name": n, "y": [next((r[2] for r in res.rows if str(r[0]) == n and str(r[1]) == x), None) for x in xs]}
              for n in names]
    kind = "line" if plan.group_by[1].grain else "bar"
    return {"type": kind, "x": xs, "series": series,
            "x_title": labels.get(plan.group_by[1].column, plan.group_by[1].column), "y_title": ycol}
