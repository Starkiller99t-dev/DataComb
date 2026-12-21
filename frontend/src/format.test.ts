import { describe, expect, it } from "vitest";
import { confidenceWord, fmtBytes, fmtNum, ledgerShares, withCompare, withDateRange, withFilter } from "./format";
import type { Plan } from "./types";

const plan: Plan = {
  metric: { agg: "sum", column: "revenue" }, group_by: [], order: "auto", limit: null, compare: null,
  filters: [{ column: "region", op: "eq", value: "North" }],
};

describe("format", () => {
  it("formats numbers", () => {
    expect(fmtNum(1234567)).toBe("1,234,567");
    expect(fmtNum(12.3456)).toBe("12.35");
    expect(fmtNum(0.12345)).toBe("0.123");
    expect(fmtNum(null)).toBe("n/a");
  });
  it("formats bytes", () => {
    expect(fmtBytes(512)).toBe("512 B");
    expect(fmtBytes(2048)).toBe("2.0 KB");
    expect(fmtBytes(5 * 1024 * 1024)).toBe("5.0 MB");
  });
  it("computes ledger shares that sum to 1", () => {
    const s = ledgerShares({ pending: 2, accepted: 1, rejected: 1 });
    expect(s.pending + s.accepted + s.rejected).toBeCloseTo(1);
    expect(s.pending).toBe(0.5);
    expect(ledgerShares({ pending: 0, accepted: 0, rejected: 0 })).toEqual({ pending: 0, accepted: 0, rejected: 0 });
  });
  it("words confidence", () => {
    expect([0.95, 0.8, 0.5].map(confidenceWord)).toEqual(["high", "medium", "low"]);
  });
});

describe("plan editing", () => {
  it("replaces a filter on the same column and never mutates the original", () => {
    const next = withFilter(plan, "region", "in", ["North", "South"]);
    expect(next.filters).toEqual([{ column: "region", op: "in", value: ["North", "South"] }]);
    expect(plan.filters[0].value).toBe("North");
    expect(withFilter(plan, "region", "eq", null).filters).toEqual([]);
  });
  it("sets and clears a date range", () => {
    const next = withDateRange(plan, "order_date", "2024-01-01", "2024-03-31");
    expect(next.filters.at(-1)).toEqual({ column: "order_date", op: "between", value: ["2024-01-01", "2024-03-31"] });
    expect(withDateRange(next, "order_date", "", "").filters).toHaveLength(1);
  });
  it("builds a two-period comparison", () => {
    const next = withCompare(plan, "order_date", ["2023-01-01", "2023-12-31"], ["2024-01-01", "2024-12-31"]);
    expect(next.compare?.periods).toHaveLength(2);
    expect(next.compare?.periods[0].label).toBe("2023-01-01 to 2023-12-31");
  });
});
