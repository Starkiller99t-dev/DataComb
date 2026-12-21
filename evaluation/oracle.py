"""Independent pandas implementation of the expected answer for each evaluation question.

It shares no code with the NL parser, the SQL compiler or the executor, so agreement between the two
is real evidence of correctness (rather than the system grading itself).
"""

from __future__ import annotations

import pandas as pd

MISSING = "(missing)"


def _bucket(s: pd.Series, grain: str) -> pd.Series:
    if grain == "month":
        return s.str[:7]
    if grain == "year":
        return s.str[:4]
    q = ((s.str[5:7].astype(float) + 2) // 3).astype(int).astype(str)
    return s.str[:4] + "-Q" + q


def _apply_filter(d: pd.DataFrame, f: dict) -> pd.DataFrame:
    c, op, v = f["col"], f["op"], f["value"]
    s = d[c]
    if op == "eq":
        m = s == v
    elif op == "in":
        m = s.isin(v)
    elif op == "ne":
        m = s.isna() | (s != v)
    elif op == "not_in":
        m = s.isna() | ~s.isin(v)
    elif op == "gt":
        m = s > v
    elif op == "gte":
        m = s >= v
    elif op == "lt":
        m = s < v
    elif op == "lte":
        m = s <= v
    elif op == "between":
        m = s.between(v[0], v[1])
    else:
        raise ValueError(op)
    return d[m.fillna(False)]


def _agg(g, agg: str, col: str | None):
    if agg == "count":
        return g.size() if col is None else g[col].count()
    return {"sum": g[col].sum, "avg": g[col].mean, "median": g[col].median, "min": g[col].min,
            "max": g[col].max, "count_distinct": g[col].nunique}[agg]()


def compute(df: pd.DataFrame, spec: dict) -> list[list]:
    d = df
    for f in spec.get("filters", []):
        d = _apply_filter(d, f)
    agg, col = spec["agg"], spec.get("col")
    if col and agg in ("sum", "avg", "median", "min", "max"):
        d = d[d[col].notna()]
    ranking = spec.get("limit") is not None
    keys: list[pd.Series] = []
    names: list[str] = []
    for g in spec.get("group", []):
        if ":" in g:
            grain, c = g.split(":")
            d = d[d[c].notna()]
            keys.append(_bucket(d[c], grain))
        else:
            if ranking:
                d = d[d[g].notna()]
            keys.append(d[g].fillna(MISSING) if not ranking else d[g])
        names.append(g)
    cmp = spec.get("compare")
    if cmp:
        c = cmp["col"]
        parts = []
        for p in cmp["periods"]:
            sub = d[(d[c] >= p["start"]) & (d[c] <= p["end"])].copy()
            sub["__period"] = p["label"]
            parts.append(sub)
        d = pd.concat(parts)
        keys = [d["__period"]] + [d[g].fillna(MISSING) for g in spec.get("group", [])]
    if not keys:
        if agg == "count" and col is None:
            v = len(d)
        else:
            v = _agg(d, agg, col)
        return [[None if pd.isna(v) else float(v)]]
    frame = d.assign(**{f"__k{i}": k for i, k in enumerate(keys)})
    kcols = [f"__k{i}" for i in range(len(keys))]
    grouped = frame.groupby(kcols, dropna=False)
    res = _agg(grouped, agg, col)
    out = res.reset_index()
    out.columns = kcols + ["metric"]
    desc = spec.get("order") == "desc"
    if spec.get("order"):
        out = out.sort_values(["metric"] + kcols, ascending=[not desc] + [True] * len(kcols), kind="mergesort")
    else:
        out = out.sort_values(kcols, kind="mergesort")
    if spec.get("limit"):
        out = out.head(spec["limit"])
    return [[*(None if pd.isna(x) else x for x in r[:-1]), None if pd.isna(r[-1]) else float(r[-1])]
            for r in out.itertuples(index=False, name=None)]


def rows_match(got: list[list], want: list[list], ordered: bool, rel: float = 1e-6) -> tuple[bool, str]:
    if len(got) != len(want):
        return False, f"row count {len(got)} != {len(want)}"
    if not ordered:
        key = lambda r: tuple(str(x) for x in r[:-1])  # noqa: E731
        got, want = sorted(got, key=key), sorted(want, key=key)
    for g, w in zip(got, want):
        if [str(x) for x in g[:-1]] != [str(x) for x in w[:-1]]:
            return False, f"keys {g[:-1]} != {w[:-1]}"
        a, b = g[-1], w[-1]
        if (a is None) != (b is None) or (a is not None and abs(a - b) > rel * max(1.0, abs(b))):
            return False, f"value {a} != {b} at {g[:-1]}"
    return True, ""
