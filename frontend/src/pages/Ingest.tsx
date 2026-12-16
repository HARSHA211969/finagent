import { Database, FileUp, Mail, MessageSquareText, RefreshCw } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, fmtDate, type IngestStats, type Settings } from "../api";
import { Badge, ErrorBox, PageHeader } from "../components/ui";

const SAMPLE = `Sent Rs.412.00
From HDFC Bank A/C *4521
To Swiggy
On 02/12/26
Ref 640011223344
Not You?

Dear UPI user A/C X4521 debited by 96.00 on date 03Dec26 trf to RAPIDO Refno 640022334455. If not u? call 1800111109. -SBI

Get FLAT Rs.125 OFF on your next order! Use code TREAT125. T&C

Rs 1,500.00 debited from a/c **4521 on 04-12-26. Avl bal Rs 18,230.00`;

function Stats({ s }: { s: IngestStats }) {
  const keys = ["received", "committed", "duplicate", "noise", "pending_review", "already_seen", "rejected", "invalid"];
  return (
    <div className="flex flex-wrap gap-2 text-sm">
      {keys
        .filter((k) => typeof s[k] === "number")
        .map((k) => (
          <span key={k} className="rounded-lg bg-stone-100 px-2 py-1">
            {k.replace("_", " ")}: <b>{s[k] as number}</b>
          </span>
        ))}
      {typeof s.p95_ms === "number" && <span className="rounded-lg bg-stone-100 px-2 py-1">p95: <b>{s.p95_ms} ms</b></span>}
    </div>
  );
}

export default function Ingest({ settings, onChange }: { settings: Settings | null; onChange: () => void }) {
  const [text, setText] = useState(SAMPLE);
  const [result, setResult] = useState<{ label: string; stats: IngestStats } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [log, setLog] = useState<Awaited<ReturnType<typeof api.messages>>>([]);
  const [filter, setFilter] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);

  const loadLog = () => api.messages(filter || undefined).then(setLog).catch(() => undefined);
  useEffect(() => {
    loadLog();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filter]);

  async function run(label: string, fn: () => Promise<IngestStats>) {
    setBusy(label);
    setErr(null);
    try {
      setResult({ label, stats: await fn() });
      onChange();
      loadLog();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  return (
    <div>
      <PageHeader
        title="Ingest"
        subtitle="Every source runs through the same LangGraph pipeline. Re-sending the same message is a no-op (idempotent ledger)."
        actions={
          <button className="btn-ghost" disabled={!!busy} onClick={() => confirm("Wipe the ledger and reload the 72-message golden demo set?") && run("Demo data", api.resetDemo)}>
            <Database className="h-4 w-4" /> Reset & load demo data
          </button>
        }
      />
      <ErrorBox error={err} />
      {result && (
        <div className="card mb-4 p-4">
          <div className="mb-2 text-sm font-medium">Last run: {result.label}</div>
          <Stats s={result.stats} />
        </div>
      )}
      <div className="grid gap-4 md:grid-cols-3">
        <div className="card p-4 md:col-span-2">
          <div className="mb-2 flex items-center gap-2 font-medium">
            <MessageSquareText className="h-4 w-4 text-emerald-700" /> Paste SMS alerts
          </div>
          <p className="mb-2 text-xs text-stone-500">Separate messages with a blank line.</p>
          <textarea className="input h-56 font-mono text-xs" value={text} onChange={(e) => setText(e.target.value)} />
          <button className="btn-primary mt-2" disabled={!!busy || !text.trim()} onClick={() => run("SMS", () => api.ingestSms(text))}>
            {busy === "SMS" ? <RefreshCw className="h-4 w-4 animate-spin" /> : null} Ingest SMS
          </button>
        </div>
        <div className="space-y-4">
          <div className="card p-4">
            <div className="mb-2 flex items-center gap-2 font-medium">
              <FileUp className="h-4 w-4 text-emerald-700" /> Upload files
            </div>
            <p className="mb-3 text-xs text-stone-500">.eml / .mbox receipts, .pdf bank statements, .json SMS exports, .txt SMS dumps.</p>
            <input
              ref={fileRef}
              type="file"
              multiple
              accept=".eml,.mbox,.pdf,.json,.txt"
              className="block w-full text-sm file:mr-3 file:rounded-lg file:border-0 file:bg-stone-100 file:px-3 file:py-1.5 file:text-sm"
            />
            <button
              className="btn-primary mt-3"
              disabled={!!busy}
              onClick={() => {
                const files = Array.from(fileRef.current?.files ?? []);
                if (files.length) run(`${files.length} file(s)`, () => api.ingestFiles(files));
              }}
            >
              Upload & ingest
            </button>
          </div>
          <div className="card p-4">
            <div className="mb-2 flex items-center gap-2 font-medium">
              <Mail className="h-4 w-4 text-emerald-700" /> Gmail
            </div>
            <p className="mb-3 text-xs text-stone-500">
              {settings?.gmail_configured ? "Read-only OAuth. Pulls receipts and bank alerts from the last 90 days." : "Add your OAuth client JSON at secrets/gmail_credentials.json to enable (see README)."}
            </p>
            <button className="btn-ghost" disabled={!!busy || !settings?.gmail_configured} onClick={() => run("Gmail", () => api.ingestGmail())}>
              Sync Gmail
            </button>
          </div>
        </div>
      </div>

      <div className="mt-6">
        <div className="mb-2 flex items-center justify-between">
          <div className="text-sm font-medium">Message log</div>
          <select className="input w-48" value={filter} onChange={(e) => setFilter(e.target.value)}>
            <option value="">All outcomes</option>
            {["committed", "noise", "duplicate", "pending_review", "rejected", "invalid"].map((o) => (
              <option key={o}>{o}</option>
            ))}
          </select>
        </div>
        <div className="card max-h-96 overflow-auto">
          <table className="min-w-full divide-y divide-stone-200">
            <thead className="sticky top-0 bg-stone-50">
              <tr>
                <th className="th">Received</th>
                <th className="th">Source</th>
                <th className="th">Sender / subject</th>
                <th className="th">Outcome</th>
                <th className="th">Detail</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-stone-100">
              {log.map((m) => (
                <tr key={m.source_message_id}>
                  <td className="td whitespace-nowrap">{fmtDate(m.received_at)}</td>
                  <td className="td">{m.source}</td>
                  <td className="td max-w-xs truncate">{m.subject || m.sender}</td>
                  <td className="td">
                    <Badge>{m.outcome}</Badge>
                  </td>
                  <td className="td max-w-xs truncate text-xs text-stone-500">{m.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
