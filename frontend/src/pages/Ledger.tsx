import { Search } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type Txn } from "../api";
import { TxnTable } from "../components/TxnTable";
import { Empty, ErrorBox, PageHeader, Spinner } from "../components/ui";

export default function Ledger({ onOpen, version }: { onOpen: (id: number) => void; version: number }) {
  const [rows, setRows] = useState<Txn[] | null>(null);
  const [total, setTotal] = useState(0);
  const [cats, setCats] = useState<string[]>([]);
  const [f, setF] = useState({ q: "", category: "", status: "", start: "", end: "" });
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    api.categories().then(setCats).catch(() => undefined);
  }, []);

  useEffect(() => {
    const t = setTimeout(() => {
      api
        .transactions({ ...f, limit: 500 })
        .then((r) => {
          setRows(r.rows);
          setTotal(r.total);
        })
        .catch((e) => setErr(e.message));
    }, 200);
    return () => clearTimeout(t);
  }, [f, version]);

  return (
    <div>
      <PageHeader title="Ledger" subtitle={`${total} transactions. Click a row to see the source message, extractor, confidence and refund links.`} />
      <div className="card mb-4 grid gap-3 p-3 md:grid-cols-5">
        <div className="relative md:col-span-2">
          <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-stone-400" />
          <input className="input pl-8" placeholder="Merchant or reference id" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
        </div>
        <select className="input" value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}>
          <option value="">All categories</option>
          {cats.map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
        <select className="input" value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}>
          <option value="">Any status</option>
          <option>success</option>
          <option>failed</option>
          <option>pending</option>
        </select>
        <div className="flex gap-2">
          <input type="date" className="input" value={f.start} onChange={(e) => setF({ ...f, start: e.target.value })} aria-label="From" />
          <input type="date" className="input" value={f.end} onChange={(e) => setF({ ...f, end: e.target.value })} aria-label="To" />
        </div>
      </div>
      <ErrorBox error={err} />
      {!rows && !err && <Spinner />}
      {rows && rows.length === 0 && <Empty title="No matching transactions" />}
      {rows && rows.length > 0 && <TxnTable rows={rows} onOpen={onOpen} />}
    </div>
  );
}
