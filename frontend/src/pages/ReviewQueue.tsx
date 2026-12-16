import { Check, ShieldQuestion, X } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type Extraction, type Review } from "../api";
import { stripHtml } from "../components/TxnDrawer";
import { Badge, Empty, ErrorBox, PageHeader, Spinner } from "../components/ui";

const FIELDS: { key: keyof Extraction; label: string; options?: string[] }[] = [
  { key: "merchant", label: "Merchant" },
  { key: "net_amount", label: "Net amount (₹ moved)" },
  { key: "gross_amount", label: "Gross amount (₹ billed)" },
  { key: "txn_date", label: "Date (YYYY-MM-DD)" },
  { key: "direction", label: "Direction", options: ["debit", "credit"] },
  { key: "status", label: "Status", options: ["success", "failed", "pending"] },
  { key: "txn_type", label: "Type", options: ["payment", "transfer", "mandate", "bill", "booking", "refund", "cancellation", "salary", "atm"] },
  { key: "reference_id", label: "Reference id" },
];

function ReviewCard({ r, categories, onDone }: { r: Review; categories: string[]; onDone: (msg: string) => void }) {
  const [ex, setEx] = useState<Extraction>({ ...r.extraction });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const set = (k: keyof Extraction, v: string) => setEx((e) => ({ ...e, [k]: v === "" ? null : v }));

  async function decide(action: "approve" | "reject") {
    setBusy(true);
    setErr(null);
    try {
      const edits: Partial<Extraction> = {};
      (Object.keys(ex) as (keyof Extraction)[]).forEach((k) => {
        if (ex[k] !== r.extraction[k]) (edits as Record<string, unknown>)[k] = ex[k];
      });
      const out = await api.decide(r.id, action, edits);
      onDone(action === "approve" ? `Review #${r.id}: ${out.outcome}${out.txn_id ? ` → transaction #${out.txn_id}` : ""}` : `Review #${r.id} rejected`);
    } catch (e) {
      setErr((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <div className="card overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-stone-200 bg-amber-50/60 px-4 py-2.5">
        <div className="flex items-center gap-2 text-sm">
          <ShieldQuestion className="h-4 w-4 text-amber-600" />
          <span className="font-medium">Review #{r.id}</span>
          <Badge kind="pending">confidence {(r.extraction.confidence_score ?? 0).toFixed(2)}</Badge>
          <span className="text-stone-500">
            {r.source} · {r.sender}
          </span>
        </div>
        <div className="text-xs text-amber-800">{r.reason}</div>
      </div>
      <div className="grid gap-4 p-4 md:grid-cols-2">
        <div>
          <div className="label">Original message</div>
          <pre className="max-h-72 overflow-auto whitespace-pre-wrap rounded-lg bg-stone-50 p-3 font-mono text-xs text-stone-700">{stripHtml(r.body)}</pre>
        </div>
        <div>
          <label className="mb-3 flex items-center gap-2 text-sm">
            <input type="checkbox" checked={ex.is_transaction} onChange={(e) => setEx({ ...ex, is_transaction: e.target.checked, noise_type: e.target.checked ? null : "info" })} />
            This is a real transaction
          </label>
          {ex.is_transaction ? (
            <div className="grid grid-cols-2 gap-3">
              {FIELDS.map((f) => (
                <div key={f.key}>
                  <label className="label">{f.label}</label>
                  {f.options ? (
                    <select className="input" value={(ex[f.key] as string) ?? ""} onChange={(e) => set(f.key, e.target.value)}>
                      <option value="">–</option>
                      {f.options.map((o) => (
                        <option key={o}>{o}</option>
                      ))}
                    </select>
                  ) : (
                    <input className="input" value={(ex[f.key] as string) ?? ""} onChange={(e) => set(f.key, e.target.value)} />
                  )}
                </div>
              ))}
              <div className="col-span-2">
                <label className="label">Category</label>
                <select className="input" value={ex.category ?? ""} onChange={(e) => set("category", e.target.value)}>
                  <option value="">–</option>
                  {categories.map((c) => (
                    <option key={c}>{c}</option>
                  ))}
                </select>
              </div>
            </div>
          ) : (
            <div>
              <label className="label">Noise type</label>
              <select className="input" value={ex.noise_type ?? "info"} onChange={(e) => set("noise_type", e.target.value)}>
                {["promo", "otp", "reminder", "spam", "info"].map((o) => (
                  <option key={o}>{o}</option>
                ))}
              </select>
            </div>
          )}
          <div className="mt-4 flex items-center gap-2">
            <button className="btn-primary" disabled={busy} onClick={() => decide("approve")}>
              <Check className="h-4 w-4" /> Approve & commit
            </button>
            <button className="btn-danger" disabled={busy} onClick={() => decide("reject")}>
              <X className="h-4 w-4" /> Reject
            </button>
          </div>
          <div className="mt-2">
            <ErrorBox error={err} />
          </div>
        </div>
      </div>
    </div>
  );
}

export default function ReviewQueue({ onChange }: { onChange: () => void }) {
  const [items, setItems] = useState<Review[] | null>(null);
  const [cats, setCats] = useState<string[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [log, setLog] = useState<string[]>([]);

  const load = () =>
    api
      .reviews()
      .then(setItems)
      .catch((e) => setErr(e.message));
  useEffect(() => {
    load();
    api.categories().then(setCats).catch(() => undefined);
  }, []);

  return (
    <div>
      <PageHeader
        title="Review queue"
        subtitle="Extractions below the confidence threshold, or that failed validation, pause here (LangGraph interrupt). Approving resumes the same graph run and commits to the ledger."
      />
      <ErrorBox error={err} />
      {log.length > 0 && (
        <div className="mb-4 space-y-1">
          {log.map((l, i) => (
            <div key={i} className="rounded-lg bg-emerald-50 px-3 py-1.5 text-sm text-emerald-800">
              {l}
            </div>
          ))}
        </div>
      )}
      {!items && !err && <Spinner />}
      {items && items.length === 0 && <Empty title="Nothing to review">Every extraction cleared the confidence threshold.</Empty>}
      <div className="space-y-4">
        {items?.map((r) => (
          <ReviewCard
            key={r.id}
            r={r}
            categories={cats}
            onDone={(m) => {
              setLog((l) => [m, ...l].slice(0, 5));
              load();
              onChange();
            }}
          />
        ))}
      </div>
    </div>
  );
}
