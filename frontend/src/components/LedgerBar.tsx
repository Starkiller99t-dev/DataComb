import { ledgerShares } from "../format";
import type { Status } from "../types";

const LABEL: Record<Status, string> = { accepted: "applied", rejected: "rejected", pending: "to review" };
const COLOR: Record<Status, string> = { accepted: "var(--color-accepted)", rejected: "var(--color-rejected)", pending: "var(--color-pending)" };

/** One strip that always shows where every proposed change stands. */
export function LedgerBar({ totals }: { totals: Record<Status, number> }) {
  const shares = ledgerShares(totals);
  const total = totals.pending + totals.accepted + totals.rejected;
  const order: Status[] = ["accepted", "rejected", "pending"];
  return (
    <div aria-label="Change ledger" data-testid="ledger">
      <div className="flex h-3 w-full overflow-hidden rounded-[2px] bg-[var(--color-rule)]" role="img"
        aria-label={`${totals.accepted} applied, ${totals.rejected} rejected, ${totals.pending} to review`}>
        {order.map((s) => shares[s] > 0 && (
          <div key={s} style={{ width: `${shares[s] * 100}%`, background: COLOR[s] }} className="mr-[2px] last:mr-0" title={`${totals[s]} ${LABEL[s]}`} />
        ))}
      </div>
      <ul className="mt-1.5 flex flex-wrap gap-x-5 gap-y-1 text-sm">
        {order.map((s) => (
          <li key={s} className="flex items-center gap-1.5">
            <span className="inline-block h-2.5 w-2.5 rounded-[2px]" style={{ background: COLOR[s] }} aria-hidden />
            <span className="font-semibold tabular-nums">{totals[s].toLocaleString()}</span>
            <span className="text-[var(--color-muted)]">{LABEL[s]}</span>
          </li>
        ))}
        {total === 0 && <li className="text-[var(--color-muted)]">No issues found.</li>}
      </ul>
    </div>
  );
}
