import type { KindSummary, Plan, Status } from "./types";

export function fmtNum(v: number | string | null | undefined): string {
  if (v === null || v === undefined) return "n/a";
  if (typeof v === "string") return v;
  if (!Number.isFinite(v)) return String(v);
  // same rule as the backend headline: whole numbers plain, >= 1 with two decimals, < 1 with three
  const digits = Number.isInteger(v) ? 0 : Math.abs(v) >= 1 ? 2 : 3;
  return v.toLocaleString("en-US", { maximumFractionDigits: digits });
}

export function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export const KIND_LABEL: Record<string, string> = {
  duplicate_row: "Duplicate records",
  missing_value: "Missing values (proposed fill)",
  missing_token: "Placeholder values",
  date_format: "Inconsistent dates",
  invalid_date: "Invalid dates",
  number_format: "Formatted numbers",
  invalid_number: "Invalid numbers",
  implausible_value: "Implausible values",
  category_variant: "Spelling variants",
  outlier: "Outliers",
  whitespace: "Stray whitespace",
  unit_conversion: "Values in another unit",
  sign_error: "Flipped signs",
  sentinel: "Placeholder codes",
  derived_value: "Recomputed from the table's own rules",
  inconsistent_value: "Rows that break the table's rules",
  key_conflict: "Conflicting ids",
  invalid_boolean: "Invalid true/false values",
};

/** Fractions of the ledger bar. Pure so it can be unit-tested. */
export function ledgerShares(t: Record<Status, number>): Record<Status, number> {
  const total = t.pending + t.accepted + t.rejected;
  if (total === 0) return { pending: 0, accepted: 0, rejected: 0 };
  return { pending: t.pending / total, accepted: t.accepted / total, rejected: t.rejected / total };
}

export function totalsOf(kinds: KindSummary[]): Record<Status, number> {
  return kinds.reduce((a, k) => ({ pending: a.pending + k.pending, accepted: a.accepted + k.accepted, rejected: a.rejected + k.rejected }),
    { pending: 0, accepted: 0, rejected: 0 });
}

export function confidenceWord(c: number): string {
  return c >= 0.9 ? "high" : c >= 0.7 ? "medium" : "low";
}

/** Returns a copy of the plan with the filters on `column` replaced (or removed when `value` is null). */
export function withFilter(plan: Plan, column: string, op: string, value: unknown): Plan {
  const rest = plan.filters.filter((f) => f.column !== column);
  return { ...plan, filters: value === null ? rest : [...rest, { column, op, value }] };
}

export function withDateRange(plan: Plan, column: string, start: string, end: string): Plan {
  const rest = plan.filters.filter((f) => f.column !== column);
  if (!start && !end) return { ...plan, filters: rest };
  return { ...plan, filters: [...rest, { column, op: "between", value: [start || "0000-01-01", end || "9999-12-31"] }] };
}

export function withCompare(plan: Plan, column: string, a: [string, string], b: [string, string]): Plan {
  const label = (r: [string, string]) => `${r[0]} to ${r[1]}`;
  return {
    ...plan,
    filters: plan.filters.filter((f) => f.column !== column),
    compare: { column, periods: [{ label: label(a), start: a[0], end: a[1] }, { label: label(b), start: b[0], end: b[1] }] },
  };
}
