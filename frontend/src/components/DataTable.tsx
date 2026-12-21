import { fmtNum } from "../format";

type Cell = string | number | null | undefined;

export function DataTable({ columns, rows, highlight, maxHeight = "28rem" }: {
  columns: string[]; rows: Cell[][]; highlight?: (r: number, c: number) => string | undefined; maxHeight?: string;
}) {
  return (
    <div className="overflow-auto rule-b" style={{ maxHeight }} tabIndex={0} role="region" aria-label="Data table">
      <table className="grid">
        <thead><tr>{columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {r.map((v, j) => (
                <td key={j} className={`${typeof v === "number" ? "num" : "cell"} ${highlight?.(i, j) ?? ""}`}>
                  {v === null || v === undefined || v === "" ? <span className="text-[var(--color-muted)]">empty</span> : typeof v === "number" ? fmtNum(v) : v}
                </td>
              ))}
            </tr>
          ))}
          {rows.length === 0 && <tr><td colSpan={columns.length} className="text-[var(--color-muted)]">No rows.</td></tr>}
        </tbody>
      </table>
    </div>
  );
}
