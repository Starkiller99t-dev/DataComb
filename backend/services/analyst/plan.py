"""The analyst's intermediate representation.

Natural language is parsed into a ``QueryPlan`` (plain data). Only a validated plan is ever
compiled to SQL, and the compiler only emits identifiers that come from the dataset's own
schema. Free text from the user never reaches the database.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

AGGS = {"sum", "avg", "min", "max", "median", "count", "count_distinct"}
OPS = {"eq", "ne", "in", "not_in", "gt", "gte", "lt", "lte", "between"}
GRAINS = {None, "month", "quarter", "year"}


class PlanError(ValueError):
    pass


@dataclass
class Metric:
    agg: str
    column: str | None = None  # None => COUNT(*)


@dataclass
class GroupBy:
    column: str
    grain: str | None = None


@dataclass
class Filter:
    column: str
    op: str
    value: Any = None  # scalar | list | [lo, hi] for between


@dataclass
class Period:
    label: str
    start: str  # inclusive ISO date
    end: str  # inclusive ISO date


@dataclass
class QueryPlan:
    metric: Metric
    group_by: list[GroupBy] = field(default_factory=list)
    filters: list[Filter] = field(default_factory=list)
    order: str = "auto"  # auto | metric_desc | metric_asc | group_asc
    limit: int | None = None
    compare: dict | None = None  # {"column": str, "periods": [Period, Period]}

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> QueryPlan:
        comp = d.get("compare")
        return cls(
            metric=Metric(**d["metric"]),
            group_by=[GroupBy(**g) for g in d.get("group_by", [])],
            filters=[Filter(**f) for f in d.get("filters", [])],
            order=d.get("order", "auto"),
            limit=d.get("limit"),
            compare=None if not comp else {"column": comp["column"],
                                           "periods": [Period(**p) if isinstance(p, dict) else p
                                                       for p in comp["periods"]]},
        )


def validate_plan(plan: QueryPlan, schema: dict, row_limit: int) -> None:
    """Raise PlanError unless the plan only touches known columns with compatible types."""
    cols = {c["name"]: c for c in schema["columns"] if not c["name"].startswith("_")}

    def need(name: str) -> dict:
        if name not in cols:
            raise PlanError(f"unknown column: {name!r}")
        return cols[name]

    m = plan.metric
    if m.agg not in AGGS:
        raise PlanError(f"unsupported aggregation: {m.agg!r}")
    if m.column is None:
        if m.agg != "count":
            raise PlanError("only count can run without a column")
    else:
        mc = need(m.column)
        if m.agg in {"sum", "avg", "median"} and mc["type"] != "numeric":
            raise PlanError(f"{m.agg} needs a numeric column; {m.column!r} is {mc['type']}")
        if m.agg in {"min", "max"} and mc["type"] not in ("numeric", "date"):
            raise PlanError(f"{m.agg} needs a numeric or date column; {m.column!r} is {mc['type']}")
    for g in plan.group_by:
        gc = need(g.column)
        if g.grain not in GRAINS:
            raise PlanError(f"unsupported grain: {g.grain!r}")
        if g.grain and gc["type"] != "date":
            raise PlanError(f"time grain needs a date column; {g.column!r} is {gc['type']}")
        if gc["type"] == "numeric" and not g.grain:
            raise PlanError(f"cannot group by numeric column {g.column!r}")
    if len(plan.group_by) > 2:
        raise PlanError("at most two group-by columns are supported")
    for f in plan.filters:
        fc = need(f.column)
        if f.op not in OPS:
            raise PlanError(f"unsupported operator: {f.op!r}")
        _check_value(f, fc)
    if plan.compare:
        dc = need(plan.compare["column"])
        if dc["type"] != "date":
            raise PlanError("period comparison needs a date column")
        if len(plan.compare["periods"]) != 2:
            raise PlanError("period comparison needs exactly two periods")
    if plan.limit is not None and not (1 <= plan.limit <= row_limit):
        raise PlanError(f"limit must be between 1 and {row_limit}")
    if plan.order not in {"auto", "metric_desc", "metric_asc", "group_asc"}:
        raise PlanError("invalid order")


def _check_value(f: Filter, col: dict) -> None:
    def ok(v: Any) -> bool:
        if col["type"] == "numeric":
            return isinstance(v, (int, float)) and not isinstance(v, bool)
        return isinstance(v, str)

    vals = f.value if f.op in {"in", "not_in", "between"} else [f.value]
    if not isinstance(vals, list) or not vals or not all(ok(v) for v in vals):
        raise PlanError(f"filter value for {f.column!r} has the wrong type")
    if f.op == "between" and len(vals) != 2:
        raise PlanError("between needs two values")
