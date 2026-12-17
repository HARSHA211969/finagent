# FinAgent: an auditable money ledger built from Indian bank alerts

Turns UPI SMS, card alerts, Razorpay / Cashfree / Petpooja / IRCTC emails and PDF bank statements into an
**idempotent, reconciled ledger**, then answers questions about it with **guarded text-to-SQL that cites
every transaction it used**. Low-confidence extractions pause for **one-click human approval** (LangGraph
`interrupt()` + SQLite checkpoints). It ships as a FastAPI + React app and an **MCP server**, so Claude Desktop or
Cursor can query your ledger directly.

**Live demo: https://finagent-j9mw.onrender.com** (free tier: the first visit after 15 min idle takes about a minute to wake up; synthetic data only)

![Money flow](docs/money_flow.png)

> **Demo (60s):** `docs/demo.gif`, not recorded yet. Use the shot list at the bottom of this README.

## Why this is harder than "RAG over my bank SMS"

| Problem | What this project does |
|---|---|
| The same payment arrives twice (bank SMS + Razorpay receipt), or the same alert is re-synced | `UNIQUE(source_message_id)` plus a partial `UNIQUE(reference_id, direction, status)`. Re-running ingestion is a no-op. |
| Refunds and IRCTC cancellations make "spend" wrong | A deterministic reconciliation node links each credit to the debit it reverses (`refund_of_txn_id` foreign key). The `ledger` view nets refunds off. |
| Declined cards and bounced e-NACH mandates look like debits | Stored with `status = failed` (so "how many payments failed?" works) and excluded from spend. |
| Promos, OTPs and "due on" reminders contain rupee amounts | A noise filter runs before extraction: 100% noise rejection on both eval sets. |
| LLMs make up numbers | The LLM only writes a row-level SQL plan. Python does every sum/avg/max and returns the `transaction_id`s used. |
| An LLM-generated `DROP TABLE` | Two layers: a sqlglot AST guard (only `SELECT` on the `ledger` view) plus a SQLite connection opened `mode=ro`. |
| Guessing is worse than asking | Confidence below 0.85, or failed validation, means the graph pauses. Approving resumes the same run, even after a restart. |

## Architecture

```mermaid
flowchart LR
  subgraph Sources
    SMS[SMS paste / JSON export]
    GM[Gmail API / .eml / .mbox]
    PDF[PDF statements<br/>pdfplumber]
  end
  subgraph Ingest["Ingestion graph (LangGraph + SqliteSaver)"]
    N[normalize<br/>html2text] --> R[rules + noise filter]
    R -- "conf ≥ 0.85" --> V[Pydantic validate]
    R -- "conf < 0.85" --> L[LLM extract<br/>JSON + 1 repair] --> V
    V -- noise --> X[(discard)]
    V -- "low conf / invalid" --> H{{"human_review<br/>interrupt()"}}
    H -- approve --> REC
    V -- ok --> REC[reconcile<br/>refund ↔ debit]
    REC --> C[(commit)]
  end
  subgraph Store["SQLite ledger"]
    C --> T[(transactions<br/>UNIQUE source_message_id)]
    T --> LV[[ledger view<br/>refunds netted]]
  end
  subgraph Query["Text-to-SQL graph"]
    P[LLM plan] --> G[sqlglot guard] --> E[execute mode=ro] --> M[Python math<br/>+ cited ids]
    G -- error --> P
    E -- error --> P
  end
  Sources --> N
  LV --> E
  API[FastAPI] --> Ingest & Query
  UI[React: Sankey · Review queue · Analyst · Ledger] --> API
  MCP[MCP server<br/>sync_receipts · query_ledger · get_pending_reviews] --> Ingest & Query
  Ingest & Query -.traces.-> LF[(Langfuse)]
```

## Quick start

**Docker (one command)**

```bash
cp .env.example .env          # optional: add an LLM key; without one it runs rules-only
docker compose up --build     # UI + API → http://localhost:8000 · MCP → http://localhost:8001/mcp
```
Open **Ingest → Reset & load demo data** to load the 72-message golden set.
For local models: `docker compose --profile ollama up --build`, then `docker compose exec ollama ollama pull <model>`, then set `OLLAMA_*_MODEL` in `.env`.

**Local dev**

```bash
make install          # pip + npm
make api              # :8000
make web              # :5173 (proxies /api)
make test             # 44 tests, no network or keys needed
make eval-rules       # regression suite, rules only
```

**Claude Desktop / Cursor (MCP over stdio)**

```json
{
  "mcpServers": {
    "finagent": {
      "command": "python",
      "args": ["-m", "finagent.mcp_server"],
      "cwd": "/path/to/finagent-app",
      "env": { "LLM_PROVIDER": "cloud", "CLOUD_API_KEY": "...", "CLOUD_EXTRACT_MODEL": "...", "CLOUD_SQL_MODEL": "..." }
    }
  }
}
```
Then ask Claude: *"Sync the demo receipts, then tell me my net train-travel spend after cancellations."*

**Gmail (optional):** create a Google Cloud OAuth client of type *Desktop app*, enable the Gmail API and save the JSON as `secrets/gmail_credentials.json`. Run `python -c "from finagent.sources.email_source import gmail_service; gmail_service()"` once on your machine to grant read-only consent. The token is saved to `secrets/`, so Docker can reuse it.

## Data contracts (`finagent/schemas.py`)

`Extraction` is the single contract that rules, the LLM, the review UI and the MCP tools all produce. Pydantic v2 validators enforce:
- amounts are positive `Decimal`s ≤ ₹1 crore, `₹1,24,999.50` and `Rs.` forms are parsed, and `net_amount ≤ gross_amount`
- `gross` is the billed amount before discounts or cancellation charges; `net` is the money that moved
- refunds, cancellations and salary must be credits; bills, bookings, ATM withdrawals and mandates must be debits
- reference IDs are normalized (`[A-Z0-9_-/]{4,40}`), merchants must contain letters, and categories come from a fixed list
- noise must have a `noise_type` (`promo | otp | reminder | spam | info`)

Money is stored as **integer paise**. The `ledger` view exposes rupees.

## Benchmark

`python evals/run_eval.py --provider <none|cloud|ollama>`, then `--compare` prints this table.

| Setup | Field F1 (golden / **holdout**) | Noise rejection | Auto-commit precision (golden / holdout) | Text-to-SQL exec. accuracy (oracle / e2e) | p95 / message | Cost / 100 receipts |
|---|---|---|---|---|---|---|
| Rules only (no LLM) | 0.992 / **0.777** | 1.00 | 0.96 / 0.50 | n/a | 0.8 ms | $0 |
| Rules + Gemini fallback (`gemini-flash-lite-latest` extract, `gemini-flash-latest` SQL) | 0.989 / **0.931** | 1.00 | 0.95 / 0.57 | **1.00 (13/13)**¹ / **0.92 (12/13)**, all on the first attempt | <1 ms (LLM only on ~6% of msgs) | $0 (free tier) |
| Local quantized model via Ollama | *run `make eval-local`* | | | | | |

¹ Oracle run used `gemini-flash-lite-latest` for SQL too (the flash model's free daily quota was used up), so even the smaller model gets every question right when extraction is perfect.

Ledger checks (all setups): idempotent re-run ✅, cross-source duplicate caught ✅, refund-link accuracy 1.00.

**Takeaways:** the LLM fallback lifts field F1 on unseen formats from 0.78 to 0.93 while touching only the messages the rules are unsure about. The single end-to-end SQL miss ("money sent to friends") is an extraction error, not a SQL error: rules labelled a P2P payee as *Other* instead of *Transfers* (failure mode #2). Free-tier `429`s are retried with backoff, and if the LLM is still unavailable the message drops to human review instead of crashing ingestion.

**How to read it**
- **Golden set (72 messages):** `evals/golden_set.json`, made by `scripts/build_golden_set.py`. All of it is synthetic: UPI debits and credits in 4 bank formats, card spends and declines, failed UPI, e-mandates (success and failed), Razorpay receipts, refunds and failed AutoPay, Cashfree, Petpooja bills with discounts and GST, IRCTC bookings and cancellations (including an orphan), salary, ATM, 14 noise messages, 2 ambiguous alerts, 1 exact redelivery and 1 cross-source duplicate. It has 13 SQL questions with Python-computed answers and the transaction IDs that must be cited.
- **Holdout set (14 messages):** `evals/holdout_set.json`. These are formats the rules were **never tuned on** (Kotak, PNB, BOI, IDFC, Union Bank, Paytm, PhonePe, a Swiggy refund, a Zomato order, MakeMyTrip). The rules were written while looking at the golden set, so the golden F1 is optimistic. The holdout gap is the honest number, and it's the reason the LLM fallback exists.
- **Auto-commit precision** is the metric that matters most: the share of transactions saved *without* human review that were fully correct.
- **Text-to-SQL** is scored twice. On an *oracle* ledger built from ground truth, it isolates SQL quality. End to end, extraction errors carry into the answers. An answer counts only if both the value **and** the cited transaction IDs match.

## Known failure modes

1. **Rules don't generalize to unseen formats.** Holdout merchant accuracy is 36% and auto-commit precision is 50% with rules alone. Rule confidence is overconfident on formats it half-matches. *Mitigation:* the LLM fallback plus verification caps. *Next:* calibrate rule confidence on the holdout set, then tune a fresh holdout.
2. **Person vs merchant (P2P vs P2M).** "Ravi Teja credited" is categorized *Other* rather than *Transfers*, and is still auto-committed, because confidence doesn't account for category uncertainty.
3. **Refunds without a reference** fall back to matching on merchant + amount ≤ original + ≤60 days. With several similar payments to one merchant, this can link the wrong one. Refunds that *do* carry a reference that isn't in the ledger stay unlinked on purpose (an orphan test covers this).
4. **Cross-source dedupe needs a shared reference.** A bank SMS (RRN) and a merchant email that only shows an order ID will both be counted.
5. **LLM confidence is self-reported.** It's capped when the amount, merchant or reference can't be found verbatim in the text (a hallucinated reference ID → capped at 0.8 → human review), but it isn't calibrated.
6. **Dates assume Indian day-first order** (`04/10/26` = 4 Oct). Relative questions ("last month") depend on the server's date.
7. **PDFs:** only text PDFs with ruled tables. Scanned statements need OCR; for password-protected PDFs, pass `password=` to `from_pdf`.
8. **Single user, no auth.** Don't expose the API or MCP HTTP port to the internet.

## Project layout

```
finagent/
  schemas.py            Pydantic contracts (Extraction, RawMessage, QueryPlan, QueryAnswer)
  db.py                 SQLite ledger, constraints, ledger view, read-only connection
  sources/              sms · email_source (Gmail API, .eml, .mbox) · pdf_statement · golden
  extract/              rules (noise filter + templates + generic bank alerts) · llm_extract · merchants
  graphs/ingest_graph   LangGraph: normalize → rules → llm → validate → review(interrupt) → reconcile → commit
  graphs/query_graph    LangGraph: plan → guard → execute(ro) → compute, retry ≤ 3
  sql_guard.py          sqlglot AST firewall
  service.py            shared by API and MCP
  api.py · mcp_server.py
frontend/               React + TypeScript + Tailwind + Recharts (Sankey, review queue, analyst, ledger, ingest)
evals/                  golden_set.json · holdout_set.json · run_eval.py · results/
tests/                  44 tests (fake LLMs + a fake OpenAI server, no keys needed)
```

## 60-second demo shot list

1. (0–8s) Ingest → **Reset & load demo data**: 72 messages → 54 committed, 14 noise, 1 duplicate, 2 to review.
2. (8–20s) Money flow: Sankey from salary → categories → merchants. Point at the IRCTC cancellation netted inside Travel.
3. (20–32s) Review queue: an alert with no merchant → type "Landlord", choose Rent, then **Approve**. The badge drops to 1.
4. (32–48s) Analyst: *"What is my net spend on train travel after cancellation refunds?"* → ₹1,965.50 → **Show SQL** → evidence rows.
5. (48–60s) Claude Desktop with the MCP server: ask the same question and get the same cited answer.

Record with any screen recorder (or Loom), export a GIF and save it as `docs/demo.gif`.
