import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { confidenceWord, KIND_LABEL } from "../format";
import type { Change, ChangeEvent, DatasetDetail, RowDetail, Status, Summary } from "../types";

const PAGE = 40;

function Diff({ c }: { c: Change }) {
  if (c.action === "drop_row") return <span className="del">remove this row</span>;
  const unset = c.new_value === null;
  return (
    <span className="cell">
      <span className={c.status === "accepted" ? "del" : "flag"}>{c.old_value === "" ? "(empty)" : c.old_value}</span>
      <span aria-hidden className="mx-1.5 text-[var(--color-muted)]">→</span>
      {unset ? <span className="text-[var(--color-muted)]">flag only, no replacement</span> : <span className={c.status === "rejected" ? "" : "ins"}>{c.new_value}</span>}
    </span>
  );
}

function Actions({ c, onDecide }: { c: Change; onDecide: (id: number, s: Status) => void }) {
  const flagOnly = c.new_value === null && c.action === "replace";
  if (c.status !== "pending") {
    return <button className="btn btn-quiet btn-sm" onClick={() => onDecide(c.id, "pending")} aria-label={`Undo decision on change ${c.id}`}>Undo</button>;
  }
  return (
    <span className="flex gap-1.5">
      {!flagOnly && <button className="btn btn-accept btn-sm" onClick={() => onDecide(c.id, "accepted")} aria-label={`Accept change ${c.id}`}>Accept</button>}
      <button className="btn btn-reject btn-sm" onClick={() => onDecide(c.id, "rejected")} aria-label={`Reject change ${c.id}`}>{flagOnly ? "Dismiss" : "Reject"}</button>
    </span>
  );
}

function Inspector({ id, rowId, onClose }: { id: string; rowId: number; onClose: () => void }) {
  const [row, setRow] = useState<RowDetail | null>(null);
  const [hist, setHist] = useState<Record<number, ChangeEvent[]>>({});
  useEffect(() => {
    let live = true;
    api.row(id, rowId).then(async (r) => {
      if (!live) return;
      setRow(r);
      const h: Record<number, ChangeEvent[]> = {};
      await Promise.all(r.changes.map(async (c) => { h[c.id] = await api.history(id, c.id); }));
      if (live) setHist(h);
    });
    return () => { live = false; };
  }, [id, rowId]);
  if (!row) return <aside className="p-4">Loading row...</aside>;
  const cols = Object.keys(row.raw ?? {}).filter((k) => k !== "_row_id");
  return (
    <aside className="border-l border-[var(--color-rule)] bg-white p-4" aria-label={`Row ${rowId + 2} detail`}>
      <div className="flex items-start justify-between">
        <h3 className="text-lg font-semibold">Row {rowId + 2} of your file</h3>
        <button className="btn btn-quiet btn-sm" onClick={onClose}>Close</button>
      </div>
      {row.removed && <p className="mt-2"><span className="tag tag-rejected">Removed from the cleaned data</span></p>}
      <table className="grid mt-3">
        <thead><tr><th>Column</th><th>Original</th><th>Cleaned</th></tr></thead>
        <tbody>
          {cols.map((k) => {
            const raw = row.raw?.[k] ?? "", clean = row.clean?.[k];
            const changed = !row.removed && String(clean ?? "") !== String(raw);
            return (
              <tr key={k}>
                <td className="font-semibold">{k}</td>
                <td className="cell">{raw === "" ? <span className="text-[var(--color-muted)]">empty</span> : raw}</td>
                <td className="cell">{row.removed ? "-" : changed ? <span className="ins">{String(clean ?? "empty")}</span> : String(clean ?? "")}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <h4 className="mt-5 font-semibold">Decision history</h4>
      {row.changes.length === 0 && <p className="text-[var(--color-muted)]">Nothing was proposed for this row.</p>}
      {row.changes.map((c) => (
        <div key={c.id} className="rule-t mt-3 pt-3">
          <div className="flex items-center gap-2"><span className={`tag tag-${c.status}`}>{c.status}</span><span>{KIND_LABEL[c.kind] ?? c.kind}{c.column && ` in ${c.column}`}</span></div>
          <p className="mt-1 text-sm text-[var(--color-muted)]">{c.reason}</p>
          <ol className="mt-1 text-sm">
            <li className="text-[var(--color-muted)]">Proposed by the system</li>
            {(hist[c.id] ?? []).map((e) => (
              <li key={e.id}>{e.from_status} → <strong>{e.to_status}</strong> <span className="text-[var(--color-muted)]">{new Date(e.at).toLocaleString()}</span></li>
            ))}
          </ol>
        </div>
      ))}
    </aside>
  );
}

export function Cleaning({ ds, summary, onSummary }: { ds: DatasetDetail; summary: Summary; onSummary: (s: Summary) => void }) {
  const [kind, setKind] = useState<string>("");
  const [status, setStatus] = useState<string>("pending");
  const [page, setPage] = useState(0);
  const [data, setData] = useState<{ total: number; items: Change[] }>({ total: 0, items: [] });
  const [inspect, setInspect] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try { setData(await api.changes(ds.id, { kind, status, limit: PAGE, offset: page * PAGE })); setError(null); }
    catch (e) { setError((e as Error).message); }
  }, [ds.id, kind, status, page]);
  useEffect(() => { void load(); }, [load]);

  async function decide(body: Record<string, unknown>) {
    setBusy(true);
    try { const r = await api.decide(ds.id, body); onSummary(r.summary); await load(); setError(null); }
    catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  const one = (id: number, s: Status) => decide({ status: s, change_ids: [id] });
  const cur = summary.by_kind.find((k) => k.kind === kind);

  return (
    <div className={`grid grid-cols-1 gap-6 ${inspect !== null ? "lg:grid-cols-[minmax(0,1fr)_26rem]" : ""}`}>
      <div className="min-w-0">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 className="text-xl font-semibold">Review proposed changes</h2>
            <p className="text-[var(--color-muted)]">Nothing is applied until you accept it. Any decision can be undone later.</p>
          </div>
          <div className="flex gap-2">
            <button className="btn btn-quiet btn-sm" onClick={() => api.exportAudit(ds.id)}>Download audit trail</button>
            <button className="btn btn-quiet btn-sm" onClick={() => api.exportClean(ds.id)}>Download cleaned data</button>
          </div>
        </div>

        <ul className="mt-4 rule-t" aria-label="Kinds of change">
          <li>
            <button className={`flex w-full flex-wrap items-baseline gap-x-3 rule-b px-2 py-2 text-left ${kind === "" ? "bg-[var(--color-pending-tint)]" : "hover:bg-[#e8ece8]"}`} onClick={() => { setKind(""); setPage(0); }}>
              <span className="font-semibold">All changes</span>
              <span className="ml-auto text-sm tabular-nums text-[var(--color-muted)]">{summary.totals.pending} to review of {summary.totals.pending + summary.totals.accepted + summary.totals.rejected}</span>
            </button>
          </li>
          {summary.by_kind.map((k) => (
            <li key={k.kind}>
              <button className={`flex w-full flex-wrap items-baseline gap-x-3 rule-b px-2 py-2 text-left ${kind === k.kind ? "bg-[var(--color-pending-tint)]" : "hover:bg-[#e8ece8]"}`} onClick={() => { setKind(k.kind); setPage(0); }}>
                <span className="w-12 text-right font-semibold tabular-nums">{k.total}</span>
                <span>{KIND_LABEL[k.kind] ?? k.label}</span>
                <span className="ml-auto text-sm tabular-nums text-[var(--color-muted)]">{k.accepted} applied, {k.rejected} rejected, {k.pending} to review</span>
              </button>
            </li>
          ))}
        </ul>

        <div className="mt-4 flex flex-wrap items-center gap-2">
          <label className="text-sm font-semibold" htmlFor="st">Show</label>
          <select id="st" className="field !w-auto" value={status} onChange={(e) => { setStatus(e.target.value); setPage(0); }}>
            <option value="pending">To review</option><option value="accepted">Applied</option><option value="rejected">Rejected</option><option value="">All</option>
          </select>
          <span className="mx-1 text-[var(--color-rule-strong)]" aria-hidden>|</span>
          <span className="text-sm text-[var(--color-muted)]">{kind ? `All ${cur?.label ?? kind}:` : "Everything:"}</span>
          <button className="btn btn-accept btn-sm" disabled={busy || (kind === "" && summary.totals.pending === 0)}
            onClick={() => decide({ status: "accepted", from_status: "pending", ...(kind ? { kinds: [kind] } : { select_all: true }) })}>Accept all to review</button>
          <button className="btn btn-reject btn-sm" disabled={busy}
            onClick={() => decide({ status: "rejected", from_status: "pending", ...(kind ? { kinds: [kind] } : { select_all: true }) })}>Reject all to review</button>
          <button className="btn btn-quiet btn-sm" disabled={busy}
            onClick={() => decide({ status: "accepted", from_status: "pending", min_confidence: 0.9, ...(kind ? { kinds: [kind] } : {}) })}>Accept only high confidence</button>
          <button className="btn btn-quiet btn-sm" disabled={busy}
            onClick={() => decide({ status: "pending", ...(kind ? { kinds: [kind] } : { select_all: true }) })}>Undo all decisions</button>
        </div>
        {error && <p role="alert" className="mt-2 text-[var(--color-rejected)]">{error}</p>}

        <div className="mt-3 overflow-auto">
          <table className="grid" data-testid="changes">
            <thead><tr><th className="num">Row</th><th>Column</th><th>Change</th><th>Why</th><th>Confidence</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
            <tbody>
              {data.items.map((c) => (
                <tr key={c.id}>
                  <td className="num"><button className="underline underline-offset-2" onClick={() => setInspect(c.row_id)} aria-label={`Inspect row ${c.sheet_row}`}>{c.sheet_row}</button></td>
                  <td>{c.column || <span className="text-[var(--color-muted)]">whole row</span>}</td>
                  <td><Diff c={c} /></td>
                  <td className="max-w-[18rem] text-[var(--color-muted)]">{c.reason}</td>
                  <td title={`${Math.round(c.confidence * 100)}%`}>{confidenceWord(c.confidence)} <span className="text-[var(--color-muted)] tabular-nums">{Math.round(c.confidence * 100)}%</span></td>
                  <td><span className={`tag tag-${c.status}`}>{c.status === "accepted" ? "applied" : c.status === "pending" ? "to review" : c.status}</span></td>
                  <td><Actions c={c} onDecide={one} /></td>
                </tr>
              ))}
              {data.items.length === 0 && <tr><td colSpan={7} className="py-6 text-[var(--color-muted)]">{status === "pending" ? "Nothing left to review here." : "No changes match this view."}</td></tr>}
            </tbody>
          </table>
        </div>
        <div className="mt-3 flex items-center gap-3 text-sm">
          <button className="btn btn-quiet btn-sm" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
          <span className="tabular-nums">{data.total === 0 ? 0 : page * PAGE + 1} to {Math.min((page + 1) * PAGE, data.total)} of {data.total.toLocaleString()}</span>
          <button className="btn btn-quiet btn-sm" disabled={(page + 1) * PAGE >= data.total} onClick={() => setPage(page + 1)}>Next</button>
        </div>
      </div>
      {inspect !== null && <Inspector id={ds.id} rowId={inspect} onClose={() => setInspect(null)} />}
    </div>
  );
}
