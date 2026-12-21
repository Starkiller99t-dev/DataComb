"""Issue detection. Produces *proposals* only; nothing here mutates data.

Each proposal becomes a row in the ``changes`` ledger. One proposal per cell at most
(first detector wins, in this order: missing -> type-specific fix -> outlier), plus
row-level ``duplicate_row`` proposals. Cell proposals on rows that are themselves
proposed as duplicates are dropped (they would be moot if the duplicate is accepted).
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher

import numpy as np
import pandas as pd

from backend.config import Settings
from backend.processing import relations
from backend.processing.dates import resolve_column
from backend.processing.profiling import profile_frame
from backend.processing.values import (
    collapse_ws,
    convert_unit,
    dup_key,
    format_number,
    is_missing,
    is_missing_in,
    is_plain_number,
    name_unit,
    norm_key,
    parse_number,
    real_tokens,
    split_unit,
    unit_family,
)

# Words in a column name that say "this can't be negative".
NONNEG_TOKENS = frozenset({
    "qty", "quantity", "price", "amount", "revenue", "sale", "cost", "age", "unit", "count", "total", "subtotal",
    "salary", "day", "hour", "minute", "min", "sec", "second", "duration", "weight", "distance", "discount",
    "copay", "fee", "tax", "length",
})
FORMAT_KINDS = {"date_format", "number_format", "category_variant", "whitespace", "unit_conversion"}
# Placeholders that are never measurements. -1 and -99 only count when they dominate a column's negatives.
NEG_SENTINELS_ALWAYS = frozenset({-999.0, -9999.0, -99999.0, -999999.0})
NEG_SENTINELS_DOMINANT = frozenset({-1.0, -99.0})
BOOL_WORDS = frozenset({"true", "false", "yes", "no", "y", "n", "t", "f", "0", "1"})
DISCRETE_MAX = 20


def is_nonneg_name(name: str) -> bool:
    toks = [t for t in re.split(r"[^a-z0-9]+", name.lower()) if t]
    return any(t in NONNEG_TOKENS or t.rstrip("s") in NONNEG_TOKENS for t in toks)


@dataclass
class ProposedChange:
    kind: str
    action: str  # replace | drop_row
    row_id: int
    column: str
    old_value: str | None
    new_value: str | None
    confidence: float
    reason: str
    group_key: str | None = None


@dataclass
class Analysis:
    changes: list[ProposedChange]
    columns: list[dict]
    quality: dict
    n_rows: int
    extras: dict = field(default_factory=dict)


# ---------------------------------------------------------------- duplicates


def _row_keys(df: pd.DataFrame) -> list[tuple]:
    cols = [df[c].map(dup_key).tolist() for c in df.columns]
    return list(zip(*cols)) if cols else []


def find_duplicates(df: pd.DataFrame) -> list[ProposedChange]:
    seen: dict[tuple, int] = {}
    raw_seen: dict[tuple, tuple] = {}
    out: list[ProposedChange] = []
    raw_cols = [df[c].fillna("").astype(str).tolist() for c in df.columns]
    for pos, (rid, key) in enumerate(zip(df.index.tolist(), _row_keys(df))):
        if key in seen:
            first = seen[key]
            raw_tuple = tuple(col[pos] for col in raw_cols)
            exact = raw_tuple == raw_seen[key]
            out.append(
                ProposedChange(
                    "duplicate_row", "drop_row", int(rid), "", None, None,
                    1.0 if exact else 0.9,
                    f"Duplicate of row {first + 2}" + ("" if exact else " (differs only in case/whitespace)"),
                    group_key=f"dup:{first}",
                )
            )
        else:
            seen[key] = int(rid)
            raw_seen[key] = tuple(col[pos] for col in raw_cols)
    return out


# ------------------------------------------------------------ per-column logic


def _missing_fill(ctype: str, parsed: list[float], n: int, n_missing: int, settings: Settings):
    if n == 0 or n_missing / n > settings.max_missing_fill_ratio:
        return None, 0.0, ""
    if ctype == "numeric" and parsed:
        med = float(np.median(parsed))
        return format_number(med), 0.5, f"empty value; proposed fill is the column median ({format_number(med)})"
    if ctype == "categorical":
        return "Unknown", 0.6, "empty value; proposed fill is the label 'Unknown'"
    return None, 0.0, ""


def _detect_column(name: str, s: pd.Series, ctype: str, settings: Settings) -> list[ProposedChange]:
    changes: dict[int, ProposedChange] = {}

    def add(pc: ProposedChange) -> None:
        changes.setdefault(pc.row_id, pc)

    rows = [int(r) for r in s.index.tolist()]
    vals = ["" if v is None else str(v) for v in s.tolist()]
    real = real_tokens(vals) if ctype in ("categorical", "text") else frozenset()  # e.g. "NA" = North America
    miss = [is_missing_in(v, real) for v in vals]
    present = [(r, v) for r, v, m in zip(rows, vals, miss) if not m]
    parsed_all = [parse_number(v) for _, v in present] if ctype in ("numeric", "identifier") else []
    good = [p for p in parsed_all if p is not None]

    # 1. missing values
    fill, fconf, freason = _missing_fill(ctype, good, len(vals), sum(miss), settings)
    for r, v, m in zip(rows, vals, miss):
        if not m:
            continue
        if fill is not None:
            add(ProposedChange("missing_value", "replace", r, name, v, fill, fconf, freason, group_key=f"{name}:fill"))
        elif v.strip():
            add(ProposedChange("missing_token", "replace", r, name, v, None, 0.9,
                               f"'{v.strip()}' is a placeholder for a missing value"))

    # 2. type-specific
    if ctype == "numeric":
        neg_frac = (sum(1 for p in good if p < 0) / len(good)) if good else 0.0
        nonneg_col = is_nonneg_name(name) and neg_frac <= 0.05
        target_unit = _target_unit(name, [v for _, v in present])
        dec = _decimals([v for _, v in present])
        negs = Counter(p for p in good if p < 0)
        n_neg = sum(negs.values())
        positives = sorted(p for p in good if p > 0)
        discrete = set(positives) if len(set(positives)) <= DISCRETE_MAX else None
        for (r, v), p in zip(present, parsed_all):
            if p is None:
                fix = _unit_fix(v, target_unit, dec)
                if fix:
                    new, kind, conf, why = fix
                    add(ProposedChange(kind, "replace", r, name, v, new, conf, why, group_key=f"{name}:{kind}"))
                else:
                    add(ProposedChange("invalid_number", "replace", r, name, v, None, 0.6,
                                       f"'{v.strip()}' is not a valid number in a numeric column"))
            elif not is_plain_number(v):
                pct = v.strip().endswith("%")
                add(ProposedChange("number_format", "replace", r, name, v, format_number(p),
                                   0.85 if pct else 0.95,
                                   f"'{v.strip()}' -> {format_number(p)}" + (" (percent sign removed)" if pct else ""),
                                   group_key=f"{name}:number_format"))
            elif nonneg_col and p < 0:
                if p in NEG_SENTINELS_ALWAYS or (p in NEG_SENTINELS_DOMINANT and negs[p] >= 3 and negs[p] >= 0.5 * n_neg):
                    add(ProposedChange("sentinel", "replace", r, name, v, None, 0.8,
                                       f"{v.strip()} is a placeholder code, not a measurement"))
                    continue
                flipped = abs(p)
                hi = _upper_fence(positives)
                if discrete is not None and flipped in discrete:
                    add(ProposedChange("sign_error", "replace", r, name, v, format_number(flipped), 0.85,
                                       f"{v.strip()} -> {format_number(flipped)}: sign looks flipped "
                                       f"({format_number(flipped)} is a normal value in this column)",
                                       group_key=f"{name}:sign_error"))
                elif discrete is None and hi is not None and flipped <= hi:
                    add(ProposedChange("sign_error", "replace", r, name, v, format_number(flipped), 0.7,
                                       f"{v.strip()} -> {format_number(flipped)}: sign looks flipped "
                                       "(column is never negative otherwise)", group_key=f"{name}:sign_error"))
                else:
                    add(ProposedChange("implausible_value", "replace", r, name, v, None, 0.7,
                                       f"negative value ({v.strip()}) in a column that is almost always non-negative"))
        if len(good) >= settings.outlier_min_values:
            q1, q3 = np.percentile(good, [25, 75])
            iqr = q3 - q1
            if iqr > 0:
                k = settings.outlier_iqr_k
                lo, hi = q1 - k * iqr, q3 + k * iqr
                for (r, v), p in zip(present, parsed_all):
                    if p is None or (lo <= p <= hi):
                        continue
                    dist = (lo - p) / iqr if p < lo else (p - hi) / iqr
                    add(ProposedChange("outlier", "replace", r, name, v, None,
                                       round(min(0.9, 0.5 + 0.05 * dist), 2),
                                       f"{v.strip()} is outside [{lo:.2f}, {hi:.2f}] (IQR x {k:g})"))
    elif ctype == "date":
        results = resolve_column([v for _, v in present], settings.default_dayfirst)
        for (r, v), res in zip(present, results):
            if res.status == "ok":
                continue
            if res.iso is None:
                add(ProposedChange("invalid_date", "replace", r, name, v, None, res.confidence or 0.5,
                                   f"'{v.strip()}': {res.note}"))
            else:
                add(ProposedChange("date_format", "replace", r, name, v, res.iso, res.confidence,
                                   f"'{v.strip()}' -> {res.iso} (read as {res.fmt})"
                                   + (f"; {res.note}" if res.note else ""),
                                   group_key=f"{name}:date_format"))
    elif ctype == "categorical":
        words = [v.strip().lower() for _, v in present]
        if words and sum(w in BOOL_WORDS for w in words) / len(words) >= 0.85 and len({w for w in words if w in BOOL_WORDS}) >= 2:
            for (r, v), w in zip(present, words):
                if w not in BOOL_WORDS:
                    add(ProposedChange("invalid_boolean", "replace", r, name, v, None, 0.8,
                                       f"'{v.strip()}' is not a true/false value in a true/false column"))
        _detect_categories(name, present, add)
    elif ctype in ("text", "identifier"):
        for r, v in present:
            if v != collapse_ws(v):
                add(ProposedChange("whitespace", "replace", r, name, v, collapse_ws(v), 0.99,
                                   "extra leading/trailing/repeated whitespace"))
    return list(changes.values())


def _decimals(strings: list[str]) -> int:
    plain = [v for v in strings if is_plain_number(v)]
    d = relations.decimals_of(plain)
    return d if d else 0


def _target_unit(name: str, present: list[str]) -> str | None:
    """The unit this column is in: named by the header (weight_kg) or the clear majority of unit labels."""
    u = name_unit(name)
    if u:
        return u
    seen: Counter = Counter()
    for v in present:
        su = split_unit(v)
        if su and unit_family(su[1]):
            seen[su[1]] += 1
    if seen:
        top, c = seen.most_common(1)[0]
        if c >= 0.5 * sum(seen.values()):
            return top
    return None


def _unit_fix(v: str, target: str | None, dec: int):
    """(new_value, kind, confidence, reason) for ``"80.8 lbs"`` in a kg column, else None."""
    if not target:
        return None
    su = split_unit(v)
    if not su:
        return None
    val, unit = su
    if unit == target:
        return format_number(val), "number_format", 0.95, f"'{v.strip()}' -> {format_number(val)} (unit label removed)"
    out = convert_unit(val, unit, target)
    if out is None:
        return None
    new = format_number(round(out, max(dec, 2) if dec else 2))
    conf = 0.8 if unit_family(target) == "temperature" else 0.9
    return new, "unit_conversion", conf, f"'{v.strip()}' -> {new} {target} (converted from {unit})"


def _upper_fence(positives: list[float]) -> float | None:
    if len(positives) < 5:
        return None
    q1, q3 = np.percentile(positives, [25, 75])
    return float(q3 + 3 * (q3 - q1)) if q3 > q1 else float(max(positives))


def _detect_categories(name: str, present: list[tuple[int, str]], add) -> None:
    variants: dict[str, Counter] = defaultdict(Counter)  # norm key -> Counter(collapsed raw)
    for _, v in present:
        variants[norm_key(v)][collapse_ws(v)] += 1
    canon: dict[str, str] = {}
    totals: dict[str, int] = {}
    for key, c in variants.items():
        canon[key] = sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        totals[key] = sum(c.values())

    # fuzzy: fold rare spellings into a much more common neighbour
    merge: dict[str, tuple[str, float]] = {}
    keys = sorted(totals, key=lambda k: (totals[k], k))
    if len(keys) <= 300:
        for rare in keys:
            if len(rare) < 4:
                continue
            best, best_ratio = None, 0.0
            for common in keys:
                if common == rare or common in merge or totals[common] < 4 * totals[rare]:
                    continue
                if rare[0] != common[0] or re.findall(r"\d+", rare) != re.findall(r"\d+", common):
                    continue
                sm = SequenceMatcher(None, rare, common)
                if sm.real_quick_ratio() < 0.86 or sm.quick_ratio() < 0.86:
                    continue
                ratio = sm.ratio()
                if ratio >= 0.86 and (ratio > best_ratio or (ratio == best_ratio and best and common < best)):
                    best, best_ratio = common, ratio
            if best is not None:
                merge[rare] = (best, best_ratio)

    for r, v in present:
        key = norm_key(v)
        target_key, conf, why = key, 0.95, ""
        if key in merge:
            target_key, ratio = merge[key]
            conf = round(0.55 + 0.3 * (ratio - 0.86) / 0.14, 2)
            why = f" (fuzzy match, similarity {ratio:.2f})"
        target = canon[target_key]
        if collapse_ws(v) != target or v != target:
            add(ProposedChange("category_variant", "replace", r, name, v, target, conf,
                               f"'{v.strip()}' -> '{target}'{why}", group_key=f"{name}:{target}"))


# ------------------------------------------------------------ derived values


def _numeric_frame(work: pd.DataFrame, types: dict[str, str], fixes: dict[tuple[int, str], float]):
    """Numeric columns as float arrays (NaN = unknown), using mechanical format/unit fixes as the value."""
    frame: dict[str, np.ndarray] = {}
    decimals: dict[str, int] = {}
    nonneg: dict[str, bool] = {}
    rows = [int(r) for r in work.index.tolist()]
    for col in work.columns:
        if types.get(col) != "numeric":
            continue
        raw = work[col].tolist()
        arr = np.full(len(raw), np.nan)
        for i, (r, v) in enumerate(zip(rows, raw)):
            if (r, col) in fixes:
                arr[i] = fixes[(r, col)]
            elif not is_missing(v):
                p = parse_number(v)
                if p is not None:
                    arr[i] = p
        frame[col] = arr
        decimals[col] = _decimals([str(v) for v in raw if v is not None])
        ok = arr[np.isfinite(arr)]
        nonneg[col] = bool(is_nonneg_name(col) or (ok.size >= 30 and (ok >= 0).all()))
    return rows, frame, decimals, nonneg


def _derived_changes(work: pd.DataFrame, types: dict[str, str], cell_changes: list[ProposedChange]):
    """Repairs that follow from the table's own arithmetic and id sequences. Returns (derived, flags)."""
    fixes = {(c.row_id, c.column): float(c.new_value) for c in cell_changes
             if c.kind in ("number_format", "unit_conversion") and c.new_value is not None}
    rows, frame, decimals, nonneg = _numeric_frame(work, types, fixes)
    derived: list[ProposedChange] = []
    flags: list[ProposedChange] = []
    if len(frame) >= 3:
        rels = relations.discover(frame)
        reps, sus = relations.repair(frame, rels, decimals, nonneg)
        for rp in reps:
            rid = rows[rp.row]
            old = work.at[rid, rp.column]
            new = format_number(rp.value)
            why = (f"{rp.relation.describe()}; this row gives {new}"
                   f" (holds in {rp.relation.support:.0%} of rows, and no other cell in the row needs to change)")
            derived.append(ProposedChange("derived_value", "replace", rid, rp.column, old, new,
                                          0.85 if rp.was_missing else 0.9, why, group_key=f"{rp.column}:derived"))
        for sp in sus:
            rid = rows[sp.row]
            col = sp.relation.target
            flags.append(ProposedChange("inconsistent_value", "replace", rid, col, work.at[rid, col], None, 0.6,
                                        f"row breaks {sp.relation.describe()}; cannot tell which of "
                                        f"{', '.join(sp.columns)} is wrong"))
    for col in work.columns:
        if types.get(col) not in ("identifier", "text"):
            continue
        vals = ["" if v is None else str(v) for v in work[col].tolist()]
        for fx in relations.sequence_fixes(col, vals):
            rid = int(work.index[fx.pos])
            if fx.value is not None:
                derived.append(ProposedChange("derived_value", "replace", rid, col, vals[fx.pos], fx.value, 0.85,
                                              fx.reason, group_key=f"{col}:sequence"))
            else:
                flags.append(ProposedChange("key_conflict", "replace", rid, col, vals[fx.pos], None, 0.6, fx.reason))
    return derived, flags


# ------------------------------------------------------------------- driver


def analyze(raw: pd.DataFrame, settings: Settings) -> Analysis:
    """``raw``: string DataFrame indexed by 0-based row id."""
    n_total, n_cols = len(raw), len(raw.columns)
    dup_changes = find_duplicates(raw)
    dup_ids = {c.row_id for c in dup_changes}
    work = raw.drop(index=list(dup_ids))

    profiles = profile_frame(work, settings.default_dayfirst)
    types = {p["name"]: p["type"] for p in profiles}

    cell_changes: list[ProposedChange] = []
    for col in work.columns:
        cell_changes.extend(_detect_column(col, work[col], types[col], settings))

    # Derived repairs outrank guesses: a value the table's own arithmetic pins down beats a flag or a median fill.
    # A mechanical unit conversion outranks a derived value (it reads the cell itself).
    derived, flags = _derived_changes(work, types, cell_changes)
    merged: dict[tuple[int, str], ProposedChange] = {}
    for c in cell_changes:
        if c.kind == "unit_conversion":
            merged[(c.row_id, c.column)] = c
    for c in derived:
        merged.setdefault((c.row_id, c.column), c)
    for c in cell_changes:
        merged.setdefault((c.row_id, c.column), c)
    for c in flags:
        merged.setdefault((c.row_id, c.column), c)
    cell_changes = list(merged.values())

    # near-duplicates: rows that become identical once formatting fixes are applied
    view = work.copy()
    for c in cell_changes:
        if c.kind in FORMAT_KINDS and c.new_value is not None:
            view.at[c.row_id, c.column] = c.new_value
    seen: dict[tuple, int] = {}
    near: list[ProposedChange] = []
    for rid, key in zip(view.index.tolist(), _row_keys(view)):
        if key in seen:
            near.append(ProposedChange(
                "duplicate_row", "drop_row", int(rid), "", None, None, 0.8,
                f"After normalising formats this row matches row {seen[key] + 2}",
                group_key=f"dup:{seen[key]}"))
        else:
            seen[key] = int(rid)
    near_ids = {c.row_id for c in near}
    cell_changes = [c for c in cell_changes if c.row_id not in near_ids]

    changes = dup_changes + near + sorted(cell_changes, key=lambda c: (c.column, c.row_id))
    quality = _quality_report(raw, work, profiles, changes, near_ids, n_total, n_cols)
    return Analysis(changes, profiles, quality, n_total)


def _quality_report(raw, work, profiles, changes, near_ids, n_total, n_cols) -> dict:
    counts = Counter(c.kind for c in changes)
    missing_cells = sum(p["missing"] for p in profiles)
    n_dups = counts.get("duplicate_row", 0)
    dropped = {c.row_id for c in changes if c.kind == "duplicate_row"}
    affected = {(c.row_id, c.column) for c in changes if c.action == "replace"}
    real_by_col = {}
    for p in profiles:
        if p["type"] in ("categorical", "text"):
            real_by_col[p["name"]] = real_tokens(["" if v is None else str(v) for v in work[p["name"]].tolist()])
    for col in work.columns:
        real = real_by_col.get(col, frozenset())
        for rid, v in zip(work.index.tolist(), work[col].tolist()):
            if rid not in near_ids and is_missing_in(v, real):
                affected.add((int(rid), col))
    total_cells = max(1, n_total * n_cols)
    affected_n = len(affected) + len(dropped) * n_cols
    score = round(100 * (1 - min(1.0, affected_n / total_cells)), 1)

    lines: list[str] = []

    def add(n: int, text: str) -> None:
        if n:
            lines.append(f"{n} {text}")

    add(n_dups, "duplicate records detected.")
    add(missing_cells, "missing values identified.")
    add(counts.get("date_format", 0), "inconsistent date formats flagged for correction.")
    add(counts.get("invalid_date", 0), "invalid dates flagged.")
    add(counts.get("number_format", 0), "formatted numbers flagged for normalisation.")
    add(counts.get("unit_conversion", 0), "values in another unit flagged for conversion.")
    add(counts.get("invalid_number", 0) + counts.get("implausible_value", 0) + counts.get("sentinel", 0),
        "incorrect numerical entries flagged.")
    add(counts.get("sign_error", 0), "values with a flipped sign flagged for correction.")
    add(counts.get("derived_value", 0), "values recomputed from the table's own arithmetic or id sequence.")
    add(counts.get("inconsistent_value", 0) + counts.get("key_conflict", 0),
        "rows that contradict the table's own rules, left for review.")
    add(counts.get("invalid_boolean", 0), "invalid true/false entries flagged.")
    add(counts.get("category_variant", 0), "spelling/case variants of the same category flagged.")
    add(counts.get("outlier", 0), "suspicious outliers flagged.")
    add(counts.get("whitespace", 0), "values with stray whitespace flagged.")
    return {
        "rows_total": n_total,
        "rows_after_dedup": n_total - n_dups,
        "columns_total": n_cols,
        "issue_counts": dict(counts),
        "missing_cells": missing_cells,
        "quality_score": score,
        "score_formula": "100 x (1 - cells affected by any flagged issue / total cells); a duplicate row counts as all its cells",
        "headlines": lines,
    }
