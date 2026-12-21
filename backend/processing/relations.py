"""Arithmetic and sequence relations between columns, discovered from the data itself.

A table often carries its own redundancy: ``subtotal = quantity x unit_price x (1 - discount/100)``,
``total = subtotal + tax``, ``tax = subtotal x rate/100``, ``badge_number`` that counts up row by row.
When such a relation holds for (almost) every row, a row where it fails has exactly one of a few cells wrong, and
if only ONE cell can be changed to make every relation hold, that cell's right value is *derived*, not guessed.

Nothing here invents data: a repair is proposed only when it is unique, plausible for its column, and
verifiable against the table's own arithmetic. Anything ambiguous is flagged, never filled.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass

import numpy as np

TOL_ABS = 0.02
TOL_REL = 5e-5
MIN_ROWS = 20
MIN_SUPPORT = 0.9
SAMPLE_ROWS = 3000
MAX_COLUMNS = 12
PRIORITY = {"disc": 0, "pct_of": 1, "mul": 2, "add": 3, "ratio": 4}


def _tol(t):
    return TOL_ABS + TOL_REL * np.abs(t)


@dataclass(frozen=True)
class Relation:
    form: str  # disc | pct_of | mul | add | ratio
    target: str
    operands: tuple[str, ...]
    k: float = 0.0
    support: float = 1.0

    @property
    def cols(self) -> tuple[str, ...]:
        return (self.target, *self.operands)

    def describe(self) -> str:
        o = self.operands
        rhs = {
            "disc": f"{o[0]} x {o[1]} x (1 - {o[2]}/100)" if self.form == "disc" else "",
            "pct_of": f"{o[0]} x {o[-1]}/100",
            "mul": f"{o[0]} x {o[-1]}",
            "add": f"{o[0]} + {o[-1]}",
            "ratio": f"{o[0]} x {self.k:.4g}",
        }[self.form]
        return f"{self.target} = {rhs}"

    def forward(self, v: dict):
        o = [v[c] for c in self.operands]
        if self.form == "disc":
            return o[0] * o[1] * (1 - o[2] / 100.0)
        if self.form == "pct_of":
            return o[0] * o[1] / 100.0
        if self.form == "mul":
            return o[0] * o[1]
        if self.form == "add":
            return o[0] + o[1]
        return self.k * o[0]

    def solve(self, col: str, v: dict) -> float | None:
        """Value of ``col`` that makes the relation hold, given every other column in ``v``."""
        if col == self.target:
            return float(self.forward(v))
        t = v[self.target]
        o = {c: v[c] for c in self.operands if c != col}
        with np.errstate(all="ignore"):
            if self.form == "add":
                return float(t - next(iter(o.values())))
            if self.form == "ratio":
                return float(t / self.k) if self.k else None
            if self.form == "mul":
                other = next(iter(o.values()))
                return float(t / other) if other else None
            if self.form == "pct_of":
                other = next(iter(o.values()))
                if not other:
                    return None
                return float(t * 100.0 / other)
            # disc: operands (a, b, d)
            a, b, d = self.operands
            if col == d:
                ab = o[a] * o[b]
                return float(100.0 * (1 - t / ab)) if ab else None
            other = o[b] if col == a else o[a]
            f = other * (1 - o[d] / 100.0)
            return float(t / f) if f else None


# ----------------------------------------------------------------- discovery


def _pct_like(x: np.ndarray) -> bool:
    ok = x[~np.isnan(x)]
    return ok.size >= MIN_ROWS and bool(((ok >= 0) & (ok <= 100)).mean() >= 0.95)


def discover(frame: dict[str, np.ndarray]) -> list[Relation]:
    """``frame``: numeric column -> float array (NaN = unknown). Returns the non-redundant relations that hold."""
    cols = [c for c, a in frame.items() if np.isfinite(a).sum() >= MIN_ROWS]
    cols = sorted(cols, key=lambda c: -np.isfinite(frame[c]).sum())[:MAX_COLUMNS]
    if len(cols) < 3:
        return []
    n = len(next(iter(frame.values())))
    idx = np.arange(n) if n <= SAMPLE_ROWS else np.random.default_rng(0).choice(n, SAMPLE_ROWS, replace=False)
    f = {c: frame[c][idx] for c in cols}
    pct = {c for c in cols if _pct_like(f[c])}
    found: list[Relation] = []

    def support(lhs, t, mask, need):
        m = mask & np.isfinite(lhs) & np.isfinite(t)
        if m.sum() < need:
            return None
        s = float((np.abs(lhs[m] - t[m]) <= _tol(t[m])).mean())
        return s if s >= MIN_SUPPORT else None

    with np.errstate(all="ignore"):
        for t in cols:
            others = [c for c in cols if c != t]
            for a, b in itertools.combinations(others, 2):
                x, y, tv = f[a], f[b], f[t]
                s = support(x + y, tv, (x != 0) & (y != 0), MIN_ROWS)
                if s:
                    found.append(Relation("add", t, (a, b), support=s))
                s = support(x * y, tv, (x != 1) & (y != 1) & (x != 0) & (y != 0), MIN_ROWS)
                if s:
                    found.append(Relation("mul", t, (a, b), support=s))
                for d in (c for c in pct if c not in (a, b)):
                    s = support(x * y * (1 - f[d] / 100.0), tv, f[d] != 0, 8)
                    if s:
                        found.append(Relation("disc", t, (a, b, d), support=s))
            for a in others:
                for p in (c for c in pct if c not in (a, t)):
                    s = support(f[a] * f[p] / 100.0, f[t], f[p] != 0, 8)
                    if s:
                        found.append(Relation("pct_of", t, (a, p), support=s))
                ok = np.isfinite(f[a]) & np.isfinite(f[t]) & (f[a] != 0)
                if ok.sum() >= MIN_ROWS:
                    k = float(np.median(f[t][ok] / f[a][ok]))
                    if k and abs(k - 1) > 1e-9:
                        s = support(k * f[a], f[t], f[a] != 0, MIN_ROWS)
                        if s:
                            found.append(Relation("ratio", t, (a,), k=k, support=s))

    # one relation per set of columns, strongest form first; a ratio is redundant next to a percent-of relation
    found.sort(key=lambda r: (PRIORITY[r.form], -r.support, r.cols))
    chosen: list[Relation] = []
    seen_sets: set[frozenset] = set()
    for r in found:
        key = frozenset(r.cols)
        if key in seen_sets:
            continue
        if r.form == "ratio" and any(q.form == "pct_of" and q.target == r.target and r.operands[0] in q.operands
                                     for q in chosen):
            continue
        if r.form == "mul" and any(q.form == "disc" and q.target == r.target and set(r.operands) <= set(q.operands)
                                   for q in chosen):
            continue
        seen_sets.add(key)
        chosen.append(r)
    return chosen


# -------------------------------------------------------------------- repair


@dataclass
class Repair:
    row: int  # position in the arrays
    column: str
    value: float
    relation: Relation
    was_missing: bool


@dataclass
class Suspect:
    row: int
    columns: tuple[str, ...]
    relation: Relation


def _bounds(a: np.ndarray) -> tuple[float, float]:
    ok = a[np.isfinite(a)]
    if ok.size == 0:
        return -np.inf, np.inf
    q1, q3 = np.percentile(ok, [25, 75])
    iqr = q3 - q1
    inner = ok[(ok >= q1 - 3 * iqr) & (ok <= q3 + 3 * iqr)] if iqr > 0 else ok
    lo, hi = float(inner.min()), float(inner.max())
    pad = 0.05 * (hi - lo)
    return lo - pad, hi + pad


def decimals_of(strings: list[str], cap: int = 4) -> int:
    d = 0
    for s in strings:
        m = re.search(r"\.(\d+)\s*$", s.strip())
        if m:
            d = max(d, len(m.group(1)))
    return min(d, cap)


def repair(frame: dict[str, np.ndarray], relations: list[Relation], decimals: dict[str, int],
           nonneg: dict[str, bool], max_passes: int = 3) -> tuple[list[Repair], list[Suspect]]:
    """Per-row single-cell repairs. A cell is repaired only if exactly one cell can make every relation hold.

    Cells that are already impossible on their own (a percentage over 100, a negative where nothing is ever
    negative, a value far outside the column's range) are treated as *unknown*, so a row with one such cell
    plus one wrong cell can still be resolved: the wrong cell first, then the unknown one. A suspicious value
    that turns out to be consistent with its row is left alone.
    """
    if not relations:
        return [], []
    n = len(next(iter(frame.values())))
    cols = sorted({c for r in relations for c in r.cols})
    bounds = {c: _bounds(frame[c]) for c in cols}
    is_int = {c: decimals.get(c, 2) == 0 for c in cols}
    is_pct = {r.operands[-1] for r in relations if r.form in ("disc", "pct_of")}

    def out_of_domain(c: str, x: float) -> bool:
        if nonneg.get(c) and x < 0:
            return True
        if c in is_pct and not (0 <= x <= 100):
            return True
        lo, hi = bounds[c]
        return not (lo <= x <= hi)

    orig = {c: frame[c].copy() for c in cols}
    cur = {c: frame[c].copy() for c in cols}
    with np.errstate(invalid="ignore"):
        for c in cols:
            bad = np.isfinite(cur[c]) & np.array([out_of_domain(c, x) if np.isfinite(x) else False for x in cur[c]])
            cur[c][bad] = np.nan

    def plausible(c: str, x: float | None) -> bool:
        if x is None or not np.isfinite(x):
            return False
        if nonneg.get(c) and x < 0:
            return False
        if c in is_pct and not (0 <= x <= 100):
            return False
        lo, hi = bounds[c]
        if not (lo <= x <= hi):
            return False
        return not (is_int[c] and abs(x - round(x)) > 0.1)

    def rounded(c: str, x: float) -> float:
        return float(round(x, decimals.get(c, 2)))

    def reproduces(r: Relation, trial: dict) -> bool:
        """Does the relation hold to within the rounding precision of its target column?"""
        t = trial[r.target]
        with np.errstate(all="ignore"):
            return abs(r.forward(trial) - t) <= 0.5 * 10.0 ** -decimals.get(r.target, 2) * 1.01 + 1e-6 * abs(t)

    def discriminates(r: Relation, c: str, trial: dict) -> bool:
        """Is the repaired value the only one (at the column's own precision) that reproduces the target?

        When quantity x (1 - discount) is about 1, a whole range of unit prices gives the same subtotal to the
        cent; the arithmetic then cannot pick the right one, so it must not be asserted.
        """
        if c == r.target:
            return True
        step = 10.0 ** -decimals.get(c, 2)
        with np.errstate(all="ignore"):
            delta = abs(r.forward(dict(trial, **{c: trial[c] + step})) - r.forward(trial))
        return bool(delta >= 0.999 * 10.0 ** -decimals.get(r.target, 2))

    repairs: dict[tuple[int, str], Repair] = {}
    suspects: dict[int, Suspect] = {}
    for _ in range(max_passes):
        status = np.zeros((len(relations), n), dtype=np.int8)  # 0 ok, 1 violated, 2 incomplete
        with np.errstate(all="ignore"):
            for i, r in enumerate(relations):
                vals = {c: cur[c] for c in r.cols}
                known = np.all([np.isfinite(vals[c]) for c in r.cols], axis=0)
                holds = np.abs(r.forward(vals) - vals[r.target]) <= _tol(vals[r.target])
                status[i] = np.where(~known, 2, np.where(holds, 0, 1))
        found: list[Repair] = []
        restore: list[tuple[str, int]] = []
        suspects.clear()
        for row in np.where((status != 0).any(axis=0))[0][:50_000]:
            row = int(row)
            v = {c: float(cur[c][row]) for c in cols}
            viol = [i for i in range(len(relations)) if status[i, row] == 1]
            if viol:
                common = set(relations[viol[0]].cols)
                for i in viol[1:]:
                    common &= set(relations[i].cols)
                cands: list[tuple[str, float, Relation]] = []
                for c in sorted(common):
                    x = relations[viol[0]].solve(c, v)
                    if not plausible(c, x):
                        continue
                    x = rounded(c, x)
                    trial = dict(v, **{c: x})
                    checks = [r for r in relations if c in r.cols and all(np.isfinite(trial[k]) for k in r.cols)]
                    if (all(reproduces(r, trial) for r in checks) and abs(x - v[c]) > _tol(x)
                            and discriminates(relations[viol[0]], c, trial)):
                        cands.append((c, x, relations[viol[0]]))
                if len(cands) == 1:
                    c, x, rel = cands[0]
                    found.append(Repair(row, c, x, rel, not np.isfinite(orig[c][row])))
                else:
                    suspects[row] = Suspect(row, tuple(sorted(common)), relations[viol[0]])
                continue
            for c in cols:  # nothing violated: fill an unknown cell that the relations determine
                if np.isfinite(v[c]):
                    continue
                sols = []
                for r in relations:
                    if c in r.cols and all(np.isfinite(v[k]) for k in r.cols if k != c):
                        x = r.solve(c, v)
                        if plausible(c, x):
                            sols.append((rounded(c, x), r))
                if sols and all(abs(sx - sols[0][0]) <= _tol(sols[0][0]) for sx, _ in sols) and all(
                        reproduces(r, dict(v, **{c: sols[0][0]})) for _, r in sols) and any(
                        discriminates(r, c, dict(v, **{c: sols[0][0]})) for _, r in sols):
                    x0 = sols[0][0]
                    if np.isfinite(orig[c][row]) and abs(orig[c][row] - x0) <= _tol(x0):
                        restore.append((c, row))  # it only looked suspicious; the row agrees with it
                    else:
                        found.append(Repair(row, c, x0, sols[0][1], True))
        if not found and not restore:
            break
        for c, row in restore:
            cur[c][row] = orig[c][row]
        for rp in found:
            repairs[(rp.row, rp.column)] = rp
            cur[rp.column][rp.row] = rp.value
        if not found:
            break
    # a repaired row is no longer a suspect
    fixed_rows = {rp.row for rp in repairs.values()}
    return list(repairs.values()), [sp for r, sp in suspects.items() if r not in fixed_rows]


# ----------------------------------------------------------- sequential ids

_ID = re.compile(r"^(?P<prefix>.*?)(?P<num>\d+)$")


@dataclass
class SeqFix:
    pos: int  # position in the column
    column: str
    value: str | None  # repaired id, or None when only flaggable
    reason: str


def sequence_fixes(name: str, values: list[str], min_rows: int = 20) -> list[SeqFix]:
    """Repair ids that count up row by row (``BDG-5000``, ``BDG-5001`` ...) where one was overwritten by another's."""
    parsed = []
    for v in values:
        m = _ID.match(v.strip()) if v else None
        parsed.append((m.group("prefix"), m.group("num")) if m else None)
    ok = [p for p in parsed if p]
    if len(values) < min_rows or len(ok) < 0.9 * len(values):
        return []
    prefixes = {p[0] for p in ok}
    widths = {len(p[1]) for p in ok}
    if len(prefixes) != 1 or len(widths) != 1:
        return []
    prefix, width = next(iter(prefixes)), next(iter(widths))
    nums = [int(p[1]) if p else None for p in parsed]
    pairs = [(a, b) for a, b in zip(nums, nums[1:]) if a is not None and b is not None]
    if len(pairs) < min_rows or sum(b - a == 1 for a, b in pairs) / len(pairs) < 0.85:
        return []
    present = {x for x in nums if x is not None}
    counts: dict[int, int] = {}
    for x in nums:
        if x is not None:
            counts[x] = counts.get(x, 0) + 1
    fixes: list[SeqFix] = []
    for i, x in enumerate(nums):
        prev_ok = i > 0 and nums[i - 1] is not None
        nxt_ok = i + 1 < len(nums) and nums[i + 1] is not None
        if x is None:
            continue
        in_line = (prev_ok and x - nums[i - 1] == 1) or (nxt_ok and nums[i + 1] - x == 1)
        if in_line:
            continue
        e = None
        if prev_ok and nxt_ok and nums[i + 1] - nums[i - 1] == 2:
            e = nums[i - 1] + 1
        if e is not None and (e not in present or counts.get(e, 0) == 0):
            fixes.append(SeqFix(i, name, f"{prefix}{e:0{width}d}",
                                f"id breaks the row-by-row sequence; neighbours imply {prefix}{e:0{width}d}"))
        elif counts[x] > 1:
            fixes.append(SeqFix(i, name, None, "id breaks the row-by-row sequence and cannot be derived"))
    return fixes
