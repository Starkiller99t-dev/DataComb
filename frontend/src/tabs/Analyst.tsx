import { useMemo, useState } from "react";
import { api } from "../api";
import { AnswerView } from "../components/AnswerView";
import type { Answer, DatasetDetail, Plan } from "../types";

export function Analyst({ ds, onSaved, savedCount }: { ds: DatasetDetail; onSaved: () => void; savedCount: number }) {
  const [q, setQ] = useState("");
  const [hints, setHints] = useState<Record<string, string>>({});
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastSaved, setLastSaved] = useState(-1);
  const schema = ds.schema_info!;

  const examples = useMemo(() => {
    const cols = schema.columns;
    const num = cols.find((c) => c.type === "numeric"), cat = cols.find((c) => c.type === "categorical"), date = cols.filter((c) => c.type === "date");
    const l = (c?: { label: string }) => c?.label.toLowerCase() ?? "";
    const out: string[] = [];
    if (num && cat) out.push(`Total ${l(num)} by ${l(cat)}`, `Top 3 ${l(cat)} by ${l(num)}`);
    if (num) out.push(`Average ${l(num)}`);
    if (num && date.length) out.push(`${num.label} by month`);
    out.push("How many rows are there?");
    return out.slice(0, 5);
  }, [schema]);

  async function ask(question: string, h: Record<string, string>) {
    setBusy(true); setError(null);
    try { setAnswer(await api.ask(ds.id, question, h)); }
    catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  const submit = (e: React.FormEvent) => { e.preventDefault(); if (q.trim()) { setHints({}); void ask(q.trim(), {}); } };
  const choose = (slot: string, value: string) => { const h = { ...hints, [slot]: value }; setHints(h); void ask(q.trim(), h); };

  async function rerun(plan: Plan) {
    setBusy(true);
    try { setAnswer(await api.runPlan(ds.id, plan)); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  return (
    <div>
      <h2 className="text-xl font-semibold">Ask a question about your cleaned data</h2>
      <p className="text-[var(--color-muted)]">Answers come from a read-only query on the cleaned data, so they follow whatever you have accepted. Same question, same answer.</p>
      <form onSubmit={submit} className="mt-4 flex max-w-3xl gap-2" role="search">
        <label htmlFor="q" className="sr-only">Your question</label>
        <input id="q" className="field !py-2.5 !text-base" maxLength={500} value={q} onChange={(e) => setQ(e.target.value)} placeholder={`For example: ${examples[0] ?? "How many rows are there?"}`} />
        <button className="btn !px-5" disabled={busy || !q.trim()} type="submit">{busy ? "Working..." : "Ask"}</button>
      </form>
      <div className="mt-2 flex flex-wrap gap-2" aria-label="Example questions">
        {examples.map((e) => <button key={e} className="btn btn-quiet btn-sm" onClick={() => { setQ(e); setHints({}); void ask(e, {}); }}>{e}</button>)}
      </div>
      {error && <p role="alert" className="mt-3 text-[var(--color-rejected)]">{error}</p>}

      <div className="mt-6" aria-live="polite">
        {answer?.status === "ok" && (
          <AnswerView key={answer.plan_hash + answer.rows.length} datasetId={ds.id} answer={answer} schema={schema} onPlan={rerun}
            saved={lastSaved === savedCount && savedCount > 0}
            onSave={async (title) => { await api.saveReport(ds.id, title, q, answer.plan); setLastSaved(savedCount + 1); onSaved(); }} />
        )}
        {answer?.status === "clarify" && (
          <div className="rule-t max-w-3xl pt-5" data-testid="clarify">
            <h2 className="text-xl font-semibold">{answer.message}</h2>
            <p className="mt-1 text-[var(--color-muted)]">Your question could mean more than one thing, so I would rather ask than guess.</p>
            <div className="mt-3 flex flex-wrap gap-2">
              {answer.options.map((o) => <button key={o.value} className="btn btn-quiet" onClick={() => choose(answer.slot, o.value)}>{o.label}</button>)}
            </div>
          </div>
        )}
        {answer?.status === "refused" && (
          <div className="rule-t max-w-3xl pt-5" data-testid="refused">
            <h2 className="text-xl font-semibold">I can't answer that from this data</h2>
            <p className="mt-1">{answer.message}</p>
            {answer.suggestions?.length > 0 && (
              <div className="mt-3"><p className="text-sm text-[var(--color-muted)]">Questions I can answer:</p>
                <div className="mt-1 flex flex-wrap gap-2">{answer.suggestions.map((s) => <button key={s} className="btn btn-quiet btn-sm" onClick={() => { setQ(s); setHints({}); void ask(s, {}); }}>{s}</button>)}</div>
              </div>
            )}
          </div>
        )}
        {answer?.status === "error" && <p role="alert" className="text-[var(--color-rejected)]">{answer.message}</p>}
      </div>
    </div>
  );
}
