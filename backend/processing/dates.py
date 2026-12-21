"""Date shape detection and column-aware resolution to ISO-8601 (YYYY-MM-DD).

Ambiguity (``03/04/2024``: March 4th or 3rd April?) is resolved from evidence in the
*same column*: if any value has a first part > 12 the column is day-first, if any has a
second part > 12 it is month-first. With no evidence we fall back to the configured
default and lower the confidence so the user reviews it. Time-of-day is discarded
(the original value stays in the change ledger).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4,
    "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9, "october": 10, "oct": 10, "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}

_TIME_TAIL = re.compile(
    r"(?:[T\s]+\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?\s*(?:[AaPp][Mm])?\s*(?:Z|[+-]\d{2}:?\d{2})?)$"
)
RE_YMD = re.compile(r"^(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})$")
RE_NUM3 = re.compile(r"^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4}|\d{2})$")
RE_DMY_NAME = re.compile(r"^(\d{1,2})(?:st|nd|rd|th)?[\s\-/]([A-Za-z]{3,9})\.?,?[\s\-/](\d{4}|\d{2})$")
RE_MDY_NAME = re.compile(r"^([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})$")
RE_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass
class DateShape:
    kind: str  # ymd | num3 | dmy_name | mdy_name
    fmt: str  # human label of the detected format
    y: int
    a: int = 0  # for num3: first / second numeric part
    b: int = 0
    m: int = 0  # for named / ymd formats
    d: int = 0


@dataclass
class DateResult:
    original: str
    iso: str | None
    fmt: str
    confidence: float
    status: str  # ok (already ISO) | normalized | ambiguous | invalid
    note: str = ""


def _year(y: str) -> int:
    n = int(y)
    if len(y) == 2:
        return 2000 + n if n <= 68 else 1900 + n
    return n


def detect_shape(s: str) -> DateShape | None:
    t = _TIME_TAIL.sub("", str(s).strip()).strip()
    if m := RE_YMD.match(t):
        return DateShape("ymd", "YYYY-MM-DD", int(m[1]), m=int(m[2]), d=int(m[3]))
    if m := RE_NUM3.match(t):
        return DateShape("num3", "DD/MM/YYYY or MM/DD/YYYY", _year(m[3]), a=int(m[1]), b=int(m[2]))
    if m := RE_DMY_NAME.match(t):
        mon = MONTHS.get(m[2].lower())
        if mon:
            return DateShape("dmy_name", "D Mon YYYY", _year(m[3]), m=mon, d=int(m[1]))
    if m := RE_MDY_NAME.match(t):
        mon = MONTHS.get(m[1].lower())
        if mon:
            return DateShape("mdy_name", "Mon D, YYYY", int(m[3]), m=mon, d=int(m[2]))
    return None


def looks_like_date(s) -> bool:
    return detect_shape(s) is not None


def _mk(y: int, m: int, d: int) -> str | None:
    try:
        return date(y, m, d).isoformat()
    except ValueError:
        return None


def resolve_column(values: list[str], default_dayfirst: bool = False) -> list[DateResult]:
    """Resolve every value of one column. Order of the output matches the input."""
    shapes = [detect_shape(v) for v in values]
    num3 = [s for s in shapes if s and s.kind == "num3"]
    any_a_gt12 = any(s.a > 12 for s in num3)
    any_b_gt12 = any(s.b > 12 for s in num3)
    if any_a_gt12 and not any_b_gt12:
        col_order: str | None = "dmy"
    elif any_b_gt12 and not any_a_gt12:
        col_order = "mdy"
    else:
        col_order = None  # no evidence, or conflicting evidence (decide per value)

    out: list[DateResult] = []
    for raw, sh in zip(values, shapes):
        if sh is None:
            out.append(DateResult(raw, None, "unrecognised", 0.0, "invalid", "not a recognised date"))
            continue
        confidence, status, note, fmt = 0.97, "normalized", "", sh.fmt
        if sh.kind in ("ymd", "dmy_name", "mdy_name"):
            iso = _mk(sh.y, sh.m, sh.d)
        else:
            if sh.a == sh.b:
                order, conf = "mdy", 0.97
            elif sh.a > 12:
                order, conf = "dmy", 0.97
            elif sh.b > 12:
                order, conf = "mdy", 0.97
            elif col_order:
                order, conf = col_order, 0.93
            else:
                order, conf = ("dmy" if default_dayfirst else "mdy"), 0.55
                status, note = "ambiguous", "day/month order is ambiguous in this column"
            iso = _mk(sh.y, sh.b, sh.a) if order == "dmy" else _mk(sh.y, sh.a, sh.b)
            fmt = "DD/MM/YYYY" if order == "dmy" else "MM/DD/YYYY"
            confidence = conf
        if iso is None:
            out.append(DateResult(raw, None, fmt, 0.7, "invalid", "not a real calendar date"))
            continue
        if RE_ISO.match(str(raw).strip()):
            status, confidence = "ok", 1.0
        out.append(DateResult(raw, iso, fmt, confidence, status, note))
    return out
