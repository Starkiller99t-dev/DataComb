import { useState } from "react";
import { api } from "../api";
import { withCompare, withDateRange, withFilter } from "../format";
import type { OkAnswer, Plan, SchemaInfo } from "../types";
import { Chart } from "./Chart";

function FilterChips({ plan, labels, onPlan }: { plan: Plan; labels: Record<string, string>; onPlan: (p: Plan) => void }) {
  const describe = (f: Plan["filters"][number]) => {
    const v = f.value; const col = labels[f.column] ?? f.column;
    if (f.op === "between") return `${col}: ${(v as string[])[0]} to ${(v as string[])[1]}`;
    return `${col} ${f.op === "ne" || f.op === "not_in" ? "is not" : f.op === "gt" ? ">" : f.op === "gte" ? ">=" : f.op === "lt" ? "<" : f.op === "lte" ? "<=" : "is"} ${Array.isArray(v) ? v.join(", ") : String(v)}`;
  };
  if (!plan.filters.length && !plan.compare) return null;
  return (
    <ul className="mt-2 flex flex-wrap gap-2" aria-label="Active filters">
      {plan.filters.map((f, i) => (
        <li key={`${f.column}-${i}`} className="flex items-center gap-1 rounded-[2px] bg-[var(--color-pending-tint)] py-0.5 pl-2 pr-1 text-sm shadow-[inset_0_-2px_0_var(--color-pending)]">
          {describe(f)}
          <button className="px-1 font-bold" aria-label={`Remove filter ${describe(f)}`} onClick={() => onPlan({ ...plan, filters: plan.filters.filter((_, j) => j !== i) })}>×</button>
        </li>
      ))}
      {plan.compare && (
        <li className="flex items-center gap-1 rounded-[2px] bg-[var(--color-pending-tint)] py-0.5 pl-2 pr-1 text-sm shadow-[inset_0_-2px_0_var(--color-pending)]">
          Comparing {plan.compare.periods.map((p) => p.label).join(" with ")}
          <button className="px-1 font-bold" aria-label="Stop comparing periods" onClick={() => onPlan({ ...plan, compare: null })}>×</button>
        </li>
      )}
    </ul>
  );
}

function Refine({ plan, schema, onPlan }: { plan: Plan; schema: SchemaInfo; onPlan: (p: Plan) => void }) {
  const cats = schema.columns.filter((c) => (c.type === "categorical" || c.type === "identifier") && c.values?.length);
  const dates = schema.columns.filter((c) => c.type === "date");
  const [fcol, setFcol] = useState(cats[0]?.name ?? "");
  const [picked, setPicked] = useState<string[]>([]);
  const [dcol, setDcol] = useState(dates[0]?.name ?? "");
  const [from, setFrom] = useState(""); const [to, setTo] = useState("");
  const [a1, setA1] = useState(""); const [a2, setA2] = useState(""); const [b1, setB1] = useState(""); const [b2, setB2] = useState("");
  const values = cats.find((c) => c.name === fcol)?.values?.slice(0, 60) ?? [];
  const toggle = (v: string) => setPicked((p) => (p.includes(v) ? p.filter((x) => x !== v) : [...p, v]));

  return (
    <details className="rule-t mt-4 pt-3">
      <summary className="cursor-pointer font-semibold">Refine this report</summary>
      <div className="mt-3 grid gap-6 md:grid-cols-3">
        {cats.length > 0 && (
          <fieldset>
            <legend className="font-semibold">Filter by value</legend>
            <select className="field mt-1" value={fcol} onChange={(e) => { setFcol(e.target.value); setPicked([]); }} aria-label="Column to filter">
              {cats.map((c) => <option key={c.name} value={c.name}>{c.label}</option>)}
            </select>
            <div className="mt-2 max-h-32 overflow-auto">
              {values.map((v) => (
                <label key={v} className="flex items-center gap-2 py-0.5"><input type="checkbox" checked={picked.includes(v)} onChange={() => toggle(v)} />{v}</label>
              ))}
            </div>
            <button className="btn btn-sm mt-2" disabled={!picked.length} onClick={() => { onPlan(withFilter(plan, fcol, picked.length === 1 ? "eq" : "in", picked.length === 1 ? picked[0] : picked)); setPicked([]); }}>Apply filter</button>
          </fieldset>
        )}
        {dates.length > 0 && (
          <fieldset>
            <legend className="font-semibold">Date range</legend>
            {dates.length > 1 && <select className="field mt-1" value={dcol} onChange={(e) => setDcol(e.target.value)} aria-label="Date column">{dates.map((c) => <option key={c.name} value={c.name}>{c.label}</option>)}</select>}
            <label className="mt-2 block text-sm">From<input className="field mt-0.5" type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
            <label className="mt-2 block text-sm">To<input className="field mt-0.5" type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label>
            <button className="btn btn-sm mt-2" disabled={!from && !to} onClick={() => onPlan(withDateRange(plan, dcol, from, to))}>Apply range</button>
          </fieldset>
        )}
        {dates.length > 0 && (
          <fieldset>
            <legend className="font-semibold">Compare two periods</legend>
            <div className="mt-1 grid grid-cols-2 gap-2 text-sm">
              <label>First, from<input className="field mt-0.5" type="date" value={a1} onChange={(e) => setA1(e.target.value)} /></label>
              <label>to<input className="field mt-0.5" type="date" value={a2} onChange={(e) => setA2(e.target.value)} /></label>
              <label>Second, from<input className="field mt-0.5" type="date" value={b1} onChange={(e) => setB1(e.target.value)} /></label>
              <label>to<input className="field mt-0.5" type="date" value={b2} onChange={(e) => setB2(e.target.value)} /></label>
            </div>
            <button className="btn btn-sm mt-2" disabled={!(a1 && a2 && b1 && b2)} onClick={() => onPlan(withCompare(plan, dcol, [a1, a2], [b1, b2]))}>Compare</button>
          </fieldset>
        )}
      </div>
    </details>
  );
}

export function AnswerView({ datasetId, answer, schema, onPlan, onSave, saved }: {
  datasetId: string; answer: OkAnswer; schema: SchemaInfo; onPlan: (p: Plan) => void; onSave?: (title: string) => Promise<void>; saved?: boolean;
}) {
  const [title, setTitle] = useState(answer.interpretation);
  const [err, setErr] = useState<string | null>(null);
  const labels = Object.fromEntries(schema.columns.map((c) => [c.name, c.label]));
  return (
    <article className="rule-t pt-5" aria-label="Answer" data-testid="answer">
      <h2 className="max-w-3xl text-2xl font-semibold" data-testid="headline">{answer.answer}</h2>
      <p className="mt-1 text-sm text-[var(--color-muted)]">Read as: {answer.interpretation}</p>
      {answer.notes.length > 0 && (
        <ul className="mt-3 max-w-3xl border-l-2 border-[var(--color-pending)] pl-3 text-sm" aria-label="Assumptions and caveats">
          {answer.notes.map((n) => <li key={n}>{n}</li>)}
        </ul>
      )}
      <FilterChips plan={answer.plan} labels={labels} onPlan={onPlan} />
      <div className="mt-4"><Chart spec={answer.chart} columns={answer.columns} rows={answer.rows} /></div>
      <div className="mt-4 flex flex-wrap items-center gap-2">
        {onSave && (
          <>
            <label className="sr-only" htmlFor="rt">Report title</label>
            <input id="rt" className="field !w-72" value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} />
            <button className="btn btn-sm" disabled={!title.trim()} onClick={async () => { try { await onSave(title.trim()); setErr(null); } catch (e) { setErr((e as Error).message); } }}>Save report</button>
          </>
        )}
        <button className="btn btn-quiet btn-sm" onClick={() => api.exportPlan(datasetId, answer.plan)}>Export CSV</button>
        {saved && <span role="status" className="tag tag-accepted">Saved to Reports</span>}
        {err && <span role="alert" className="text-[var(--color-rejected)]">{err}</span>}
      </div>
      <Refine plan={answer.plan} schema={schema} onPlan={onPlan} />
      <details className="rule-t mt-4 pt-3">
        <summary className="cursor-pointer font-semibold">How this was calculated</summary>
        <p className="mt-2 text-sm text-[var(--color-muted)]">Your question became a structured plan, then one read-only query on the cleaned data. Same question, same data, same answer. {answer.rows.length} result row(s) in {answer.elapsed_ms} ms.</p>
        <pre className="cell mt-2 overflow-auto rounded-[3px] border border-[var(--color-rule)] bg-white p-3">{answer.sql}</pre>
        <p className="cell mt-1 text-[var(--color-muted)]">{Object.entries(answer.sql_params).map(([k, v]) => `:${k} = ${JSON.stringify(v)}`).join("   ")}</p>
      </details>
    </article>
  );
}
