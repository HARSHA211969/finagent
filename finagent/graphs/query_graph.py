"""Guarded text-to-SQL with a self-correction loop and grounded citations (LangGraph).

    plan (LLM) -> guard (sqlglot AST) -> execute (SQLite mode=ro) -> compute (Python) -> answer
         ^______________ error fed back, max 3 attempts ______________|

The LLM never does arithmetic. It writes a row-level query that returns `transaction_id` plus the
value column; Python computes the sum/avg/max/group and the answer cites the exact transaction ids.
"""
import json
import sqlite3
import time
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Callable, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from .. import config, db, llm
from ..schemas import QueryAnswer, QueryPlan
from ..sql_guard import SQLGuardError, validate_sql
from ..tracing import observe, span_metadata

SCHEMA_DOC = """SQLite view `ledger` (one row per transaction; the ONLY table you may query):
  transaction_id   INTEGER  -- primary key, MUST be selected in every query
  txn_date         TEXT     -- 'YYYY-MM-DD'
  merchant         TEXT     -- e.g. 'Swiggy', 'IRCTC', 'Ravi Teja'
  category         TEXT     -- one of: {cats}
  direction        TEXT     -- 'debit' (money out) | 'credit' (money in)
  status           TEXT     -- 'success' | 'failed' | 'pending'  (failed = declined / bounced, no money moved)
  txn_type         TEXT     -- payment|transfer|mandate|bill|booking|refund|cancellation|salary|atm
  gross_amount     REAL     -- billed amount before discounts / cancellation charges (rupees)
  amount           REAL     -- money that actually moved (rupees)
  effective_amount REAL     -- for debits: amount minus refunds/cancellations linked to it (rupees)
  refund_of_txn_id INTEGER  -- for refunds/cancellations: the debit they reverse
  is_spend         INTEGER  -- 1 for successful debits, else 0
  reference_id     TEXT"""

SYSTEM = """You turn questions about the user's money into a SQL query plan. Today is {today}.

{schema}

Rules:
- Return ONLY JSON: {{"sql": "...", "aggregation": "sum|count|avg|max|min|list|group_sum|group_count",
  "value_column": "<column holding the number to aggregate, or null for count/list/group_count>",
  "group_column": "<column for group_* aggregations, else null>", "label": "<short label for the result>"}}
- The SQL must return INDIVIDUAL ROWS (no SUM/COUNT/AVG/GROUP BY in SQL). Always select transaction_id,
  the value column, and the group column if any. Python does all the arithmetic.
- "Spend"/"spent"/"expense" = is_spend = 1, and use effective_amount (refunds already netted off).
- Money received / income / refunds = direction = 'credit' AND status = 'success', use amount.
- Failed/declined questions: status = 'failed'.
- Months: txn_date >= 'YYYY-MM-01' AND txn_date < first day of next month.
- Merchant names: use merchant LIKE '%name%' (case-insensitive in SQLite for ASCII).
- For "largest/smallest" use aggregation max/min over the rows; for "which category/merchant most" use group_sum.

Examples:
Q: How much did I spend on groceries in March 2026?
{{"sql": "SELECT transaction_id, effective_amount FROM ledger WHERE is_spend = 1 AND category = 'Groceries' AND txn_date >= '2026-03-01' AND txn_date < '2026-04-01'", "aggregation": "sum", "value_column": "effective_amount", "group_column": null, "label": "Groceries spend, March 2026"}}
Q: Which merchant did I pay the most last year?
{{"sql": "SELECT transaction_id, merchant, effective_amount FROM ledger WHERE is_spend = 1 AND txn_date >= '2025-01-01' AND txn_date < '2026-01-01'", "aggregation": "group_sum", "value_column": "effective_amount", "group_column": "merchant", "label": "Top merchant, 2025"}}"""


class QState(TypedDict, total=False):
    question: str
    provider: str
    attempts: int
    messages: list
    plan: dict
    sql: str
    error: str | None
    errors: list
    columns: list
    rows: list
    result: dict


def _fmt_inr(v: float) -> str:
    neg, v = v < 0, abs(v)
    whole, frac = f"{v:.2f}".split(".")
    if len(whole) > 3:  # Indian grouping: 1,23,45,678
        head, tail = whole[:-3], whole[-3:]
        head = ",".join([head[max(i - 2, 0):i] for i in range(len(head), 0, -2)][::-1])
        whole = f"{head},{tail}"
    return f"{'-' if neg else ''}₹{whole}.{frac}"


def build_query_graph(llm_fn: Callable[[list, str | None], dict]):
    def plan(s: QState):
        msgs = s.get("messages") or [
            {"role": "system", "content": SYSTEM.format(today=date.today().isoformat(),
                                                        schema=SCHEMA_DOC.format(cats=", ".join(config.CATEGORIES)))},
            {"role": "user", "content": s["question"]}]
        if s.get("error"):
            msgs = msgs + [{"role": "assistant", "content": json.dumps(s.get("plan") or {})},
                           {"role": "user", "content": f"That failed: {s['error']}\nReturn a corrected JSON plan."}]
        attempts = s.get("attempts", 0) + 1
        try:
            p = QueryPlan(**llm_fn(msgs, s.get("provider")))
            return {"plan": p.model_dump(), "messages": msgs, "attempts": attempts, "error": None}
        except (ValidationError, TypeError, ValueError, json.JSONDecodeError) as e:
            err = f"invalid plan JSON: {str(e)[:300]}"
            return {"plan": {}, "messages": msgs, "attempts": attempts, "error": err,
                    "errors": s.get("errors", []) + [err]}

    def guard(s: QState):
        if s.get("error"):
            return {}
        try:
            return {"sql": validate_sql(s["plan"]["sql"])}
        except SQLGuardError as e:
            return {"error": str(e), "errors": s.get("errors", []) + [str(e)]}

    def execute(s: QState):
        if s.get("error"):
            return {}
        p = s["plan"]
        try:
            conn = db.connect_ro()
            deadline = time.time() + 5
            conn.set_progress_handler(lambda: 1 if time.time() > deadline else 0, 10_000)  # abort slow queries
            cur = conn.execute(s["sql"])
            cols = [d[0] for d in cur.description]
            rows = cur.fetchmany(config.SQL_ROW_LIMIT + 1)
            conn.close()
        except sqlite3.Error as e:
            err = f"SQLite error: {e}"
            return {"error": err, "errors": s.get("errors", []) + [err]}
        need = ["transaction_id"] + [c for c in (p.get("value_column"), p.get("group_column")) if c]
        if p["aggregation"] in ("count", "list", "group_count"):
            need = [c for c in need if c != p.get("value_column")]
        missing = [c for c in need if c not in cols]
        err = None
        if missing:
            err = f"Result is missing required column(s) {missing}; returned {cols}. Select individual rows."
        elif len(rows) > config.SQL_ROW_LIMIT:
            err = f"Query returned more than {config.SQL_ROW_LIMIT} rows; add filters."
        if err:
            return {"error": err, "errors": s.get("errors", []) + [err]}
        return {"columns": cols, "rows": [list(r) for r in rows]}

    def compute(s: QState):
        p, cols, rows = s["plan"], s["columns"], s["rows"]
        idx = {c: i for i, c in enumerate(cols)}
        ids = [int(r[idx["transaction_id"]]) for r in rows]
        vcol, agg = p.get("value_column"), p["aggregation"]
        val = (lambda r: Decimal(str(r[idx[vcol]] or 0))) if vcol in idx else (lambda r: Decimal(0))
        res = {"value": None, "ids": ids, "groups": []}
        if agg == "sum":
            res["value"] = float(sum((val(r) for r in rows), Decimal(0)))
        elif agg == "count":
            res["value"] = len(rows)
        elif agg == "avg":
            res["value"] = float(sum((val(r) for r in rows), Decimal(0)) / len(rows)) if rows else 0.0
        elif agg in ("max", "min") and rows:
            best = (max if agg == "max" else min)(rows, key=val)
            res["value"], res["ids"] = float(val(best)), [int(best[idx["transaction_id"]])]
        elif agg in ("group_sum", "group_count"):
            g = defaultdict(lambda: [Decimal(0), []])
            for r in rows:
                key = r[idx[p["group_column"]]]
                g[key][0] += val(r) if agg == "group_sum" else 1
                g[key][1].append(int(r[idx["transaction_id"]]))
            groups = sorted(({"group": k, "value": float(v[0]), "transaction_ids": v[1]} for k, v in g.items()),
                            key=lambda x: -x["value"])
            res["groups"] = groups
            if groups:
                res["value"], res["ids"], res["top"] = groups[0]["value"], groups[0]["transaction_ids"], groups[0]["group"]
        return {"result": res}

    def route_err(next_node):
        def _r(s: QState):
            if not s.get("error"):
                return next_node
            return "plan" if s.get("attempts", 0) < config.SQL_MAX_ATTEMPTS else END
        return _r

    g = StateGraph(QState)
    for name, fn in [("plan", plan), ("guard", guard), ("execute", execute), ("compute", compute)]:
        g.add_node(name, fn)
    g.add_edge(START, "plan")
    g.add_conditional_edges("plan", route_err("guard"), ["guard", "plan", END])
    g.add_conditional_edges("guard", route_err("execute"), ["execute", "plan", END])
    g.add_conditional_edges("execute", route_err("compute"), ["compute", "plan", END])
    g.add_edge("compute", END)
    return g.compile()


def _default_llm(messages, provider):
    return llm.chat_json(messages, kind="sql", provider=provider, name="text_to_sql")["data"]


def _answer_text(question: str, plan: dict, res: dict) -> str:
    n, agg, label = len(res["ids"]), plan["aggregation"], plan.get("label") or "Result"
    if agg in ("group_sum", "group_count"):
        if not res["groups"]:
            return "No matching transactions."
        top = res["groups"][0]
        v = _fmt_inr(top["value"]) if agg == "group_sum" else f"{int(top['value'])} transactions"
        return f"{label}: {top['group']} ({v} across {len(top['transaction_ids'])} transactions)."
    if agg == "count":
        return f"{label}: {res['value']}."
    if agg == "list":
        return f"{label}: {n} matching transactions." if n else "No matching transactions."
    if not res["ids"] and agg in ("max", "min"):
        return "No matching transactions."
    suffix = "" if agg in ("max", "min") else f" across {n} transaction{'s' if n != 1 else ''}"
    return f"{label}: {_fmt_inr(res['value'] or 0)}{suffix}."


@observe(name="query_ledger")
def run_query(question: str, provider: str | None = None, llm_fn=None) -> QueryAnswer:
    graph = build_query_graph(llm_fn or _default_llm)
    out = graph.invoke({"question": question, "provider": provider or llm.active_provider(), "attempts": 0,
                        "errors": []}, {"recursion_limit": 25})
    span_metadata(attempts=out.get("attempts"), errors=len(out.get("errors", [])))
    if not out.get("result"):
        return QueryAnswer(question=question, ok=False, attempts=out.get("attempts", 0), errors=out.get("errors", []),
                           sql=out.get("sql") or (out.get("plan") or {}).get("sql"),
                           answer=f"I couldn't answer that after {out.get('attempts', 0)} attempts.")
    res, plan = out["result"], out["plan"]
    return QueryAnswer(question=question, answer=_answer_text(question, plan, res), value=res["value"],
                       groups=res["groups"], transaction_ids=res["ids"], sql=out["sql"],
                       attempts=out["attempts"], errors=out.get("errors", []))
