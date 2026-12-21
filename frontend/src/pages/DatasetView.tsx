import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { LedgerBar } from "../components/LedgerBar";
import { fmtBytes } from "../format";
import { Analyst } from "../tabs/Analyst";
import { Cleaning } from "../tabs/Cleaning";
import { DataTab } from "../tabs/DataTab";
import { Overview } from "../tabs/Overview";
import { Reports } from "../tabs/Reports";
import type { DatasetDetail, Summary } from "../types";

type Tab = "overview" | "cleaning" | "data" | "analyst" | "reports";
const TABS: [Tab, string][] = [["overview", "Overview"], ["cleaning", "Cleaning"], ["data", "Data"], ["analyst", "Analyst"], ["reports", "Reports"]];

export function DatasetView({ id, onChanged, onDeleted }: { id: string; onChanged: () => void; onDeleted: () => void }) {
  const [ds, setDs] = useState<DatasetDetail | null>(null);
  const [tab, setTab] = useState<Tab>("overview");
  const [dirty, setDirty] = useState(false);
  const [version, setVersion] = useState(0);
  const [saved, setSaved] = useState(0);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try { setDs(await api.dataset(id)); setError(null); } catch (e) { setError((e as Error).message); }
  }, [id]);
  useEffect(() => { setDs(null); setTab("overview"); setDirty(false); void load(); }, [id, load]);
  useEffect(() => {  // poll while the background job runs
    if (ds?.status !== "processing") return;
    const t = setInterval(() => { void load().then(onChanged); }, 1000);
    return () => clearInterval(t);
  }, [ds?.status, load, onChanged]);

  useEffect(() => {  // a small file can finish before the first fetch, so the sidebar never saw it "processing"
    if (ds?.status === "ready" || ds?.status === "failed") onChanged();
  }, [ds?.status, onChanged]);

  const switchTab = (t: Tab) => {
    setTab(t);
    if (dirty && t !== "cleaning") { setDirty(false); void load(); }  // decisions changed what the analyst/data see
  };
  const onSummary = (s: Summary) => { setDs((d) => (d ? { ...d, summary: s } : d)); setDirty(true); setVersion((v) => v + 1); };

  if (error) return <p role="alert" className="text-[var(--color-rejected)]">{error}</p>;
  if (!ds) return <p>Loading...</p>;

  if (ds.status === "processing") {
    return <div role="status"><h1 className="text-2xl font-bold">{ds.name}</h1><p className="mt-2">Reading your file and looking for problems. This page updates when it is ready.</p></div>;
  }
  if (ds.status === "failed") {
    return (
      <div>
        <h1 className="text-2xl font-bold">{ds.name}</h1>
        <p role="alert" className="mt-2 text-[var(--color-rejected)]">We could not process this file. {ds.error}</p>
        <button className="btn btn-quiet mt-3" onClick={async () => { await api.remove(ds.id); onDeleted(); }}>Remove this upload</button>
      </div>
    );
  }
  const summary = ds.summary!;
  return (
    <div>
      <header>
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h1 className="text-3xl font-bold">{ds.name}</h1>
          <p className="text-sm text-[var(--color-muted)]">{ds.original_filename}, {fmtBytes(ds.size_bytes)}, {ds.n_rows?.toLocaleString()} rows</p>
        </div>
        <div className="mt-4 max-w-2xl"><LedgerBar totals={summary.totals} /></div>
        {Object.keys(summary.unresolved).length > 0 && (
          <p className="mt-2 max-w-2xl text-sm" role="note">
            <span className="tag tag-pending">Heads up</span>{" "}
            {Object.entries(summary.unresolved).map(([c, n]) => `${n} value${n === 1 ? "" : "s"} in ${ds.columns?.find((x) => x.name === c)?.label ?? c}`).join(", ")} can't be read until the matching fixes are accepted, so the Analyst leaves them out.
          </p>
        )}
      </header>
      <nav className="rule-b mt-6 flex gap-1 overflow-x-auto" role="tablist" aria-label="Dataset sections">
        {TABS.map(([t, label]) => (
          <button key={t} role="tab" aria-selected={tab === t} onClick={() => switchTab(t)}
            className={`-mb-px shrink-0 whitespace-nowrap px-3 py-2 font-semibold ${tab === t ? "border-b-[3px] border-[var(--color-pending)] text-[var(--color-ink)]" : "border-b-[3px] border-transparent text-[var(--color-muted)] hover:text-[var(--color-ink)]"}`}>
            {label}{t === "cleaning" && summary.totals.pending > 0 && <span className="ml-1.5 tag tag-pending">{summary.totals.pending}</span>}
          </button>
        ))}
      </nav>
      <div className="mt-6" role="tabpanel">
        {tab === "overview" && <Overview ds={ds} />}
        {tab === "cleaning" && <Cleaning ds={ds} summary={summary} onSummary={onSummary} />}
        {tab === "data" && <DataTab ds={ds} version={version} />}
        {tab === "analyst" && <Analyst ds={ds} savedCount={saved} onSaved={() => setSaved((s) => s + 1)} />}
        {tab === "reports" && <Reports ds={ds} refreshKey={saved} />}
      </div>
    </div>
  );
}
