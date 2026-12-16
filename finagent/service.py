"""Application service layer shared by the FastAPI app and the MCP server."""
import json
from collections import defaultdict
from pathlib import Path

from . import config, db, llm
from .graphs.ingest_graph import ingest, resolve_review
from .graphs.query_graph import run_query
from .sources import email_source, pdf_statement, sms
from .sources.golden import golden_messages
from .tracing import flush

LEDGER_COLS = ("transaction_id, txn_date, merchant, category, direction, status, txn_type, gross_amount, amount, "
               "effective_amount, refund_of_txn_id, is_spend, reference_id")


def _summarize(stats: dict) -> dict:
    lat = sorted(stats.pop("latencies", []))
    stats["p95_ms"] = round(lat[int(0.95 * (len(lat) - 1))] * 1000, 1) if lat else None
    flush()
    return stats


# ---------------------------------------------------------------- sync / ingest
def sync(source: str, text: str | None = None, path: str | None = None, data: bytes | None = None,
         filename: str = "", query: str | None = None, max_results: int = 100) -> dict:
    """source: golden | sms | sms_json | eml | mbox | pdf | gmail."""
    if source == "golden":
        msgs = golden_messages()
    elif source == "sms":
        msgs = sms.from_text(text or "")
    elif source == "sms_json":
        msgs = sms.from_json(text or "[]")
    elif source == "eml":
        m = email_source.from_eml_bytes(data if data is not None else Path(path).read_bytes())
        msgs = [m] if m else []
    elif source == "mbox":
        msgs = email_source.from_mbox(path)
    elif source == "pdf":
        msgs = pdf_statement.from_pdf(path)
    elif source == "gmail":
        msgs = email_source.from_gmail(query, max_results)
    else:
        raise ValueError(f"unknown source '{source}'")
    return _summarize(ingest(msgs))


def reset_demo(load_golden: bool = True) -> dict:
    db.init_db()
    db.reset_db()
    if config.CHECKPOINT_PATH.exists():  # old review threads would point at deleted rows
        import sqlite3
        with sqlite3.connect(config.CHECKPOINT_PATH) as c:
            for t in ("checkpoints", "writes"):
                try:
                    c.execute(f"DELETE FROM {t}")
                except sqlite3.OperationalError:
                    pass
    return sync("golden") if load_golden else {"ok": True}


# ---------------------------------------------------------------- reviews
def pending_reviews() -> list[dict]:
    return db.pending_reviews()


def resolve(review_id: int, action: str, edits: dict | None = None) -> dict:
    if action not in ("approve", "reject"):
        raise ValueError("action must be approve or reject")
    out = resolve_review(review_id, action, edits)
    flush()
    return out


# ---------------------------------------------------------------- ledger
def transactions(start: str | None = None, end: str | None = None, category: str | None = None,
                 q: str | None = None, status: str | None = None, ids: list[int] | None = None,
                 limit: int = 200, offset: int = 0) -> dict:
    where, params = ["1=1"], []
    if start:
        where.append("txn_date >= ?"); params.append(start)  # noqa: E702
    if end:
        where.append("txn_date <= ?"); params.append(end)  # noqa: E702
    if category:
        where.append("category = ?"); params.append(category)  # noqa: E702
    if status:
        where.append("status = ?"); params.append(status)  # noqa: E702
    if q:
        where.append("(merchant LIKE ? OR reference_id LIKE ?)"); params += [f"%{q}%", f"%{q}%"]  # noqa: E702
    if ids:
        where.append(f"transaction_id IN ({','.join('?' * len(ids))})"); params += list(ids)  # noqa: E702
    w = " AND ".join(where)
    total = db.rows(f"SELECT count(*) n FROM ledger WHERE {w}", params)[0]["n"]
    rows = db.rows(f"SELECT {LEDGER_COLS} FROM ledger WHERE {w} ORDER BY txn_date DESC, transaction_id DESC "
                   f"LIMIT ? OFFSET ?", params + [limit, offset])
    return {"total": total, "rows": rows}


def transaction_detail(txn_id: int) -> dict | None:
    r = db.rows(f"SELECT {LEDGER_COLS} FROM ledger WHERE transaction_id = ?", (txn_id,))
    if not r:
        return None
    meta = db.rows("""SELECT t.source_message_id, t.confidence_score, t.extractor, t.approved_by, t.original_reference_id,
                             m.source, m.sender, m.subject, m.received_at, m.body
                      FROM transactions t JOIN messages m USING (source_message_id) WHERE t.id = ?""", (txn_id,))[0]
    refunds = db.rows(f"SELECT {LEDGER_COLS} FROM ledger WHERE refund_of_txn_id = ?", (txn_id,))
    return {**r[0], **meta, "refunds": refunds}


def messages(outcome: str | None = None, limit: int = 200) -> list[dict]:
    sql = "SELECT source_message_id, source, sender, subject, received_at, outcome, detail FROM messages"
    params = []
    if outcome:
        sql += " WHERE outcome = ?"
        params.append(outcome)
    return db.rows(sql + " ORDER BY received_at DESC LIMIT ?", params + [limit])


def summary(start: str | None = None, end: str | None = None) -> dict:
    w, p = "WHERE 1=1", []
    if start:
        w += " AND txn_date >= ?"; p.append(start)  # noqa: E702
    if end:
        w += " AND txn_date <= ?"; p.append(end)  # noqa: E702
    tot = db.rows(f"""SELECT
        COALESCE(SUM(CASE WHEN is_spend = 1 THEN effective_amount END), 0) AS spent,
        COALESCE(SUM(CASE WHEN direction = 'credit' AND status = 'success' AND txn_type NOT IN ('refund','cancellation')
                          THEN amount END), 0) AS income,
        COALESCE(SUM(CASE WHEN direction = 'credit' AND txn_type IN ('refund','cancellation') THEN amount END), 0) AS refunds,
        SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed,
        COUNT(*) AS txns FROM ledger {w}""", p)[0]
    by_cat = db.rows(f"""SELECT category, ROUND(SUM(effective_amount), 2) AS total, COUNT(*) AS txns FROM ledger
                         {w} AND is_spend = 1 GROUP BY category HAVING total > 0 ORDER BY total DESC""", p)
    monthly = db.rows(f"""SELECT substr(txn_date, 1, 7) AS month,
        ROUND(SUM(CASE WHEN is_spend = 1 THEN effective_amount ELSE 0 END), 2) AS spent,
        ROUND(SUM(CASE WHEN direction = 'credit' AND status = 'success' AND txn_type NOT IN ('refund','cancellation')
                       THEN amount ELSE 0 END), 2) AS income
        FROM ledger {w} GROUP BY month ORDER BY month""", p)
    counts = {r["outcome"]: r["n"] for r in db.rows("SELECT outcome, COUNT(*) n FROM messages GROUP BY outcome")}
    return {**{k: round(v, 2) if isinstance(v, float) else v for k, v in tot.items()},
            "by_category": by_cat, "monthly": monthly, "messages": counts,
            "pending_reviews": counts.get("pending_review", 0)}


def sankey(start: str | None = None, end: str | None = None, top_merchants: int = 3) -> dict:
    """Income sources -> Inflow -> spending categories -> top merchants (+ Saved)."""
    w, p = "WHERE 1=1", []
    if start:
        w += " AND txn_date >= ?"; p.append(start)  # noqa: E702
    if end:
        w += " AND txn_date <= ?"; p.append(end)  # noqa: E702
    inc = db.rows(f"""SELECT merchant, ROUND(SUM(amount), 2) v FROM ledger {w} AND direction = 'credit'
                      AND status = 'success' AND txn_type NOT IN ('refund','cancellation') GROUP BY merchant
                      ORDER BY v DESC""", p)
    spend = db.rows(f"""SELECT category, merchant, ROUND(SUM(effective_amount), 2) v FROM ledger {w} AND is_spend = 1
                        GROUP BY category, merchant HAVING v > 0""", p)
    nodes, index, links = [], {}, []

    def node(name, kind):
        key = f"{kind}:{name}"
        if key not in index:
            index[key] = len(nodes)
            nodes.append({"name": name, "kind": kind})
        return index[key]

    hub = node("Inflow", "hub")
    for r in inc[:5]:
        links.append({"source": node(r["merchant"], "income"), "target": hub, "value": r["v"]})
    if len(inc) > 5:
        links.append({"source": node("Other income", "income"), "target": hub, "value": round(sum(r["v"] for r in inc[5:]), 2)})
    by_cat = defaultdict(list)
    for r in spend:
        by_cat[r["category"]].append(r)
    total_out = 0.0
    for cat, items in sorted(by_cat.items(), key=lambda kv: -sum(i["v"] for i in kv[1])):
        cv = round(sum(i["v"] for i in items), 2)
        total_out += cv
        c = node(cat, "category")
        links.append({"source": hub, "target": c, "value": cv})
        items.sort(key=lambda i: -i["v"])
        for it in items[:top_merchants]:
            links.append({"source": c, "target": node(it["merchant"], "merchant"), "value": it["v"]})
        rest = round(sum(i["v"] for i in items[top_merchants:]), 2)
        if rest > 0:
            links.append({"source": c, "target": node(f"Other {cat}", "merchant"), "value": rest})
    total_in = sum(r["v"] for r in inc)
    if total_in > total_out:
        links.append({"source": hub, "target": node("Saved", "saved"), "value": round(total_in - total_out, 2)})
    return {"nodes": nodes, "links": links, "total_in": round(total_in, 2), "total_out": round(total_out, 2)}


# ---------------------------------------------------------------- analyst
def query(question: str, provider: str | None = None) -> dict:
    ans = run_query(question, provider=provider)
    flush()
    out = ans.model_dump()
    out["transactions"] = transactions(ids=ans.transaction_ids, limit=500)["rows"] if ans.transaction_ids else []
    return out


# ---------------------------------------------------------------- settings
def settings() -> dict:
    return {"provider": llm.active_provider(),
            "providers": {name: {"ready": config.provider_ready(name), "extract_model": p["extract_model"],
                                 "sql_model": p["sql_model"], "base_url": p["base_url"]}
                          for name, p in config.PROVIDERS.items()},
            "review_threshold": config.REVIEW_THRESHOLD, "gmail_configured": config.GMAIL_CREDENTIALS.exists(),
            "langfuse": __import__("finagent.tracing", fromlist=["ENABLED"]).ENABLED}


def set_provider(name: str) -> dict:
    llm.set_provider(name)
    return settings()


def to_json(obj) -> str:
    return json.dumps(obj, default=str, ensure_ascii=False)
