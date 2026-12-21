import { useEffect, useState } from "react";
import { api } from "../api";
import { AnswerView } from "../components/AnswerView";
import type { Answer, DatasetDetail, Plan, SavedReport } from "../types";

export function Reports({ ds, refreshKey }: { ds: DatasetDetail; refreshKey: number }) {
  const [reports, setReports] = useState<SavedReport[]>([]);
  const [open, setOpen] = useState<SavedReport | null>(null);
  const [answer, setAnswer] = useState<Answer | null>(null);
  useEffect(() => { api.reports(ds.id).then(setReports); }, [ds.id, refreshKey]);

  async function run(r: SavedReport) { setOpen(r); setAnswer(await api.runReport(r.id)); }
  async function remove(r: SavedReport) {
    await api.deleteReport(r.id); setReports((rs) => rs.filter((x) => x.id !== r.id));
    if (open?.id === r.id) { setOpen(null); setAnswer(null); }
  }
  return (
    <div>
      <h2 className="text-xl font-semibold">Saved reports</h2>
      <p className="text-[var(--color-muted)]">A report stores the question's plan, not its numbers, so it always reflects your current decisions.</p>
      {reports.length === 0 && <p className="rule-t mt-4 pt-4">No saved reports yet. Ask a question in the Analyst tab, then choose Save report.</p>}
      <ul className="mt-4 max-w-3xl rule-t">
        {reports.map((r) => (
          <li key={r.id} className="rule-b flex items-center gap-3 py-2">
            <button className="text-left font-semibold underline underline-offset-2" onClick={() => run(r)}>{r.title}</button>
            <span className="text-sm text-[var(--color-muted)]">{new Date(r.created_at).toLocaleDateString()}</span>
            <span className="ml-auto flex gap-2">
              <button className="btn btn-quiet btn-sm" onClick={() => api.exportReport(r.id)}>Export CSV</button>
              <button className="btn btn-reject btn-sm" onClick={() => remove(r)}>Delete</button>
            </span>
          </li>
        ))}
      </ul>
      <div className="mt-6">
        {answer?.status === "ok" && open && (
          <AnswerView datasetId={ds.id} answer={answer} schema={ds.schema_info!}
            onPlan={async (p: Plan) => setAnswer(await api.runPlan(ds.id, p))} />
        )}
        {answer && answer.status !== "ok" && <p role="alert" className="text-[var(--color-rejected)]">{"message" in answer ? answer.message : "This report can't run any more."}</p>}
      </div>
    </div>
  );
}
