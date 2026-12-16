from datetime import datetime

from finagent.graphs import ingest_graph
from finagent.graphs.ingest_graph import ingest, resolve_review
from finagent.schemas import RawMessage
from finagent.sources.golden import golden_messages


def test_golden_ingest_is_idempotent(fresh_db, golden):
    msgs = golden_messages(golden)
    s1 = ingest(msgs)
    n = fresh_db.rows("SELECT count(*) n FROM transactions")[0]["n"]
    assert s1["committed"] == n == 54
    assert s1["duplicate"] == 1          # Razorpay receipt with the same RRN as a bank SMS
    assert s1["already_seen"] == 1       # exact redelivery inside the batch
    assert s1["pending_review"] == 2 and s1["noise"] == 14
    s2 = ingest(msgs)
    assert s2["already_seen"] == len(msgs) and s2["committed"] == 0
    assert fresh_db.rows("SELECT count(*) n FROM transactions")[0]["n"] == n


def test_unique_source_message_id_enforced_by_db(fresh_db):
    import sqlite3

    import pytest
    from finagent.schemas import Extraction
    m = RawMessage(source_message_id="sms:x", source="sms", received_at=datetime(2026, 1, 1), body="b")
    fresh_db.save_message(m)
    ex = Extraction(is_transaction=True, merchant="A", gross_amount="1", net_amount="1", direction="debit",
                    status="success", txn_type="payment", txn_date="2026-01-01", category="Other", confidence_score=1)
    assert fresh_db.commit_transaction("sms:x", ex, "test") is not None
    assert fresh_db.commit_transaction("sms:x", ex, "test") is None  # ON CONFLICT DO NOTHING
    with pytest.raises(sqlite3.IntegrityError):                         # FK: message must exist
        fresh_db.commit_transaction("sms:missing", ex.model_copy(update={"reference_id": "ZZZ999"}), "test")


def test_refunds_link_to_originals_and_orphans_stay_unlinked(fresh_db, golden):
    ingest(golden_messages(golden))
    rows = {r["source_message_id"].split(":")[1]: r for r in fresh_db.rows(
        "SELECT id, source_message_id, refund_of_txn_id, txn_type, category FROM transactions")}
    by_ref = {}
    for m in golden["messages"]:
        e = m["expected"]
        if e and e.get("is_transaction") and e.get("reference_id") and m["id"] in rows:
            by_ref[e["reference_id"].upper()] = rows[m["id"]]["id"]
    for m in golden["messages"]:
        e = m["expected"]
        if e and e.get("txn_type") in ("refund", "cancellation"):
            want = by_ref.get((e["original_reference_id"] or "").upper())
            assert rows[m["id"]]["refund_of_txn_id"] == want, m["id"]
    orphan = next(m["id"] for m in golden["messages"] if "orphan" in m["tags"])
    assert rows[orphan]["refund_of_txn_id"] is None and rows[orphan]["category"] == "Travel"


def test_ledger_view_nets_refunds_and_excludes_failed(fresh_db, golden):
    ingest(golden_messages(golden))
    travel = fresh_db.rows("SELECT ROUND(SUM(effective_amount), 2) v FROM ledger WHERE is_spend = 1 AND category = 'Travel'")
    q = next(q for q in golden["sql_questions"] if "train travel" in q["question"])
    assert travel[0]["v"] == q["expected_value"]
    failed = fresh_db.rows("SELECT count(*) n FROM ledger WHERE status = 'failed' AND is_spend = 1")[0]["n"]
    assert failed == 0


def test_hitl_interrupt_survives_restart_and_resumes(fresh_db):
    msg = RawMessage(source_message_id="sms:ambig", source="sms", received_at=datetime(2026, 11, 14, 10),
                     body="Rs 2,000.00 debited from a/c **4521 on 14-11-26. Avl bal Rs 18,230.00")
    assert ingest([msg])["pending_review"] == 1
    review = fresh_db.pending_reviews()[0]
    assert "merchant" in review["reason"]
    ingest_graph._graph.clear()  # simulate a process restart: graph rebuilt from the SQLite checkpointer
    out = resolve_review(review["id"], "approve", {"merchant": "Landlord", "category": "Rent"})
    assert out["outcome"] == "committed"
    t = fresh_db.rows("SELECT merchant, category, approved_by FROM transactions WHERE id = ?", (out["txn_id"],))[0]
    assert t == {"merchant": "Landlord", "category": "Rent", "approved_by": "user"}
    assert fresh_db.cached_category("landlord") == "Rent"  # the correction teaches the merchant cache


def test_hitl_reject_and_double_decision(fresh_db):
    import pytest
    msg = RawMessage(source_message_id="sms:ambig2", source="sms", received_at=datetime(2026, 11, 21),
                     body="Txn of INR 1,850.00 done on A/c XX4521 at 21-11-26 Info: BIL*23373528*ONLINE.")
    ingest([msg])
    rid = fresh_db.pending_reviews()[0]["id"]
    assert resolve_review(rid, "reject")["outcome"] == "rejected"
    with pytest.raises(ValueError):
        resolve_review(rid, "approve")
    assert fresh_db.message_outcome("sms:ambig2") == "rejected"


def test_invalid_edits_do_not_reach_the_ledger(fresh_db):
    msg = RawMessage(source_message_id="sms:ambig3", source="sms", received_at=datetime(2026, 11, 21),
                     body="Rs 500.00 debited from a/c **4521 on 21-11-26.")
    ingest([msg])
    rid = fresh_db.pending_reviews()[0]["id"]
    out = resolve_review(rid, "approve", {"merchant": "Shop", "net_amount": "900.00"})  # net > gross
    assert out["outcome"] == "invalid"
    assert fresh_db.rows("SELECT count(*) n FROM transactions")[0]["n"] == 0
