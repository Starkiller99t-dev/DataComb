import { useEffect, useState } from "react";
import { api } from "../api";
import { DataTable } from "../components/DataTable";
import type { DatasetDetail } from "../types";

const PAGE = 50;

export function DataTab({ ds, version }: { ds: DatasetDetail; version: number }) {
  const [view, setView] = useState<"clean" | "raw">("clean");
  const [page, setPage] = useState(0);
  const [data, setData] = useState<{ columns: string[]; rows: Record<string, string | number | null>[] } | null>(null);
  useEffect(() => { api.rows(ds.id, view, PAGE, page * PAGE).then(setData); }, [ds.id, view, page, version]);
  const cols = (data?.columns ?? []).filter((c) => c !== "_row_id");
  const label = (c: string) => ds.columns?.find((x) => x.name === c)?.label ?? c;
  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold">Your data</h2>
          <p className="text-[var(--color-muted)]">{view === "clean" ? "Original rows with accepted changes applied." : "Exactly as uploaded. This never changes."}</p>
        </div>
        <div className="flex gap-2" role="tablist" aria-label="Which version">
          {(["clean", "raw"] as const).map((v) => (
            <button key={v} role="tab" aria-selected={view === v} className={`btn btn-sm ${view === v ? "" : "btn-quiet"}`} onClick={() => { setView(v); setPage(0); }}>{v === "clean" ? "Cleaned" : "Original"}</button>
          ))}
        </div>
      </div>
      <div className="mt-3">
        {data && <DataTable columns={cols.map(label)} rows={data.rows.map((r) => cols.map((c) => r[c]))} maxHeight="32rem" />}
      </div>
      <div className="mt-3 flex items-center gap-3 text-sm">
        <button className="btn btn-quiet btn-sm" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
        <span className="tabular-nums">Rows {page * PAGE + 1} to {page * PAGE + (data?.rows.length ?? 0)}</span>
        <button className="btn btn-quiet btn-sm" disabled={(data?.rows.length ?? 0) < PAGE} onClick={() => setPage(page + 1)}>Next</button>
      </div>
    </div>
  );
}
