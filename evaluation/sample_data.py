"""Deterministic messy-sales generator with a known ground truth.

``build_sample(n, seed)`` returns:

* ``messy``  – string DataFrame as it would arrive in a CSV (what we ingest)
* ``truth``  – the typed frame we expect in the analysis table once duplicates and *formatting*
               fixes are accepted (dates->ISO, "$1,200"->1200, spelling variants->canonical).
               Missing values, invalid entries and outliers are deliberately NOT repaired in the
               truth, because the evaluation only accepts the formatting kinds.
* ``injected`` – how many issues of each kind were injected (to measure detection recall).

Run directly to write evaluation/data/*.csv.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

REGIONS = ["North", "South", "East", "West"]
PRODUCTS = {"Widget": 19.99, "Gadget": 49.50, "Gizmo": 9.75, "Doohickey": 99.00}
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

REGION_VARIANTS = ["north", "NORTH", "south", "SOUTH", " East", "west ", "WEST"]
REGION_TYPOS = ["Nort", "Sout", "Eastt", "Wesst", "Nroth"]  # last one is a transposition (hard)
PRODUCT_VARIANTS = ["widget", "GADGET", "Gizmo ", "doohickey", "WIDGET"]
PRODUCT_TYPOS = ["Widgett", "Gadgt", "Gizzmo", "Doohickeyy", "Gdaget"]  # last one is a transposition


def _fmt_date(d: date, rng: np.random.Generator) -> str:
    style = int(rng.integers(0, 3))
    if style == 0:
        return d.strftime("%m/%d/%Y")
    if style == 1:
        return f"{MONTHS[d.month - 1]} {d.day}, {d.year}"
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


def build_sample(n: int = 600, seed: int = 7):
    rng = np.random.default_rng(seed)
    start = date(2023, 1, 1)
    order = [start + timedelta(days=int(x)) for x in rng.integers(0, 730, n)]
    ship = [o + timedelta(days=int(x)) for o, x in zip(order, rng.integers(1, 8, n))]
    products = rng.choice(list(PRODUCTS), n)
    qty = rng.integers(1, 21, n)
    price = np.array([PRODUCTS[p] for p in products])
    truth = pd.DataFrame({
        "order_id": 1001 + np.arange(n),
        "order_date": [d.isoformat() for d in order],
        "ship_date": [d.isoformat() for d in ship],
        "customer_id": [f"C{int(x):03d}" for x in rng.integers(1, max(2, n // 5), n)],
        "region": rng.choice(REGIONS, n, p=[0.3, 0.25, 0.25, 0.2]),
        "product": products,
        "quantity": qty.astype(float),
        "unit_price": price,
        "revenue": np.round(qty * price, 2),
    })
    messy = truth.astype(str).copy()
    messy["quantity"] = [str(int(q)) for q in qty]
    messy["unit_price"] = [f"{p:.2f}" for p in price]
    messy["revenue"] = [f"{r:.2f}" for r in truth["revenue"]]

    perm = list(rng.permutation(n))

    def take(k: int) -> list[int]:
        out, perm[:] = perm[:k], perm[k:]
        return out

    k = lambda frac: max(1, int(n * frac))  # noqa: E731
    injected: dict[str, int] = {}

    # missing values (truth stays missing)
    for i in take(k(0.02)):
        messy.at[i, "region"], truth.at[i, "region"] = "", None
    for i in take(k(0.017)):
        messy.at[i, "quantity"], truth.at[i, "quantity"] = "", np.nan
    for i in take(k(0.008)):
        messy.at[i, "revenue"], truth.at[i, "revenue"] = "N/A", np.nan
    injected["missing_cells"] = k(0.02) + k(0.017) + k(0.008)

    # invalid numbers (truth: NaN, since we never accept those fixes in the evaluation)
    words = ["five", "ten", "twelve"]
    for j, i in enumerate(take(3)):
        messy.at[i, "quantity"], truth.at[i, "quantity"] = words[j], np.nan
    injected["invalid_number"] = 3

    # outliers (truth keeps the erroneous value; they are flagged, not repaired)
    for j, i in enumerate(take(4)):
        messy.at[i, "quantity"], truth.at[i, "quantity"] = str(900 + 50 * j), float(900 + 50 * j)
    injected["outlier"] = 4

    # category variants: case/whitespace and typos
    cat = 0
    for col, canon_variants, typos in (("region", REGION_VARIANTS, REGION_TYPOS),
                                       ("product", PRODUCT_VARIANTS, PRODUCT_TYPOS)):
        for i in take(k(0.04)):
            messy.at[i, col] = str(rng.choice(canon_variants))
            cat += 1
        for i in take(len(typos) * 2):
            messy.at[i, col] = typos[(i // 1) % len(typos)]
            cat += 1
    injected["category_variant"] = cat

    # date formats and formatted numbers
    for col, frac in (("order_date", 0.35), ("ship_date", 0.30)):
        idx = take(k(frac))
        for i in idx:
            messy.at[i, col] = _fmt_date(date.fromisoformat(truth.at[i, col]), rng)
        injected[f"date_format_{col}"] = len(idx)
    injected["date_format"] = injected["date_format_order_date"] + injected["date_format_ship_date"]
    fmt_rows = [i for i in take(k(0.08)) if messy.at[i, "revenue"] not in ("N/A", "")]
    for i in fmt_rows:
        messy.at[i, "revenue"] = f"${float(messy.at[i, 'revenue']):,.2f}"
    injected["number_format"] = len(fmt_rows)

    # duplicates, always inserted AFTER their original so the original is the one kept
    base = messy.copy()
    dup_src = sorted(rng.choice(n, size=k(0.05), replace=False).tolist())
    variant_src = set(dup_src[: max(1, len(dup_src) // 6)])
    inserts: list[tuple[int, pd.Series]] = []
    for src in dup_src:
        row = base.loc[src].copy()
        if src in variant_src:
            col = "region" if row["region"] else "product"
            row[col] = row[col].upper() + " "
        pos = int(rng.integers(src + 1, n + 1))
        inserts.append((pos, row))
    out_rows: list[pd.Series] = []
    by_pos: dict[int, list[pd.Series]] = {}
    for pos, row in inserts:
        by_pos.setdefault(pos, []).append(row)
    for i in range(n + 1):
        out_rows.extend(by_pos.get(i, []))
        if i < n:
            out_rows.append(base.loc[i])
    messy_out = pd.DataFrame(out_rows).reset_index(drop=True)
    injected["duplicate_row"] = len(dup_src)

    messy_out.columns = [c.replace("_", " ").title() for c in messy_out.columns]
    truth["quantity"] = pd.to_numeric(truth["quantity"])
    truth["revenue"] = pd.to_numeric(truth["revenue"])
    return messy_out, truth, injected


def write_samples(out_dir: Path, n: int = 600, seed: int = 7) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    messy, truth, _ = build_sample(n, seed)
    a, b = out_dir / "sample_sales_messy.csv", out_dir / "sample_sales_truth.csv"
    messy.to_csv(a, index=False)
    truth.to_csv(b, index=False)
    return a, b


if __name__ == "__main__":
    a, b = write_samples(Path(__file__).parent / "data")
    print(f"wrote {a} and {b}")
