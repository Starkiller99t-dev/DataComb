import Plotly from "plotly.js-basic-dist-min";
import { useEffect, useRef, useState } from "react";
import { fmtNum } from "../format";
import type { ChartSpec } from "../types";
import { DataTable } from "./DataTable";

// Validated categorical slots, used in fixed order (never cycled).
const SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"];
const INK = "#16202b", MUTED = "#55616d", GRID = "#e6ebe7";
export const MAX_SERIES = SERIES.length;

export function Chart({ spec, columns, rows }: { spec: ChartSpec; columns: string[]; rows: (string | number | null)[][] }) {
  const ref = useRef<HTMLDivElement>(null);
  const [view, setView] = useState<"chart" | "table">("chart");
  const tooMany = (spec.series?.length ?? 0) > MAX_SERIES;

  useEffect(() => {
    const el = ref.current;
    if (!el || view !== "chart" || !spec.series || tooMany || (spec.type !== "bar" && spec.type !== "line")) return;
    const single = spec.series.length === 1;
    const manyPoints = (spec.x?.length ?? 0) > 24;
    const data = spec.series.map((s, i) => ({
      type: spec.type === "bar" ? "bar" : "scatter",
      mode: spec.type === "line" ? (manyPoints ? "lines" : "lines+markers") : undefined,
      name: s.name, x: spec.x, y: s.y,
      marker: spec.type === "bar" ? { color: SERIES[i], line: { color: "#fff", width: 2 } } : { color: SERIES[i], size: 8, line: { color: "#fff", width: 2 } },
      line: { color: SERIES[i], width: 2 },
      hovertemplate: `%{x}<br>${s.name}: %{y:,.2f}<extra></extra>`,
    }));
    const layout = {
      margin: { l: 64, r: 16, t: 8, b: 56 }, height: 340, bargap: 0.5,
      paper_bgcolor: "#fff", plot_bgcolor: "#fff", font: { family: "Hanken Grotesk Variable, system-ui, sans-serif", color: INK, size: 12 },
      showlegend: !single, legend: { orientation: "h", y: -0.25 },
      xaxis: { title: { text: spec.x_title, font: { color: MUTED } }, automargin: true, linecolor: GRID, tickcolor: GRID, type: "category" },
      yaxis: { title: { text: spec.y_title, font: { color: MUTED } }, gridcolor: GRID, zeroline: false, rangemode: "tozero", tickformat: ",~s" },
      barmode: "group",
    };
    void Plotly.react(el, data, layout, { displayModeBar: false, responsive: true });
    return () => { Plotly.purge(el); };
  }, [spec, view, tooMany]);

  if (spec.type === "empty") return <p className="text-[var(--color-muted)]">Nothing matched, so there is nothing to chart. Try removing a filter.</p>;
  if (spec.type === "kpi") {
    return (
      <div className="py-2" data-testid="kpi">
        <div className="font-display text-5xl font-semibold tabular-nums">{fmtNum(spec.value)}</div>
        <div className="text-[var(--color-muted)]">{spec.label}</div>
      </div>
    );
  }
  const summary = `${spec.type === "bar" ? "Bar" : "Line"} chart of ${spec.y_title ?? "values"} by ${spec.x_title ?? "category"}, ${spec.x?.length ?? 0} points.`;
  return (
    <div>
      <div className="mb-2 flex gap-2" role="tablist" aria-label="Result view">
        {(["chart", "table"] as const).map((v) => (
          <button key={v} role="tab" aria-selected={view === v} className={`btn btn-sm ${view === v ? "" : "btn-quiet"}`} onClick={() => setView(v)}>
            {v === "chart" ? "Chart" : "Table"}
          </button>
        ))}
      </div>
      {tooMany && view === "chart" ? (
        <p className="rule-t pt-2 text-[var(--color-muted)]">There are too many groups to chart clearly. Narrow the question with a filter, or use the table.</p>
      ) : view === "chart" ? (
        <div ref={ref} role="img" aria-label={summary} data-testid="chart" />
      ) : (
        <DataTable columns={columns} rows={rows} />
      )}
    </div>
  );
}
