import { X } from "lucide-react";
import { useEffect, useState } from "react";
import { api, fmtDate, fmtINR, type TxnDetail } from "../api";
import { Badge, ErrorBox, Spinner } from "./ui";

export function TxnDrawer({ id, onClose, onOpen }: { id: number | null; onClose: () => void; onOpen: (id: number) => void }) {
  const [t, setT] = useState<TxnDetail | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (id === null) return;
    setT(null);
    setErr(null);
    api.transaction(id).then(setT).catch((e) => setErr(e.message));
  }, [id]);

  if (id === null) return null;
  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-stone-900/30" onClick={onClose}>
      <aside className="h-full w-full max-w-xl overflow-y-auto bg-white p-6 shadow-xl" onClick={(e) => e.stopPropagation()}>
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-lg font-semibold">Transaction #{id}</h2>
          <button className="btn-ghost" onClick={onClose} aria-label="Close">
            <X className="h-4 w-4" />
          </button>
        </div>
        <ErrorBox error={err} />
        {!t && !err && <Spinner />}
        {t && (
          <div className="space-y-5">
            <div className="flex items-baseline justify-between">
              <div>
                <div className="text-xl font-semibold">{t.merchant}</div>
                <div className="text-sm text-stone-500">
                  {fmtDate(t.txn_date)} · {t.category} · {t.txn_type}
                </div>
              </div>
              <div className={`text-2xl font-semibold tabular-nums ${t.direction === "credit" ? "text-emerald-700" : ""}`}>
                {t.direction === "credit" ? "+" : "−"}
                {fmtINR(t.amount)}
              </div>
            </div>
            <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
              {[
                ["Status", <Badge key="s">{t.status}</Badge>],
                ["Direction", <Badge key="d">{t.direction}</Badge>],
                ["Gross amount", fmtINR(t.gross_amount)],
                ["After refunds", t.is_spend ? fmtINR(t.effective_amount) : "–"],
                ["Reference", <span key="r" className="font-mono text-xs">{t.reference_id ?? "–"}</span>],
                ["Original ref", <span key="o" className="font-mono text-xs">{t.original_reference_id ?? "–"}</span>],
                ["Extractor", t.extractor],
                ["Confidence", t.confidence_score.toFixed(2)],
                ["Approved by", t.approved_by],
                ["Source", `${t.source} · ${t.sender}`],
              ].map(([k, v]) => (
                <div key={String(k)} className="contents">
                  <dt className="text-stone-500">{k}</dt>
                  <dd>{v}</dd>
                </div>
              ))}
            </dl>
            {t.refund_of_txn_id && (
              <button className="btn-ghost" onClick={() => onOpen(t.refund_of_txn_id!)}>
                Reverses payment #{t.refund_of_txn_id}
              </button>
            )}
            {t.refunds.length > 0 && (
              <div>
                <div className="label">Refunds / cancellations linked to this payment</div>
                <ul className="space-y-1">
                  {t.refunds.map((r) => (
                    <li key={r.transaction_id}>
                      <button className="text-sm text-emerald-700 hover:underline" onClick={() => onOpen(r.transaction_id)}>
                        #{r.transaction_id} · {fmtDate(r.txn_date)} · +{fmtINR(r.amount)} ({r.txn_type})
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <div>
              <div className="label">Source message {t.subject && `· ${t.subject}`}</div>
              <pre className="max-h-80 overflow-auto whitespace-pre-wrap rounded-lg bg-stone-50 p-3 font-mono text-xs text-stone-700">{stripHtml(t.body)}</pre>
            </div>
          </div>
        )}
      </aside>
    </div>
  );
}

export function stripHtml(s: string) {
  if (!/<(html|body|table|div|p|br|td)\b/i.test(s)) return s;
  const doc = new DOMParser().parseFromString(s.replace(/<\/(tr|p|h\d|div)>/gi, "\n").replace(/<\/td>/gi, "  "), "text/html");
  return (doc.body.textContent ?? "").replace(/\n{3,}/g, "\n\n").trim();
}
