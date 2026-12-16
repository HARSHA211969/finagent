import { CornerDownRight } from "lucide-react";
import { fmtDate, fmtINR, type Txn } from "../api";
import { Badge } from "./ui";

export function TxnTable({ rows, onOpen, highlight }: { rows: Txn[]; onOpen: (id: number) => void; highlight?: Set<number> }) {
  return (
    <div className="card overflow-x-auto">
      <table className="min-w-full divide-y divide-stone-200">
        <thead className="bg-stone-50">
          <tr>
            <th className="th">ID</th>
            <th className="th">Date</th>
            <th className="th">Merchant</th>
            <th className="th">Category</th>
            <th className="th">Type</th>
            <th className="th">Status</th>
            <th className="th text-right">Amount</th>
            <th className="th text-right">After refunds</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-stone-100">
          {rows.map((t) => (
            <tr
              key={t.transaction_id}
              onClick={() => onOpen(t.transaction_id)}
              className={`cursor-pointer hover:bg-stone-50 ${highlight?.has(t.transaction_id) ? "bg-emerald-50/60" : ""}`}
            >
              <td className="td font-mono text-xs text-stone-500">#{t.transaction_id}</td>
              <td className="td whitespace-nowrap">{fmtDate(t.txn_date)}</td>
              <td className="td font-medium">
                {t.refund_of_txn_id && <CornerDownRight className="mr-1 inline h-3.5 w-3.5 text-stone-400" />}
                {t.merchant}
              </td>
              <td className="td text-stone-600">{t.category}</td>
              <td className="td text-stone-600">{t.txn_type}</td>
              <td className="td">
                <Badge>{t.status}</Badge>
              </td>
              <td className={`td text-right tabular-nums ${t.direction === "credit" ? "text-emerald-700" : ""} ${t.status === "failed" ? "text-stone-400 line-through" : ""}`}>
                {t.direction === "credit" ? "+" : "−"}
                {fmtINR(t.amount)}
              </td>
              <td className="td text-right tabular-nums text-stone-600">
                {t.is_spend ? (t.effective_amount !== t.amount ? <span className="font-medium text-sky-700">{fmtINR(t.effective_amount)}</span> : fmtINR(t.effective_amount)) : "–"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
