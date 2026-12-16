import { Code2, RotateCcw, Send, Sparkles } from "lucide-react";
import { useState } from "react";
import { api, fmtINR, type QueryAnswer } from "../api";
import { TxnTable } from "../components/TxnTable";
import { ErrorBox, PageHeader, Spinner } from "../components/ui";

const SUGGESTIONS = [
  "How much did I spend in total in October 2026?",
  "What is my net spend on train travel after cancellation refunds?",
  "How many of my transactions failed or were declined?",
  "Which category did I spend the most on in October 2026?",
  "What was my single largest expense in November 2026?",
  "How much have I spent at Swiggy overall?",
];

function AnswerCard({ a, onOpen }: { a: QueryAnswer; onOpen: (id: number) => void }) {
  const [showSql, setShowSql] = useState(false);
  return (
    <div className="card p-5">
      <div className="text-xs font-medium uppercase tracking-wide text-stone-500">{a.question}</div>
      <div className={`mt-2 text-lg font-semibold ${a.ok ? "text-stone-900" : "text-rose-700"}`}>{a.answer}</div>
      <div className="mt-2 flex flex-wrap items-center gap-3 text-xs text-stone-500">
        <span>
          Cited {a.transaction_ids.length} transaction{a.transaction_ids.length === 1 ? "" : "s"}
        </span>
        <span className={a.attempts > 1 ? "font-medium text-amber-700" : ""}>
          {a.attempts} attempt{a.attempts === 1 ? "" : "s"}
          {a.attempts > 1 && " (self-corrected)"}
        </span>
        {a.sql && (
          <button className="inline-flex items-center gap-1 text-emerald-700 hover:underline" onClick={() => setShowSql(!showSql)}>
            <Code2 className="h-3.5 w-3.5" /> {showSql ? "Hide" : "Show"} SQL
          </button>
        )}
      </div>
      {showSql && (
        <div className="mt-3 space-y-2">
          <pre className="overflow-x-auto rounded-lg bg-stone-900 p-3 font-mono text-xs text-stone-100">{a.sql}</pre>
          {a.errors.length > 0 && (
            <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
              <div className="mb-1 flex items-center gap-1 font-medium">
                <RotateCcw className="h-3.5 w-3.5" /> Errors fed back to the model
              </div>
              <ol className="list-decimal space-y-0.5 pl-5">
                {a.errors.map((e, i) => (
                  <li key={i}>{e}</li>
                ))}
              </ol>
            </div>
          )}
        </div>
      )}
      {a.groups.length > 1 && (
        <div className="mt-4 grid gap-1">
          {a.groups.slice(0, 8).map((g) => (
            <div key={g.group} className="flex items-center gap-3 text-sm">
              <div className="w-36 truncate text-stone-600">{g.group}</div>
              <div className="h-2 flex-1 rounded bg-stone-100">
                <div className="h-2 rounded bg-sky-600" style={{ width: `${(100 * g.value) / a.groups[0].value}%` }} />
              </div>
              <div className="w-28 text-right tabular-nums">{fmtINR(g.value)}</div>
            </div>
          ))}
        </div>
      )}
      {a.transactions.length > 0 && (
        <div className="mt-4">
          <div className="label">Evidence: the exact rows the answer was computed from</div>
          <TxnTable rows={a.transactions} onOpen={onOpen} />
        </div>
      )}
    </div>
  );
}

export default function Analyst({ onOpen, llmReady }: { onOpen: (id: number) => void; llmReady: boolean }) {
  const [q, setQ] = useState("");
  const [history, setHistory] = useState<QueryAnswer[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function ask(question: string) {
    if (!question.trim()) return;
    setBusy(true);
    setErr(null);
    try {
      const a = await api.query(question.trim());
      setHistory((h) => [a, ...h]);
      setQ("");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <PageHeader
        title="Natural-language analyst"
        subtitle="The model writes a row-level SQL plan; a guard + read-only SQLite run it; Python does the math and cites every transaction."
      />
      {!llmReady && (
        <div className="mb-4">
          <ErrorBox error="No LLM provider is configured. Add a cloud API key or an Ollama model in .env, then pick the provider at the top right." />
        </div>
      )}
      <form
        className="card flex items-center gap-2 p-2"
        onSubmit={(e) => {
          e.preventDefault();
          ask(q);
        }}
      >
        <Sparkles className="ml-2 h-4 w-4 text-emerald-600" />
        <input className="flex-1 bg-transparent px-1 py-1.5 text-sm outline-none" placeholder="Ask about your money…" value={q} onChange={(e) => setQ(e.target.value)} />
        <button className="btn-primary" disabled={busy || !q.trim()}>
          <Send className="h-4 w-4" /> Ask
        </button>
      </form>
      <div className="mt-3 flex flex-wrap gap-2">
        {SUGGESTIONS.map((s) => (
          <button key={s} className="rounded-full border border-stone-300 bg-white px-3 py-1 text-xs text-stone-600 hover:bg-stone-100" disabled={busy} onClick={() => ask(s)}>
            {s}
          </button>
        ))}
      </div>
      <div className="mt-5 space-y-4">
        {busy && <Spinner label="Planning SQL, checking it, running it…" />}
        <ErrorBox error={err} />
        {history.map((a, i) => (
          <AnswerCard key={history.length - i} a={a} onOpen={onOpen} />
        ))}
      </div>
    </div>
  );
}
