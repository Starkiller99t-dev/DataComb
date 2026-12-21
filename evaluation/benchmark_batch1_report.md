# Benchmark batch 1 (10 messy/clean file pairs, 474 injected defects)

Run: `python -m evaluation.benchmark_batch <folder> [--ext csv|xlsx]`. The corrupted file goes through the real API, a blind
reviewer (`evaluation/reviewer.py`, sees only the review screen, never the clean file or the answer key) accepts or rejects
each proposal, and the exported clean data is compared cell by cell with the clean reference. Per the zip's own catalog the
`a` files are the clean reference and `b` the corrupted ones.

## Result

| Run | Cell accuracy | Cells fixed | Made worse | Defects fixed |
|---|---|---|---|---|
| Do nothing | 99.277% | 0 | 0 | 0 / 474 |
| v0, blind, program as first built | 99.565% | 74 | 0 | 102 / 474 (21.5%) |
| v3, after general repairs | **99.804%** (CSV and XLSX identical) | 279 | 0 | 306 / 474 (64.6%) |

Target was 99.8%. **Met on this batch, by 4 cells** (85,577 of 85,745; 99.8% is 85,574).

## Read this before trusting the number

- v3 was tuned after reading v0's failures on this same batch. The general mechanisms (unit conversion, sign errors, arithmetic
  and id-sequence repair, real-code guard) are not batch-specific, but the 99.804% is not a held-out result. A second, unseen batch is the real test.
- Cell accuracy flatters: 99.3% of cells were already right. Defects fixed (64.6%) is the honest rate.
- The remaining 168 wrong cells are mostly values the corruption destroyed (blanks, sentinels, an unrelated valid value, a
  foreign key replaced by another). No rule can recover them; the program flags them and, by design, does not guess.
  Notably `twelve` standing in for 2499 is **not** converted to 12: that would put a wrong number in the data.
- Test 3 (clean negative control): 0 flags, 100%.


Input: corrupted `b` files (`.csv`) run through the real API. Reference: clean `a` files. The reviewer never sees the reference or the answer key.

**Cell accuracy: 99.804%** (85,577 of 85,745 cells match the clean reference). Do-nothing baseline: 99.277%. Target: 99.8%.

- Cells fixed: **279**, cells made worse: **0**, still wrong: **168**, extra rows left: 0, missing rows: 0

- Injected defects fixed in the cleaned data: **306 of 474 (64.6%)**; flagged by the program: 433 of 474 (91.4%)

| Test | Rows | Flags | Wrong before | Wrong after | Fixed | Made worse | Cell accuracy |
|---|---|---|---|---|---|---|---|
| 1 | 45 | 11 | 12 | 11 | 1 | 0 | 97.56% |
| 2 | 240 | 19 | 56 | 4 | 8 | 0 | 99.85% |
| 3 | 60 | 0 | 0 | 0 | 0 | 0 | 100.00% |
| 4 | 1450 | 49 | 49 | 24 | 25 | 0 | 99.83% |
| 5 | 380 | 46 | 46 | 2 | 44 | 0 | 99.95% |
| 6 | 85 | 8 | 14 | 14 | 0 | 0 | 98.35% |
| 7 | 2800 | 70 | 70 | 20 | 50 | 0 | 99.94% |
| 8 | 520 | 29 | 29 | 15 | 14 | 0 | 99.71% |
| 9 | 35 | 5 | 5 | 5 | 0 | 0 | 98.70% |
| 10 | 1800 | 210 | 340 | 73 | 137 | 0 | 99.69% |

## By defect type (v3)

| Defect | Count | Flagged | Fixed |
|---|---|---|---|
| inconsistent_units_formatting | 65 | 65 | 65 |
| broken_calculation | 48 | 48 | 47 |
| missing_value | 39 | 39 | 0 |
| mixed_data_type | 30 | 30 | 17 |
| inconsistent_category | 25 | 22 | 21 |
| invalid_boolean | 24 | 24 | 0 |
| outlier_suspicious | 23 | 23 | 12 |
| outlier_definitively_invalid | 23 | 23 | 12 |
| duplicate_business_key | 22 | 7 | 22 |
| inconsistent_date_format | 21 | 21 | 21 |
| referential_integrity_violation | 21 | 0 | 0 |
| inconsistent_total | 18 | 18 | 18 |
| negative_impossible_duration | 16 | 16 | 15 |
| negative_impossible_quantity | 15 | 15 | 15 |
| numeric_sentinel | 15 | 15 | 3 |
| blank_string | 14 | 14 | 0 |
| duplicate_row | 14 | 14 | 14 |
| invalid_date | 13 | 13 | 0 |
| negative_impossible_price | 10 | 10 | 10 |
| invalid_percentage | 10 | 10 | 9 |
| extra_whitespace | 4 | 4 | 4 |
| inconsistent_capitalization | 2 | 2 | 1 |
| inconsistent_category_spelling | 2 | 0 | 0 |
