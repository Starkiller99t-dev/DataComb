"""Run a compiled query on the READ-ONLY engine with a time limit and a row cap.

Defence in depth: (1) the compiler only emits parameterised SELECTs, (2) ``assert_select_only``
re-checks the final text, (3) the connection itself cannot write (SQLite ``mode=ro`` +
``query_only``; Postgres read-only role + ``default_transaction_read_only``), and (4) the
connection can only see the analysis tables (separate SQLite file / separate schema).
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from sqlalchemy import text

from backend.db import AppContext
from backend.services.analyst.compiler import CompiledQuery, assert_select_only


class QueryTimeout(RuntimeError):
    pass


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[list]
    truncated: bool
    elapsed_ms: int


def execute(ctx: AppContext, cq: CompiledQuery, row_limit: int) -> QueryResult:
    assert_select_only(cq.sql)
    timeout = ctx.settings.query_timeout_seconds
    t0 = time.perf_counter()
    with ctx.ro_engine.connect() as conn:
        raw = conn.connection.dbapi_connection
        if ctx.settings.is_sqlite:
            deadline = t0 + timeout
            raw.set_progress_handler(lambda: 1 if time.perf_counter() > deadline else 0, 10_000)
        else:
            conn.execute(text(f"SET LOCAL statement_timeout = {int(timeout * 1000)}"))
        try:
            rows = conn.execute(text(cq.sql), cq.params).fetchall()
        except Exception as e:
            if "interrupt" in str(e).lower() or "statement timeout" in str(e).lower():
                raise QueryTimeout("The query took too long and was stopped.") from e
            raise
        finally:
            if ctx.settings.is_sqlite:
                raw.set_progress_handler(None, 0)
    truncated = len(rows) > row_limit and "row_limit" in cq.params
    rows = rows[:row_limit] if "row_limit" in cq.params else rows
    out = [[(None if v is None else (float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v))
            for v in r] for r in rows]
    return QueryResult(list(cq.columns), out, truncated, round((time.perf_counter() - t0) * 1000))
