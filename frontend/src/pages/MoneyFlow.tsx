import { useEffect, useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Layer, Legend, Rectangle, ResponsiveContainer, Sankey, Tooltip, XAxis, YAxis } from "recharts";
import { api, fmtINR, type SankeyData, type Summary } from "../api";
import { Empty, ErrorBox, Kpi, PageHeader, Spinner } from "../components/ui";

const KIND_COLOR: Record<string, string> = {
  income: "#047857",
  hub: "#44403c",
  category: "#0369a1",
  merchant: "#a8a29e",
  saved: "#65a30d",
};

type Range = { label: string; start?: string; end?: string };

function monthRange(m: string): Range {
  const [y, mo] = m.split("-").map(Number);
  const last = new Date(y, mo, 0).getDate();
  const label = new Date(y, mo - 1, 1).toLocaleDateString("en-IN", { month: "short", year: "numeric" });
  return { label, start: `${m}-01`, end: `${m}-${String(last).padStart(2, "0")}` };
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function SankeyNode(props: any) {
  const { x, y, width, height, payload, containerWidth } = props;
  const right = x + width + 6 > containerWidth - 160;
  const color = KIND_COLOR[payload.kind] ?? "#78716c";
  return (
    <Layer>
      <Rectangle x={x} y={y} width={width} height={Math.max(height, 2)} fill={color} radius={2} />
      <text
        x={right ? x - 6 : x + width + 6}
        y={y + height / 2}
        textAnchor={right ? "end" : "start"}
        dominantBaseline="middle"
        className="fill-stone-700"
        fontSize={11}
      >
        {payload.name} <tspan className="fill-stone-400">{fmtINR(payload.value, true)}</tspan>
      </text>
    </Layer>
  );
}

export default function MoneyFlow() {
  const [summary, setSummary] = useState<Summary | null>(null);
  const [sankey, setSankey] = useState<SankeyData | null>(null);
  const [range, setRange] = useState<Range>({ label: "All time" });
  const [err, setErr] = useState<string | null>(null);
  const [allMonths, setAllMonths] = useState<string[]>([]);

  useEffect(() => {
    api.summary().then((s) => setAllMonths(s.monthly.map((m) => m.month))).catch(() => undefined);
  }, []);

  useEffect(() => {
    setErr(null);
    Promise.all([api.summary(range.start, range.end), api.sankey(range.start, range.end)])
      .then(([s, k]) => {
        setSummary(s);
        setSankey(k);
      })
      .catch((e) => setErr(e.message));
  }, [range]);

  const ranges = useMemo(() => [{ label: "All time" }, ...allMonths.map(monthRange)], [allMonths]);

  return (
    <div>
      <PageHeader
        title="Money flow"
        subtitle="Where money came from and where it went. Refunds are netted against the original payment; failed and declined transactions are excluded."
        actions={ranges.map((r) => (
          <button key={r.label} className={r.label === range.label ? "btn-primary" : "btn-ghost"} onClick={() => setRange(r)}>
            {r.label}
          </button>
        ))}
      />
      <ErrorBox error={err} />
      {!summary && !err && <Spinner />}
      {summary && summary.txns === 0 && (
        <Empty title="No transactions yet">Go to Ingest and load the demo data, paste SMS alerts, or upload receipts and statements.</Empty>
      )}
      {summary && summary.txns > 0 && (
        <div className="space-y-5">
          <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
            <Kpi label="Spent" value={fmtINR(summary.spent, true)} hint="after refunds" />
            <Kpi label="Income" value={fmtINR(summary.income, true)} tone="emerald" />
            <Kpi label="Refunds back" value={fmtINR(summary.refunds, true)} tone="sky" />
            <Kpi label="Failed / declined" value={summary.failed} tone="rose" hint="not counted as spend" />
            <Kpi label="Saved" value={fmtINR(summary.income - summary.spent, true)} tone={summary.income >= summary.spent ? "emerald" : "rose"} />
          </div>

          <div className="card p-4">
            <div className="mb-2 text-sm font-medium text-stone-700">Income → spending categories → top merchants</div>
            {sankey && sankey.links.length > 0 ? (
              <div className="h-[560px]">
                <ResponsiveContainer width="100%" height="100%">
                  <Sankey
                    data={sankey}
                    node={<SankeyNode />}
                    nodePadding={14}
                    nodeWidth={10}
                    margin={{ top: 10, right: 160, bottom: 10, left: 10 }}
                    link={{ stroke: "#d6d3d1", strokeOpacity: 0.55 }}
                    iterations={64}
                  >
                    <Tooltip formatter={(v: number) => fmtINR(v)} />
                  </Sankey>
                </ResponsiveContainer>
              </div>
            ) : (
              <div className="text-sm text-stone-500">Not enough data in this range.</div>
            )}
          </div>

          <div className="grid gap-5 md:grid-cols-2">
            <div className="card p-4">
              <div className="mb-2 text-sm font-medium text-stone-700">Spend by category</div>
              <div className="h-96">
                <ResponsiveContainer>
                  <BarChart data={summary.by_category} layout="vertical" margin={{ left: 30 }}>
                    <CartesianGrid horizontal={false} stroke="#e7e5e4" />
                    <XAxis type="number" tickFormatter={(v) => fmtINR(v, true)} fontSize={11} />
                    <YAxis type="category" dataKey="category" width={100} fontSize={11} interval={0} />
                    <Tooltip formatter={(v: number) => fmtINR(v)} />
                    <Bar dataKey="total" fill="#0369a1" radius={[0, 3, 3, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>
            <div className="card p-4">
              <div className="mb-2 text-sm font-medium text-stone-700">Monthly income vs spend</div>
              <div className="h-72">
                <ResponsiveContainer>
                  <BarChart data={summary.monthly}>
                    <CartesianGrid vertical={false} stroke="#e7e5e4" />
                    <XAxis dataKey="month" fontSize={11} />
                    <YAxis tickFormatter={(v) => fmtINR(v, true)} fontSize={11} width={80} />
                    <Tooltip formatter={(v: number) => fmtINR(v)} />
                    <Legend />
                    <Bar dataKey="income" fill="#047857" radius={[3, 3, 0, 0]} />
                    <Bar dataKey="spent" fill="#a8a29e" radius={[3, 3, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
