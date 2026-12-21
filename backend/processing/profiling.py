"""Column type inference and distribution profiling (all values arrive as strings)."""

from __future__ import annotations

import re
from collections import Counter

import numpy as np
import pandas as pd

from backend.processing.dates import looks_like_date, resolve_column
from backend.processing.values import (
    collapse_ws,
    is_missing,
    is_missing_in,
    norm_key,
    parse_number,
    real_tokens,
    split_unit,
    unit_family,
)

IDENT_NAME = re.compile(r"(^|_)(id|uuid|guid|key|zip|postal|phone|sku)($|_)")
MEASURE_NAME = re.compile(r"(amount|price|cost|revenue|sales|qty|quantity|total|salary|units|age|score|rate|value|balance)")
CATEGORICAL_MAX_DISTINCT = 200
TYPE_THRESHOLD = 0.8


def infer_type(name: str, values: list[str]) -> str:
    vals = [v for v in values if not is_missing(v)]
    n = len(vals)
    if n == 0:
        return "empty"
    ident_name = bool(IDENT_NAME.search(name))
    parsed = [parse_number(v) for v in vals]
    for i, p in enumerate(parsed):  # "80.8 lbs" counts as a number with a unit label
        if p is None:
            su = split_unit(vals[i])
            if su and unit_family(su[1]):
                parsed[i] = su[0]
    n_num = sum(p is not None for p in parsed)
    if n_num / n >= TYPE_THRESHOLD:
        good = [p for p in parsed if p is not None]
        integral = all(p == int(p) for p in good)
        unique_ints = n >= 20 and integral and len(set(good)) / len(good) >= 0.98 and not MEASURE_NAME.search(name.lower())
        if ident_name or unique_ints:
            return "identifier"
        return "numeric"
    if sum(looks_like_date(v) for v in vals) / n >= TYPE_THRESHOLD:
        return "date"
    if ident_name:
        return "identifier"
    distinct = len({norm_key(v) for v in vals})
    if distinct <= CATEGORICAL_MAX_DISTINCT and distinct <= 0.5 * n:
        return "categorical"
    return "text"


def _numeric_stats(vals: list[float]) -> dict:
    a = np.asarray(vals, dtype=float)
    q1, med, q3 = np.percentile(a, [25, 50, 75])
    counts, edges = np.histogram(a, bins=10)
    return {
        "count": int(a.size),
        "min": float(a.min()),
        "max": float(a.max()),
        "mean": float(a.mean()),
        "median": float(med),
        "std": float(a.std(ddof=1)) if a.size > 1 else 0.0,
        "q1": float(q1),
        "q3": float(q3),
        "histogram": {"edges": [float(e) for e in edges], "counts": [int(c) for c in counts]},
    }


def profile_column(name: str, series: pd.Series, default_dayfirst: bool = False) -> dict:
    values = ["" if v is None else str(v) for v in series.tolist()]
    n = len(values)
    ctype = infer_type(name, values)
    real = real_tokens(values) if ctype in ("categorical", "text") else frozenset()
    missing = sum(is_missing_in(v, real) for v in values)
    present = [v for v in values if not is_missing_in(v, real)]
    prof: dict = {
        "name": name,
        "type": ctype,
        "n": n,
        "missing": missing,
        "missing_pct": round(100 * missing / n, 2) if n else 0.0,
        "distinct": len({collapse_ws(v) for v in present}),
    }
    if ctype in ("numeric", "identifier"):
        good = [p for p in (parse_number(v) for v in present) if p is not None]
        if good:
            prof["numeric"] = _numeric_stats(good)
    elif ctype == "date":
        res = resolve_column(present, default_dayfirst)
        isos = sorted(r.iso for r in res if r.iso)
        prof["date"] = {
            "min": isos[0] if isos else None,
            "max": isos[-1] if isos else None,
            "formats": dict(Counter(r.fmt for r in res)),
        }
    if ctype in ("categorical", "text", "identifier"):
        top = Counter(collapse_ws(v) for v in present).most_common(10)
        prof["top_values"] = [{"value": v, "count": c} for v, c in top]
    return prof


def profile_frame(df: pd.DataFrame, default_dayfirst: bool = False) -> list[dict]:
    return [profile_column(c, df[c], default_dayfirst) for c in df.columns]
