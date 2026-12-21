"""Low-level value helpers: missing tokens, text normalisation, number parsing."""

from __future__ import annotations

import re
import unicodedata

MISSING_TOKENS = frozenset({"", "na", "n/a", "#n/a", "nan", "null", "none", "nil", "-", "--", "?", "missing"})


def is_missing(v) -> bool:
    if v is None:
        return True
    if isinstance(v, float) and v != v:  # NaN
        return True
    return str(v).strip().lower() in MISSING_TOKENS


# Tokens that are also ordinary category codes ("NA" = North America, "None" = no discount).
# Symbols such as "n/a", "-" or "?" are never codes.
_CODE_LIKE = re.compile(r"^[a-z]+$")
REAL_TOKEN_MIN_COUNT = 5
REAL_TOKEN_MIN_SHARE = 0.05


def real_tokens(values) -> frozenset[str]:
    """Missing-looking tokens that occur so often in a column that they must be real values, not gaps."""
    vals = [str(v).strip().lower() for v in values if v is not None]
    n = len(vals)
    if n == 0:
        return frozenset()
    counts: dict[str, int] = {}
    for v in vals:
        if v and v in MISSING_TOKENS and _CODE_LIKE.match(v):
            counts[v] = counts.get(v, 0) + 1
    return frozenset(t for t, c in counts.items() if c >= REAL_TOKEN_MIN_COUNT and c / n >= REAL_TOKEN_MIN_SHARE)


def is_missing_in(v, real: frozenset[str]) -> bool:
    """``is_missing`` that respects the column's real tokens."""
    if real and v is not None and str(v).strip().lower() in real:
        return False
    return is_missing(v)


def collapse_ws(s: str) -> str:
    return " ".join(s.split())


def norm_key(v) -> str:
    """Canonical comparison key: accents stripped, casefolded, punctuation removed."""
    if v is None or (isinstance(v, float) and v != v) or not str(v).strip():
        return ""
    s = unicodedata.normalize("NFKD", str(v))
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).casefold()
    s = re.sub(r"[^\w\s]", " ", s)
    return collapse_ws(s)


def dup_key(v) -> str:
    """Light normalisation for duplicate detection: keeps punctuation and signs (-5 != 5)."""
    if is_missing(v):
        return ""
    return collapse_ws(str(v)).casefold()


_NUM = re.compile(
    r"^(?P<sign>[+-])?\s*(?P<cur>[$€£])?\s*"
    r"(?P<body>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)\s*(?P<pct>%)?$"
)
_SCI = re.compile(r"^[+-]?\d+(?:\.\d+)?[eE][+-]?\d+$")
_PLAIN = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$")


def parse_number(s) -> float | None:
    """Lenient parse: ``$1,200.50``, ``(300)``, ``-5``, ``12%``, ``1e3``. Returns None if not numeric."""
    if s is None:
        return None
    t = str(s).strip()
    if not t:
        return None
    neg = False
    if len(t) > 2 and t[0] == "(" and t[-1] == ")":
        neg, t = True, t[1:-1].strip()
    if _SCI.match(t):
        v = float(t)
        return -v if neg else v
    m = _NUM.match(t)
    if not m:
        return None
    v = float(m.group("body").replace(",", ""))
    if m.group("sign") == "-":
        neg = not neg
    return -v if neg else v


def is_plain_number(s) -> bool:
    return bool(_PLAIN.match(str(s).strip()))


def format_number(v: float) -> str:
    if v == int(v) and abs(v) < 1e15:
        return str(int(v))
    return f"{v:.15g}"


# ------------------------------------------------------------------ units

# unit -> (family, factor to the family's base unit). Temperature is handled separately (affine).
_UNITS: dict[str, tuple[str, float]] = {}
for _fam, _table in {
    "mass": {"kg": 1.0, "g": 0.001, "mg": 1e-6, "lb": 0.45359237, "lbs": 0.45359237, "oz": 0.028349523125},
    "length": {"km": 1000.0, "m": 1.0, "cm": 0.01, "mm": 0.001, "mi": 1609.344, "mile": 1609.344,
               "miles": 1609.344, "ft": 0.3048, "yd": 0.9144},
    "time": {"sec": 1.0, "secs": 1.0, "s": 1.0, "second": 1.0, "seconds": 1.0, "min": 60.0, "mins": 60.0,
             "minute": 60.0, "minutes": 60.0, "h": 3600.0, "hr": 3600.0, "hrs": 3600.0, "hour": 3600.0,
             "hours": 3600.0, "d": 86400.0, "day": 86400.0, "days": 86400.0},
    "volume": {"l": 1.0, "ml": 0.001, "gal": 3.785411784},
    "temperature": {"c": 1.0, "f": 1.0, "k": 1.0},
}.items():
    for _u, _f in _table.items():
        _UNITS[f"{_fam}:{_u}"] = (_fam, _f)

_FAMILIES = {"mass", "length", "time", "volume", "temperature"}
_SUFFIX = re.compile(r"^(?P<num>[+-]?\s*(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|[+-]?\.\d+)\s*°?\s*(?P<unit>[A-Za-z]{1,7})\.?$")


def split_unit(s) -> tuple[float, str] | None:
    """``"80.8 lbs"`` -> (80.8, "lbs"); None when there is no number+word shape."""
    m = _SUFFIX.match(str(s).strip())
    if not m:
        return None
    num = parse_number(m.group("num").replace(" ", ""))
    return None if num is None else (num, m.group("unit").lower())


def unit_family(unit: str) -> str | None:
    for fam in _FAMILIES:
        if f"{fam}:{unit}" in _UNITS:
            return fam
    return None


def convert_unit(value: float, unit: str, target: str) -> float | None:
    """Convert ``value`` from ``unit`` to ``target`` (both lowercase tokens); None if incompatible/unknown."""
    fam = unit_family(target)
    if fam is None or f"{fam}:{unit}" not in _UNITS:
        return None
    if fam == "temperature":
        c = {"c": value, "f": (value - 32.0) * 5.0 / 9.0, "k": value - 273.15}[unit]
        return {"c": c, "f": c * 9.0 / 5.0 + 32.0, "k": c + 273.15}[target]
    return value * _UNITS[f"{fam}:{unit}"][1] / _UNITS[f"{fam}:{target}"][1]


def name_unit(column: str) -> str | None:
    """Unit named by the column header (``weight_kg``, ``duration_min``, ``transit_hours``), if any."""
    for tok in reversed(re.split(r"[^a-z0-9]+", column.lower())):
        if tok and unit_family(tok) and tok not in ("s", "d", "m", "l", "f", "k", "g"):
            return tok
        if tok in ("c", "f", "k") and tok == re.split(r"[^a-z0-9]+", column.lower())[-1]:
            # a lone trailing "c" is only a unit in names like temperature_c
            if "temp" in column.lower():
                return tok
    return None
