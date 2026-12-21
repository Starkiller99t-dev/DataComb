"""Deriving cleaned data from raw data + the decision ledger.

``clean = raw + {accepted changes}``. Pending and rejected changes are *not* applied, so
undoing any decision is a status flip followed by a rebuild; the raw data is never touched.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from typing import Protocol

import pandas as pd

from backend.processing.values import is_missing

ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ChangeLike(Protocol):
    action: str
    row_id: int
    column: str
    new_value: str | None
    status: str


def apply_accepted(raw: pd.DataFrame, changes: Iterable[ChangeLike]) -> pd.DataFrame:
    out = raw.copy()
    drops: set[int] = set()
    by_col: dict[str, dict[int, str | None]] = defaultdict(dict)
    for c in changes:
        if c.status != "accepted":
            continue
        if c.action == "drop_row":
            drops.add(c.row_id)
        else:
            by_col[c.column][c.row_id] = c.new_value
    for col, mapping in by_col.items():
        rows = [r for r in mapping if r in out.index]
        if not rows:
            continue
        out[col] = out[col].astype(object)
        out.loc[rows, col] = pd.Series({r: mapping[r] for r in rows}, dtype=object)
    return out.drop(index=[r for r in drops if r in out.index])


def coerce_for_analysis(df: pd.DataFrame, types: dict[str, str]) -> tuple[pd.DataFrame, dict[str, int]]:
    """Type the cleaned frame for querying.

    Values that cannot be typed (e.g. ``$1,200`` left in a numeric column because its fix was
    rejected) become NULL and are counted in the returned ``unresolved`` map so the UI can say so.
    """
    typed = pd.DataFrame(index=df.index)
    unresolved: dict[str, int] = {}
    for col in df.columns:
        s = df[col].astype(object).where(df[col].notna(), None)
        t = types.get(col, "text")
        if t == "numeric":
            cleaned = s.map(lambda v: None if is_missing(v) else v)
            num = pd.to_numeric(cleaned, errors="coerce")
            unresolved[col] = int((num.isna() & cleaned.notna()).sum())
            typed[col] = num.astype(float)
        elif t == "date":
            def to_iso(v):
                if v is None or is_missing(v):
                    return None
                v = str(v).strip()
                return v if ISO.match(v) else "\x00bad"

            iso = s.map(to_iso)
            bad = iso == "\x00bad"
            unresolved[col] = int(bad.sum())
            typed[col] = iso.where(~bad, None)
        else:
            typed[col] = s.map(lambda v: None if v is None or (isinstance(v, str) and v == "") else v)
    return typed, {k: v for k, v in unresolved.items() if v}
