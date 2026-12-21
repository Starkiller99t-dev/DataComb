"""Repairs that come from the table's own arithmetic, id sequence and units, plus their safeguards."""

import numpy as np
import pandas as pd

from backend.config import Settings
from backend.processing.detectors import analyze
from backend.processing.values import convert_unit, real_tokens, split_unit

S = Settings(env="test", database_url="sqlite://", secret_key="x")


def orders(n: int = 200, seed: int = 1) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    qty = rng.integers(1, 51, n)
    price = np.round(rng.uniform(5, 500, n), 2)
    disc = rng.choice([0, 5, 10, 15], n)
    sub = np.round(qty * price * (1 - disc / 100), 2)
    tax = np.round(sub * 0.1, 2)
    df = pd.DataFrame({
        "order_ref": [f"ORD-{1000 + i}" for i in range(n)],
        "quantity": qty.astype(str),
        "unit_price": [f"{p:.2f}" for p in price],
        "discount_pct": disc.astype(str),
        "subtotal": [f"{x:.2f}" for x in sub],
        "tax": [f"{x:.2f}" for x in tax],
        "total": [f"{a + b:.2f}" for a, b in zip(sub, tax)],
    })
    return df


def by_cell(changes):
    return {(c.row_id, c.column): c for c in changes if c.action == "replace"}


def test_clean_table_gets_no_derived_proposals():
    a = analyze(orders(), S)
    assert not [c for c in a.changes if c.kind in ("derived_value", "inconsistent_value", "sign_error")]


def test_wrong_total_is_recomputed_from_its_own_row():
    df = orders()
    true_total = df.at[7, "total"]
    df.at[7, "total"] = f"{float(true_total) + 50:.2f}"
    cell = by_cell(analyze(df, S).changes)[(7, "total")]
    assert cell.kind == "derived_value" and float(cell.new_value) == float(true_total)
    assert "total = " in cell.reason


def test_outlier_quantity_is_derived_not_just_flagged():
    df = orders()
    true_qty = df.at[11, "quantity"]
    df.at[11, "quantity"] = "9999"
    cell = by_cell(analyze(df, S).changes)[(11, "quantity")]
    assert cell.kind == "derived_value" and cell.new_value == true_qty


def test_two_bad_cells_in_one_row_are_resolved_in_order():
    df = orders()
    row = 20
    true_sub, true_disc = df.at[row, "subtotal"], df.at[row, "discount_pct"]
    df.at[row, "discount_pct"] = "150"
    df.at[row, "subtotal"] = f"{float(true_sub) + 100:.2f}"
    ch = by_cell(analyze(df, S).changes)
    assert float(ch[(row, "subtotal")].new_value) == float(true_sub)
    assert float(ch[(row, "discount_pct")].new_value) == float(true_disc)


def test_missing_cell_is_filled_from_the_relation():
    df = orders()
    true_price = df.at[30, "unit_price"]
    df.at[30, "unit_price"] = ""
    cell = by_cell(analyze(df, S).changes)[(30, "unit_price")]
    assert cell.kind == "derived_value" and float(cell.new_value) == float(true_price)


def test_ambiguous_row_is_never_guessed():
    df = orders()
    # two cells wrong at once (quantity and subtotal): no single cell makes the row consistent
    df.at[40, "quantity"] = str(int(df.at[40, "quantity"]) + 3)
    df.at[40, "subtotal"] = f"{float(df.at[40, 'subtotal']) + 100:.2f}"
    ch = by_cell(analyze(df, S).changes)
    assert not any(k[0] == 40 and c.kind == "derived_value" for k, c in ch.items())
    assert any(k[0] == 40 and c.kind == "inconsistent_value" for k, c in ch.items())


def test_arithmetic_cannot_pick_a_price_when_many_prices_give_the_same_subtotal():
    df = orders()
    # one unit with a 15% discount: prices 49.99, 50.00 and 50.01 all round to a 42.5x subtotal
    df.loc[60, ["quantity", "discount_pct", "unit_price", "subtotal", "tax", "total"]] = [
        "1", "15", "50.00", "42.50", "4.25", "46.75"]
    df.at[60, "unit_price"] = ""
    cell = by_cell(analyze(df, S).changes).get((60, "unit_price"))
    assert cell is None or cell.kind != "derived_value"


def test_valid_but_extreme_value_that_agrees_with_its_row_is_left_alone():
    df = orders()
    # A genuine big order: every column of the row is consistent with the huge quantity.
    q, p = 900, 120.0
    sub = round(q * p, 2)
    tax = round(sub * 0.1, 2)
    df.loc[50, ["quantity", "unit_price", "discount_pct", "subtotal", "tax", "total"]] = [
        str(q), f"{p:.2f}", "0", f"{sub:.2f}", f"{tax:.2f}", f"{sub + tax:.2f}"]
    ch = by_cell(analyze(df, S).changes)
    assert not any(c.kind == "derived_value" and k[0] == 50 for k, c in ch.items())


def test_lbs_are_converted_in_a_kg_column():
    df = pd.DataFrame({"shipment_id": [f"S{i}" for i in range(40)],
                       "weight_kg": [f"{10 + i}.5" for i in range(40)]})
    df.at[3, "weight_kg"] = "80.8 lbs"
    c = by_cell(analyze(df, S).changes)[(3, "weight_kg")]
    assert c.kind == "unit_conversion" and c.new_value == "36.65"


def test_unknown_or_incompatible_unit_is_flagged_not_converted():
    df = pd.DataFrame({"shipment_id": [f"S{i}" for i in range(40)],
                       "weight_kg": [f"{10 + i}.5" for i in range(40)]})
    df.at[3, "weight_kg"] = "12 km"
    df.at[4, "weight_kg"] = "twelve"
    ch = by_cell(analyze(df, S).changes)
    assert ch[(3, "weight_kg")].kind == "invalid_number" and ch[(3, "weight_kg")].new_value is None
    assert ch[(4, "weight_kg")].kind == "invalid_number" and ch[(4, "weight_kg")].new_value is None  # no word->number guessing


def test_unit_helpers():
    assert split_unit("5 kg") == (5.0, "kg") and split_unit("abc") is None
    assert round(convert_unit(212, "f", "c"), 6) == 100.0
    assert convert_unit(5, "kg", "km") is None


def lead_times(n=100):
    return pd.DataFrame({"sku": [f"K{i}" for i in range(n)], "lead_time_days": [str(5 + (i % 4) * 5) for i in range(n)]})


def test_sign_flip_in_a_never_negative_column_is_proposed_back():
    df = lead_times()
    df.at[10, "lead_time_days"] = "-15"
    c = by_cell(analyze(df, S).changes)[(10, "lead_time_days")]
    assert c.kind == "sign_error" and c.new_value == "15"


def test_repeated_minus_one_is_a_placeholder_not_a_sign_flip():
    df = lead_times()
    for r in (3, 9, 15, 21):
        df.at[r, "lead_time_days"] = "-1"
    ch = by_cell(analyze(df, S).changes)
    assert all(ch[(r, "lead_time_days")].kind == "sentinel" and ch[(r, "lead_time_days")].new_value is None
               for r in (3, 9, 15, 21))


def test_negative_in_a_signed_column_is_untouched():
    df = pd.DataFrame({"id": [f"R{i}" for i in range(60)], "profit": [str((-1) ** i * (i + 5)) for i in range(60)]})
    assert not [c for c in analyze(df, S).changes if c.kind in ("sign_error", "implausible_value")]


def test_common_code_that_looks_like_a_gap_is_a_real_value():
    regions = ["NA"] * 30 + ["EMEA"] * 40 + ["APAC"] * 30
    df = pd.DataFrame({"inv": [f"I{i}" for i in range(100)], "region": regions})
    a = analyze(df, S)
    assert not [c for c in a.changes if c.column == "region"]
    assert real_tokens(regions) == {"na"}
    assert next(p for p in a.columns if p["name"] == "region")["missing"] == 0


def test_rare_na_is_still_a_gap():
    regions = ["EMEA"] * 50 + ["APAC"] * 49 + ["N/A"]
    df = pd.DataFrame({"inv": [f"I{i}" for i in range(100)], "region": regions})
    assert any(c.column == "region" for c in analyze(df, S).changes)


def test_overwritten_sequential_id_is_repaired_from_its_neighbours():
    df = pd.DataFrame({"badge_number": [f"BDG-{5000 + i}" for i in range(80)], "x": [str(i) for i in range(80)]})
    df.at[30, "badge_number"] = "BDG-5055"
    c = by_cell(analyze(df, S).changes)[(30, "badge_number")]
    assert c.kind == "derived_value" and c.new_value == "BDG-5030"


def test_unrepairable_id_conflict_is_flagged_for_a_human():
    df = pd.DataFrame({"badge_number": [f"BDG-{5000 + i}" for i in range(80)], "x": [str(i) for i in range(80)]})
    df.at[30, "badge_number"] = "BDG-5031"
    df.at[31, "badge_number"] = "BDG-5031"
    ch = by_cell(analyze(df, S).changes)
    assert ch[(30, "badge_number")].kind in ("derived_value", "key_conflict")
    assert not any(c.kind == "derived_value" and c.new_value == "BDG-5031" for c in ch.values())


def test_invalid_entries_in_a_true_false_column_are_flagged():
    flags = ["True", "False"] * 30
    df = pd.DataFrame({"id": [f"R{i}" for i in range(60)], "is_paid": flags})
    df.at[5, "is_paid"] = "pending"
    c = by_cell(analyze(df, S).changes)[(5, "is_paid")]
    assert c.kind == "invalid_boolean" and c.new_value is None
