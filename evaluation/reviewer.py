"""A human-like reviewer for the cleaning ledger.

It decides accept / reject for each proposed change using ONLY what the review screen shows a person:
the change itself (kind, column, old value, proposed value, confidence, reason), how many other changes
share the same column and old value (the group count in the Cleaning tab), and the column profile from the
Overview. It never sees the clean reference or the answer key, which is what makes the benchmark honest.

The policy is deliberately simple and written the way a careful analyst would work:

* accept fixes that are mechanical and unambiguous (exact duplicates, case/whitespace, date and number formats,
  unit conversions, recomputed values that satisfy the table's own arithmetic);
* reject fixes that would invent data (a median or a placeholder standing in for a value nobody knows);
* reject "missing" flags when the same token fills a large share of a categorical column, because then it is
  a real code (for example ``NA`` for North America), not a gap.

Nothing here adds artificial mistakes; any wrong decision comes from the policy's own judgement.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

ACCEPT, REJECT, LEAVE = "accepted", "rejected", "pending"

# Share of the dataset above which a repeated "missing" token is treated as a real category code.
FREQUENT_TOKEN_SHARE = 0.05


@dataclass
class Context:
    n_rows: int
    column_types: dict[str, str]
    group_sizes: Counter  # (column, old_value) -> how many changes share it


def build_context(n_rows: int, column_types: dict[str, str], changes: list[dict]) -> Context:
    groups = Counter((c["column"], (c["old_value"] or "").strip()) for c in changes if c["kind"] == "missing_value")
    return Context(n_rows, column_types, groups)


def review(change: dict, ctx: Context) -> tuple[str, str]:
    """Return (decision, reason). The reason is what a reviewer would write in the note field."""
    kind, conf, new = change["kind"], float(change["confidence"]), change["new_value"]
    has_fix = new is not None and new != ""

    if kind == "duplicate_row":
        return ACCEPT, "exact duplicate of an earlier row"

    if kind == "whitespace":
        return ACCEPT, "stray whitespace"

    if kind == "category_variant":
        return (ACCEPT, "same category, different spelling") if conf >= 0.7 else (REJECT, "match not convincing enough")

    if kind in ("date_format", "number_format", "unit_conversion"):
        return (ACCEPT, "unambiguous format fix") if conf >= 0.8 else (REJECT, "ambiguous reading, leave as uploaded")

    if kind == "missing_value":
        token = (change["old_value"] or "").strip()
        share = ctx.group_sizes[(change["column"], token)] / max(ctx.n_rows, 1)
        if token and share >= FREQUENT_TOKEN_SHARE:
            return REJECT, f"'{token}' fills {share:.0%} of the column: a real code, not a gap"
        if ctx.column_types.get(change["column"]) == "numeric":
            return REJECT, "a median would invent a measurement"
        return ACCEPT, "label the gap explicitly instead of leaving it blank"

    if kind in ("derived_value", "sign_error", "number_words"):
        return (ACCEPT, "fix follows from the data itself") if conf >= 0.6 else (REJECT, "not sure enough")

    if kind in ("invalid_number", "invalid_date", "invalid_boolean", "sentinel"):
        # Nothing trustworthy to put in its place: blank it so it cannot poison totals, keep it traceable.
        return ACCEPT, "not a valid value and no safe replacement"

    if kind == "outlier":
        # Extreme but possibly real. Only the unmistakable placeholders (-999, 9999) are removed.
        try:
            v = float(change["old_value"])
        except (TypeError, ValueError):
            return REJECT, "keep"
        if v in (-999.0, 999.0, 9999.0, -9999.0, 99999.0):
            return ACCEPT, "placeholder, not a measurement"
        return REJECT, "extreme but could be real; needs the source"

    if kind == "implausible_value":
        return (ACCEPT, "cannot be negative / out of range") if not has_fix or conf >= 0.6 else (REJECT, "")

    if kind in ("key_conflict", "inconsistent_value"):
        return LEAVE, "the table contradicts itself and nothing says which cell is wrong: needs the source"

    return LEAVE, "no policy for this kind: leave for a human"
