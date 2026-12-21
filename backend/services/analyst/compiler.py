"""Compile a validated QueryPlan into one parameterised, read-only SELECT.

Safety properties (all enforced here, then again by the read-only connection):

* identifiers come only from the dataset schema and are always double-quoted;
* every user-derived value is a bound parameter, never interpolated;
* the output must be a single SELECT/WITH statement (``assert_select_only``);
* a LIMIT is always applied.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from backend.services.analyst.plan import QueryPlan

_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|attach|detach|pragma|replace|truncate|grant|revoke|vacuum|copy|call)\b",
    re.I,
)


class UnsafeSQL(RuntimeError):
    pass


@dataclass
class CompiledQuery:
    sql: str
    params: dict
    columns: list[str]


def assert_select_only(sql: str) -> None:
    stripped = re.sub(r'"[^"]*"', '""', sql)  # ignore quoted identifiers
    stripped = re.sub(r":\w+", ":p", stripped)
    if ";" in stripped or not re.match(r"^\s*(select|with)\b", stripped, re.I):
        raise UnsafeSQL("only a single SELECT statement is allowed")
    if _FORBIDDEN.search(stripped):
        raise UnsafeSQL("statement contains a forbidden keyword")


def _q(name: str) -> str:
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", name):
        raise UnsafeSQL(f"bad identifier {name!r}")
    return f'"{name}"'


def _table(schema: dict) -> str:
    t = _q(schema["table"])
    return f'{_q(schema["schema"])}.{t}' if schema.get("schema") else t


def _dim(col: str, grain: str | None) -> str:
    c = _q(col)
    if grain == "month":
        return f"SUBSTR({c}, 1, 7)"
    if grain == "year":
        return f"SUBSTR({c}, 1, 4)"
    if grain == "quarter":
        return f"(SUBSTR({c}, 1, 4) || '-Q' || ((CAST(SUBSTR({c}, 6, 2) AS INTEGER) + 2) / 3))"
    return c


def _agg(metric) -> str:
    c = _q(metric.column) if metric.column else None
    return {
        "sum": f"SUM({c})", "avg": f"AVG({c})", "min": f"MIN({c})", "max": f"MAX({c})",
        "count": "COUNT(*)" if c is None else f"COUNT({c})",
        "count_distinct": f"COUNT(DISTINCT {c})",
    }[metric.agg]


def _where(plan: QueryPlan, params: dict) -> list[str]:
    clauses: list[str] = []
    n = 0

    def bind(v) -> str:
        nonlocal n
        key = f"p{n}"
        n += 1
        params[key] = v
        return f":{key}"

    for f in plan.filters:
        c = _q(f.column)
        if f.op == "eq":
            clauses.append(f"{c} = {bind(f.value)}")
        elif f.op == "ne":
            clauses.append(f"({c} IS NULL OR {c} <> {bind(f.value)})")
        elif f.op == "in":
            clauses.append(f"{c} IN ({', '.join(bind(v) for v in f.value)})")
        elif f.op == "not_in":
            clauses.append(f"({c} IS NULL OR {c} NOT IN ({', '.join(bind(v) for v in f.value)}))")
        elif f.op == "between":
            clauses.append(f"{c} BETWEEN {bind(f.value[0])} AND {bind(f.value[1])}")
        else:
            op = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[f.op]
            clauses.append(f"{c} {op} {bind(f.value)}")
    ranking = plan.limit is not None and plan.order in ("metric_desc", "metric_asc")
    for g in plan.group_by:
        if g.grain or ranking:  # time buckets need a date; a ranking shouldn't rank the "missing" label
            clauses.append(f"{_q(g.column)} IS NOT NULL")
    if plan.metric.agg in ("sum", "avg", "min", "max", "median") and plan.metric.column:
        clauses.append(f"{_q(plan.metric.column)} IS NOT NULL")
    return clauses


def compile_plan(plan: QueryPlan, schema: dict, row_limit: int, count_only: bool = False) -> CompiledQuery:
    params: dict = {}
    table = _table(schema)
    where = _where(plan, params)
    cmp = plan.compare
    dims = [_dim(g.column, g.grain) for g in plan.group_by]

    if count_only:
        sql = f"SELECT COUNT(*) AS n FROM {table}" + (" WHERE " + " AND ".join(where) if where else "")
        assert_select_only(sql)
        return CompiledQuery(sql, params, ["n"])

    period_expr = None
    if cmp:
        d = _q(cmp["column"])
        a, b = cmp["periods"]
        params.update(pa_s=a.start, pa_e=a.end, pb_s=b.start, pb_e=b.end, la=a.label, lb=b.label)
        period_expr = (f"CASE WHEN {d} BETWEEN :pa_s AND :pa_e THEN :la "
                       f"WHEN {d} BETWEEN :pb_s AND :pb_e THEN :lb END")
        where = where + [f"({d} BETWEEN :pa_s AND :pa_e OR {d} BETWEEN :pb_s AND :pb_e)"]

    keys = ([period_expr] if period_expr else []) + dims  # partition/group expressions
    names = (["period"] if period_expr else []) + [f"g{i}" for i in range(len(dims))]
    n_keys = len(keys)

    if plan.metric.agg == "median":
        mc = _q(plan.metric.column)
        part = f"PARTITION BY {', '.join(keys)}" if n_keys else ""  # expressions, not aliases (not visible in-SELECT)
        inner_cols = ", ".join(f"{k} AS k{i}" for i, k in enumerate(keys))
        inner_cols = (inner_cols + ", " if inner_cols else "") + f"{mc} AS v"
        w = " AND ".join(where) if where else "1=1"
        inner = (f"SELECT {inner_cols}, ROW_NUMBER() OVER ({part} ORDER BY {mc}) AS rn, "
                 f"COUNT(*) OVER ({part}) AS cnt FROM {table} WHERE {w}")
        sel_keys = ", ".join(f"k{i} AS {names[i]}" for i in range(n_keys))
        group = f" GROUP BY {', '.join(str(i + 1) for i in range(n_keys))}" if n_keys else ""
        sql = (f"SELECT {sel_keys + ', ' if sel_keys else ''}AVG(v) AS metric FROM ({inner}) AS q "
               f"WHERE rn IN ((cnt + 1) / 2, (cnt + 2) / 2){group}")
    else:
        sel = ", ".join(f"{k} AS {n}" for k, n in zip(keys, names))
        sel = (sel + ", " if sel else "") + f"{_agg(plan.metric)} AS metric"
        sql = f"SELECT {sel} FROM {table}"
        if where:
            sql += " WHERE " + " AND ".join(where)
        if n_keys:
            sql += " GROUP BY " + ", ".join(str(i + 1) for i in range(n_keys))

    metric_pos = n_keys + 1
    order = plan.order
    is_time = any(g.grain for g in plan.group_by)
    if order == "auto":
        order = "group_asc" if (is_time or cmp) else ("metric_desc" if n_keys else "group_asc")
    if n_keys:
        tie = ", ".join(f"{i + 1} ASC" for i in range(n_keys))
        if order == "metric_desc":
            sql += f" ORDER BY {metric_pos} DESC, {tie}"
        elif order == "metric_asc":
            sql += f" ORDER BY {metric_pos} ASC, {tie}"
        else:
            sql += f" ORDER BY {tie}"
    limit = min(plan.limit or row_limit, row_limit)
    params["row_limit"] = limit + 1  # one extra row tells us whether we truncated
    sql += " LIMIT :row_limit"
    assert_select_only(sql)
    return CompiledQuery(sql, params, names + ["metric"])
