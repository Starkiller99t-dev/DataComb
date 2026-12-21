import { fmtNum } from "../format";
import type { ColumnProfile, DatasetDetail } from "../types";

function Histogram({ counts }: { counts: number[] }) {
  const max = Math.max(...counts, 1);
  return (
    <svg width="96" height="22" role="img" aria-label="Distribution of values" className="block">
      {counts.map((c, i) => <rect key={i} x={i * 9.6 + 1} width="7.6" y={22 - (c / max) * 22} height={(c / max) * 22} fill="#16202b" opacity="0.75" />)}
    </svg>
  );
}

function summary(p: ColumnProfile): React.ReactNode {
  if (p.numeric) return <span>{fmtNum(p.numeric.min)} to {fmtNum(p.numeric.max)}, median {fmtNum(p.numeric.median)}</span>;
  if (p.date) return <span>{p.date.min} to {p.date.max}{Object.keys(p.date.formats).length > 1 && <span className="ml-1 tag tag-pending">{Object.keys(p.date.formats).length} formats</span>}</span>;
  if (p.top_values?.length) return <span>{p.top_values.slice(0, 3).map((t) => `${t.value} (${t.count})`).join(", ")}{p.distinct > 3 ? ", ..." : ""}</span>;
  return null;
}

export function Overview({ ds }: { ds: DatasetDetail }) {
  const q = ds.quality!;
  return (
    <div className="space-y-8">
      <section aria-labelledby="qr">
        <h2 id="qr" className="text-xl font-semibold">What we found in {ds.original_filename}</h2>
        <p className="mt-1 text-[var(--color-muted)]">
          {q.rows_total.toLocaleString()} rows and {ds.n_cols} columns. Nothing below has been changed yet; the Cleaning tab is where you decide.
        </p>
        <ul className="mt-4 max-w-2xl">
          {q.headlines.length === 0 && <li className="rule-b py-2">No issues found.</li>}
          {q.headlines.map((h) => {
            const [n, ...rest] = h.split(" ");
            return <li key={h} className="rule-b flex gap-3 py-2"><span className="w-14 shrink-0 text-right font-semibold tabular-nums">{n}</span><span>{rest.join(" ")}</span></li>;
          })}
        </ul>
        <p className="mt-3 max-w-2xl text-sm text-[var(--color-muted)]">
          Quality score {q.quality_score} out of 100. It is {q.score_formula}.
        </p>
      </section>
      <section aria-labelledby="cols">
        <h2 id="cols" className="text-xl font-semibold">Columns</h2>
        <div className="mt-3 overflow-auto">
          <table className="grid">
            <thead><tr><th>Column</th><th>Type</th><th className="num">Missing</th><th className="num">Distinct</th><th>Values</th><th colSpan={2}>Shape</th></tr></thead>
            <tbody>
              {q.columns.map((p) => (
                <tr key={p.name}>
                  <td className="font-semibold">{ds.columns?.find((c) => c.name === p.name)?.label ?? p.name}</td>
                  <td>{p.type}</td>
                  <td className="num">{p.missing ? `${p.missing} (${p.missing_pct}%)` : "0"}</td>
                  <td className="num">{p.distinct.toLocaleString()}</td>
                  <td className="min-w-[13rem] max-w-[26rem]">{summary(p)}</td>
                  <td>{p.numeric && <Histogram counts={p.numeric.histogram.counts} />}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
