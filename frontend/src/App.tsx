import { Activity, BookOpenText, Bot, Inbox, Upload, Wallet } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, type Settings } from "./api";
import { TxnDrawer } from "./components/TxnDrawer";
import Analyst from "./pages/Analyst";
import Ingest from "./pages/Ingest";
import Ledger from "./pages/Ledger";
import MoneyFlow from "./pages/MoneyFlow";
import ReviewQueue from "./pages/ReviewQueue";

type Tab = "flow" | "review" | "analyst" | "ledger" | "ingest";

export default function App() {
  const [tab, setTab] = useState<Tab>("flow");
  const [settings, setSettings] = useState<Settings | null>(null);
  const [pending, setPending] = useState(0);
  const [version, setVersion] = useState(0);
  const [openId, setOpenId] = useState<number | null>(null);
  const [apiDown, setApiDown] = useState(false);

  const refresh = useCallback(() => {
    setVersion((v) => v + 1);
    api.reviews().then((r) => setPending(r.length)).catch(() => undefined);
  }, []);

  useEffect(() => {
    api
      .health()
      .then((s) => {
        setSettings(s);
        setApiDown(false);
      })
      .catch(() => setApiDown(true));
    refresh();
  }, [refresh]);

  const nav: { id: Tab; label: string; icon: typeof Activity; badge?: number }[] = [
    { id: "flow", label: "Money flow", icon: Activity },
    { id: "review", label: "Review queue", icon: Inbox, badge: pending },
    { id: "analyst", label: "Analyst", icon: Bot },
    { id: "ledger", label: "Ledger", icon: BookOpenText },
    { id: "ingest", label: "Ingest", icon: Upload },
  ];
  const llmReady = !!settings && settings.provider !== "none" && !!settings.providers[settings.provider]?.ready;

  return (
    <div className="flex min-h-screen">
      <aside className="hidden w-56 shrink-0 border-r border-stone-200 bg-white md:block">
        <div className="sticky top-0 flex h-screen flex-col p-4">
        <div className="mb-6 flex items-center gap-2">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-emerald-700 text-white">
            <Wallet className="h-4 w-4" />
          </div>
          <div>
            <div className="font-semibold leading-tight">FinAgent</div>
            <div className="text-xs text-stone-500">Indian money ledger</div>
          </div>
        </div>
        <nav className="space-y-1">
          {nav.map((n) => (
            <button
              key={n.id}
              onClick={() => setTab(n.id)}
              className={`flex w-full items-center gap-2 rounded-lg px-3 py-2 text-sm ${tab === n.id ? "bg-emerald-50 font-medium text-emerald-800" : "text-stone-600 hover:bg-stone-100"}`}
            >
              <n.icon className="h-4 w-4" /> {n.label}
              {!!n.badge && <span className="ml-auto rounded-full bg-amber-500 px-1.5 text-xs font-semibold text-white">{n.badge}</span>}
            </button>
          ))}
        </nav>
        <div className="mt-auto space-y-2 text-xs text-stone-500">
          <div className="flex items-center justify-between">
            <span>Langfuse</span>
            <span className={settings?.langfuse ? "text-emerald-700" : ""}>{settings?.langfuse ? "tracing" : "off"}</span>
          </div>
          <div className="flex items-center justify-between">
            <span>Review below</span>
            <span>{settings?.review_threshold ?? "–"}</span>
          </div>
        </div>
        </div>
      </aside>

      <div className="flex-1">
        <header className="sticky top-0 z-30 flex items-center justify-between gap-3 border-b border-stone-200 bg-stone-50/90 px-6 py-3 backdrop-blur">
          <div className="flex gap-1 md:hidden">
            {nav.map((n) => (
              <button key={n.id} onClick={() => setTab(n.id)} className={`rounded-lg p-2 ${tab === n.id ? "bg-emerald-100" : ""}`} aria-label={n.label}>
                <n.icon className="h-4 w-4" />
              </button>
            ))}
          </div>
          <div className="hidden text-sm text-stone-500 md:block">Synthetic demo data · nothing leaves your machine except LLM calls you configure</div>
          <div className="flex items-center gap-2 text-sm">
            <span className="text-stone-500">LLM</span>
            <select
              className="input w-40"
              value={settings?.provider ?? "none"}
              onChange={(e) => api.setProvider(e.target.value).then(setSettings)}
            >
              <option value="none">Rules only</option>
              {settings &&
                Object.entries(settings.providers).map(([name, p]) => (
                  <option key={name} value={name} disabled={!p.ready}>
                    {name === "ollama" ? "Ollama (local)" : "Cloud API"}
                    {p.ready ? ` · ${p.extract_model}` : " (not configured)"}
                  </option>
                ))}
            </select>
          </div>
        </header>
        <main className="mx-auto max-w-6xl p-6">
          {apiDown && (
            <div className="mb-4 rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">
              Can't reach the API. Start it with <code className="font-mono">uvicorn finagent.api:app --port 8000</code>.
            </div>
          )}
          {tab === "flow" && <MoneyFlow key={version} />}
          {tab === "review" && <ReviewQueue onChange={refresh} />}
          {tab === "analyst" && <Analyst onOpen={setOpenId} llmReady={llmReady} />}
          {tab === "ledger" && <Ledger onOpen={setOpenId} version={version} />}
          {tab === "ingest" && <Ingest settings={settings} onChange={refresh} />}
        </main>
      </div>
      <TxnDrawer id={openId} onClose={() => setOpenId(null)} onOpen={setOpenId} />
    </div>
  );
}
