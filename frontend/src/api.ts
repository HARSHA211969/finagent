export type Txn = {
  transaction_id: number;
  txn_date: string;
  merchant: string;
  category: string;
  direction: "debit" | "credit";
  status: "success" | "failed" | "pending";
  txn_type: string;
  gross_amount: number;
  amount: number;
  effective_amount: number;
  refund_of_txn_id: number | null;
  is_spend: number;
  reference_id: string | null;
};

export type TxnDetail = Txn & {
  source_message_id: string;
  confidence_score: number;
  extractor: string;
  approved_by: string;
  original_reference_id: string | null;
  source: string;
  sender: string;
  subject: string;
  received_at: string;
  body: string;
  refunds: Txn[];
};

export type Extraction = {
  is_transaction: boolean;
  noise_type?: string | null;
  merchant?: string | null;
  gross_amount?: string | null;
  net_amount?: string | null;
  direction?: string | null;
  status?: string | null;
  txn_type?: string | null;
  reference_id?: string | null;
  original_reference_id?: string | null;
  txn_date?: string | null;
  category?: string | null;
  confidence_score?: number;
};

export type Review = {
  id: number;
  source_message_id: string;
  reason: string;
  created_at: string;
  source: string;
  sender: string;
  subject: string;
  body: string;
  received_at: string;
  extraction: Extraction;
};

export type Summary = {
  spent: number;
  income: number;
  refunds: number;
  failed: number;
  txns: number;
  pending_reviews: number;
  by_category: { category: string; total: number; txns: number }[];
  monthly: { month: string; spent: number; income: number }[];
  messages: Record<string, number>;
};

export type SankeyData = {
  nodes: { name: string; kind: string }[];
  links: { source: number; target: number; value: number }[];
  total_in: number;
  total_out: number;
};

export type QueryAnswer = {
  question: string;
  answer: string;
  value: number | null;
  groups: { group: string; value: number; transaction_ids: number[] }[];
  transaction_ids: number[];
  sql: string | null;
  attempts: number;
  errors: string[];
  ok: boolean;
  transactions: Txn[];
};

export type Settings = {
  provider: string;
  providers: Record<string, { ready: boolean; extract_model: string; sql_model: string; base_url: string | null }>;
  review_threshold: number;
  gmail_configured: boolean;
  langfuse: boolean;
};

export type IngestStats = Record<string, number | Record<string, number> | null>;

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init);
  if (!res.ok) {
    let msg = res.statusText;
    try {
      msg = (await res.json()).detail ?? msg;
    } catch {
      /* not json */
    }
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return res.json();
}

const json = (body: unknown, method = "POST"): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

const qs = (p: Record<string, string | number | undefined | null>) => {
  const s = new URLSearchParams();
  Object.entries(p).forEach(([k, v]) => v !== undefined && v !== null && v !== "" && s.set(k, String(v)));
  const out = s.toString();
  return out ? `?${out}` : "";
};

export const api = {
  health: () => req<Settings & { ok: boolean }>("/api/health"),
  setProvider: (provider: string) => req<Settings>("/api/settings/provider", json({ provider }, "PUT")),
  categories: () => req<string[]>("/api/categories"),
  summary: (start?: string, end?: string) => req<Summary>(`/api/summary${qs({ start, end })}`),
  sankey: (start?: string, end?: string) => req<SankeyData>(`/api/sankey${qs({ start, end })}`),
  transactions: (p: Record<string, string | number | undefined>) =>
    req<{ total: number; rows: Txn[] }>(`/api/transactions${qs(p)}`),
  transaction: (id: number) => req<TxnDetail>(`/api/transactions/${id}`),
  messages: (outcome?: string) =>
    req<{ source_message_id: string; source: string; sender: string; subject: string; received_at: string; outcome: string; detail: string | null }[]>(
      `/api/messages${qs({ outcome })}`,
    ),
  reviews: () => req<Review[]>("/api/reviews"),
  decide: (id: number, action: "approve" | "reject", edits?: Partial<Extraction>) =>
    req<{ outcome: string; txn_id: number | null }>(`/api/reviews/${id}`, json({ action, edits })),
  query: (question: string) => req<QueryAnswer>("/api/query", json({ question })),
  ingestSms: (text: string) => req<IngestStats>("/api/ingest/sms", json({ text })),
  ingestFiles: (files: File[]) => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    return req<IngestStats>("/api/ingest/files", { method: "POST", body: fd });
  },
  ingestGmail: (query?: string) => req<IngestStats>("/api/ingest/gmail", json({ query, max_results: 100 })),
  resetDemo: () => req<IngestStats>("/api/demo/reset", { method: "POST" }),
};

const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 });
const inr0 = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });
export const fmtINR = (v: number | null | undefined, whole = false) =>
  v === null || v === undefined ? "–" : (whole ? inr0 : inr).format(v);
export const fmtDate = (d: string) =>
  new Date(d + (d.length === 10 ? "T00:00:00" : "")).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" });
