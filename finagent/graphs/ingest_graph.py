"""Stateful ingestion graph (LangGraph).

    normalize -> rules --(confident)--------------------------> validate
                      \\--(not confident, LLM available)-> llm -> validate
    validate --(noise, confident)----------------> noise
             --(transaction, confident & valid)--> reconcile -> commit
             --(confidence < 0.85 or invalid)----> human_review  [interrupt()]
    human_review --approve--> reconcile/commit (or noise) ; --reject--> rejected

Checkpoints live in SQLite, so a message waiting for review survives restarts; approving it
from the UI/MCP resumes the exact same graph run (thread_id = ingest:<source_message_id>).
"""
import sqlite3
import time
from datetime import datetime
from typing import Any, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import ValidationError

from .. import config, db, llm
from ..extract import rules
from ..extract.llm_extract import llm_extract
from ..extract.merchants import categorize, merchant_key
from ..schemas import Extraction, RawMessage, to_paise
from ..sources.text_utils import clean_text
from ..tracing import observe, span_metadata


class IngestState(TypedDict, total=False):
    msg: dict
    provider: str
    text: str
    extraction: dict
    extractor: str
    confidence: float
    reasons: list
    valid: bool
    approved_by: str
    refund_of_txn_id: int | None
    outcome: str
    txn_id: int | None
    review_id: int | None


# ---------------------------------------------------------------- nodes
def normalize(s: IngestState):
    return {"text": clean_text(s["msg"]["body"]), "reasons": [], "approved_by": "auto"}


def rules_node(s: IngestState):
    m = s["msg"]
    r = rules.extract(s["text"], m.get("sender", ""), datetime.fromisoformat(m["received_at"]))
    return {"extraction": r.data, "confidence": r.confidence, "extractor": f"rules:{r.template}",
            "reasons": list(r.reasons)}


def llm_node(s: IngestState):
    m = s["msg"]
    try:
        ex, conf, why = llm_extract(s["text"], m.get("sender", ""), m.get("subject", ""), provider=s.get("provider"))
    except Exception as e:  # rate limit / network / provider down: degrade to rules + human review, never crash
        return {"reasons": s["reasons"] + [f"LLM unavailable ({type(e).__name__}); kept rules result"]}
    if ex is None:
        return {"reasons": s["reasons"] + why}
    new = ex.model_dump(mode="json")
    rule = s["extraction"]
    # rules and LLM agree on the money -> extra evidence
    if rule.get("is_transaction") and new["is_transaction"] and rule.get("net_amount") \
            and abs(float(rule["net_amount"]) - float(new["net_amount"])) < 0.01 \
            and rule.get("direction") == new["direction"]:
        conf = min(1.0, conf + 0.05)
    if conf >= s["confidence"]:
        return {"extraction": new, "confidence": conf, "extractor": "llm", "reasons": why}
    return {"reasons": s["reasons"] + why}


def validate(s: IngestState):
    data = dict(s["extraction"])
    data.setdefault("confidence_score", s["confidence"])
    data["confidence_score"] = s["confidence"]
    if data.get("is_transaction"):
        if not data.get("txn_date"):
            data["txn_date"] = s["msg"]["received_at"][:10]
        if not data.get("category") and data.get("txn_type") not in ("refund", "cancellation"):
            cat, _ = categorize(data.get("merchant"), data.get("txn_type"), data.get("direction"))
            data["category"] = cat or "Other"
    try:
        ex = Extraction(**{k: v for k, v in data.items() if k in Extraction.model_fields})
        return {"extraction": ex.model_dump(mode="json"), "valid": True}
    except ValidationError as e:
        errs = [(f"{'.'.join(map(str, x['loc']))}: " if x['loc'] else "") + x['msg'].replace('Value error, ', '') for x in e.errors()]
        return {"extraction": data, "valid": False, "confidence": min(s["confidence"], 0.3),
                "reasons": s["reasons"] + errs}


def human_review(s: IngestState):
    msg_id = s["msg"]["source_message_id"]
    review_id = db.create_review(msg_id, f"ingest:{msg_id}", s["extraction"],
                                 "; ".join(s["reasons"]) or f"confidence {s['confidence']:.2f} < {config.REVIEW_THRESHOLD}")
    db.set_outcome(msg_id, "pending_review")
    decision = interrupt({"review_id": review_id, "extraction": s["extraction"], "reasons": s["reasons"],
                          "confidence": s["confidence"]})
    # ---- resumes here after a person clicks approve / reject ----
    action = decision.get("action")
    if action != "approve":
        db.decide_review(review_id, "rejected")
        return {"outcome": "rejected", "review_id": review_id}
    merged = {**s["extraction"], **(decision.get("edits") or {}), "confidence_score": 1.0}
    try:
        ex = Extraction(**{k: v for k, v in merged.items() if k in Extraction.model_fields})
    except ValidationError as e:
        db.decide_review(review_id, "rejected")
        return {"outcome": "invalid", "review_id": review_id, "reasons": [str(e)[:500]]}
    db.decide_review(review_id, "approved")
    data = ex.model_dump(mode="json")
    if data["is_transaction"] and data.get("merchant") and data.get("category"):
        db.cache_category(merchant_key(data["merchant"]), data["category"], "user")
    return {"extraction": data, "confidence": 1.0, "valid": True, "approved_by": "user", "review_id": review_id}


def reconcile(s: IngestState):
    """Deterministic: link refunds/cancellations to the debit they reverse (by reference, else by merchant)."""
    ex = dict(s["extraction"])
    refund_of = None
    if ex["direction"] == "credit" and ex["txn_type"] in ("refund", "cancellation"):
        refund_of = db.find_original(ex.get("original_reference_id"), ex["merchant"], ex["txn_date"],
                                     to_paise(Extraction(**ex).net_amount))
        if refund_of:
            ex["category"] = db.rows("SELECT category FROM transactions WHERE id = ?", (refund_of,))[0]["category"]
        elif not ex.get("category"):
            cat, _ = categorize(ex["merchant"], "payment", "debit")
            ex["category"] = cat or "Other"
    span_metadata(refund_of_txn_id=refund_of)
    return {"extraction": ex, "refund_of_txn_id": refund_of}


def commit(s: IngestState):
    msg_id = s["msg"]["source_message_id"]
    ex = Extraction(**s["extraction"])
    if ex.merchant and ex.category and s["extractor"] == "llm":
        db.cache_category(merchant_key(ex.merchant), ex.category, "llm")
    txn_id = db.commit_transaction(msg_id, ex, s["extractor"], s.get("approved_by", "auto"), s.get("refund_of_txn_id"))
    outcome = "committed" if txn_id else "duplicate"
    db.set_outcome(msg_id, outcome, None if txn_id else f"same reference_id {ex.reference_id} already in ledger")
    return {"txn_id": txn_id, "outcome": outcome}


def noise(s: IngestState):
    db.set_outcome(s["msg"]["source_message_id"], "noise", s["extraction"].get("noise_type"))
    return {"outcome": "noise"}


def rejected(s: IngestState):
    db.set_outcome(s["msg"]["source_message_id"], s.get("outcome") or "rejected", "; ".join(s.get("reasons", [])))
    return {}


# ---------------------------------------------------------------- edges
def after_rules(s: IngestState):
    if s["confidence"] >= config.REVIEW_THRESHOLD:
        return "validate"
    return "llm" if llm.available(s.get("provider")) else "validate"


def gate(s: IngestState):
    if not s.get("valid") or s["confidence"] < config.REVIEW_THRESHOLD:
        return "human_review"
    return "reconcile" if s["extraction"]["is_transaction"] else "noise"


def after_review(s: IngestState):
    if s.get("outcome") in ("rejected", "invalid"):
        return "rejected"
    return "reconcile" if s["extraction"]["is_transaction"] else "noise"


def build_graph(checkpointer):
    g = StateGraph(IngestState)
    for name, fn in [("normalize", normalize), ("rules", rules_node), ("llm", llm_node), ("validate", validate),
                     ("human_review", human_review), ("reconcile", reconcile), ("commit", commit),
                     ("noise", noise), ("rejected", rejected)]:
        g.add_node(name, fn)
    g.add_edge(START, "normalize")
    g.add_edge("normalize", "rules")
    g.add_conditional_edges("rules", after_rules, ["llm", "validate"])
    g.add_edge("llm", "validate")
    g.add_conditional_edges("validate", gate, ["human_review", "reconcile", "noise"])
    g.add_conditional_edges("human_review", after_review, ["reconcile", "noise", "rejected"])
    g.add_edge("reconcile", "commit")
    for n in ("commit", "noise", "rejected"):
        g.add_edge(n, END)
    return g.compile(checkpointer=checkpointer)


_graph = {}


def get_graph():
    key = str(config.CHECKPOINT_PATH)
    if key not in _graph:
        config.CHECKPOINT_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(config.CHECKPOINT_PATH, check_same_thread=False)
        _graph[key] = build_graph(SqliteSaver(conn))
    return _graph[key]


# ---------------------------------------------------------------- drivers
@observe(name="ingest_message")
def run_one(msg: RawMessage, provider: str | None = None) -> dict:
    cfg = {"configurable": {"thread_id": f"ingest:{msg.source_message_id}"}}
    out = get_graph().invoke({"msg": msg.model_dump(mode="json"), "provider": provider or llm.active_provider()}, cfg)
    if "__interrupt__" in out:
        return {"outcome": "pending_review", "review_id": out["__interrupt__"][0].value["review_id"],
                "extractor": out.get("extractor"), "confidence": out.get("confidence")}
    span_metadata(outcome=out.get("outcome"), extractor=out.get("extractor"))
    return {"outcome": out.get("outcome"), "txn_id": out.get("txn_id"), "extractor": out.get("extractor"),
            "confidence": out.get("confidence")}


def ingest(messages: list[RawMessage], provider: str | None = None) -> dict:
    """Idempotent: messages already seen are skipped before any extraction work."""
    db.init_db()
    stats: dict[str, Any] = {"received": len(messages), "already_seen": 0, "committed": 0, "duplicate": 0,
                             "noise": 0, "pending_review": 0, "rejected": 0, "invalid": 0, "latencies": [],
                             "by_extractor": {}}
    for msg in messages:
        if not db.save_message(msg):
            stats["already_seen"] += 1
            continue
        t0 = time.time()
        res = run_one(msg, provider)
        stats["latencies"].append(time.time() - t0)
        stats[res["outcome"]] = stats.get(res["outcome"], 0) + 1
        ext = res.get("extractor") or "?"
        stats["by_extractor"][ext] = stats["by_extractor"].get(ext, 0) + 1
    return stats


@observe(name="resolve_review")
def resolve_review(review_id: int, action: str, edits: dict | None = None) -> dict:
    r = db.rows("SELECT thread_id, status FROM reviews WHERE id = ?", (review_id,))
    if not r:
        raise KeyError(f"review {review_id} not found")
    if r[0]["status"] != "pending":
        raise ValueError(f"review {review_id} is already {r[0]['status']}")
    cfg = {"configurable": {"thread_id": r[0]["thread_id"]}}
    out = get_graph().invoke(Command(resume={"action": action, "edits": edits or {}}), cfg)
    return {"outcome": out.get("outcome"), "txn_id": out.get("txn_id")}
