"""Text-to-SQL and LLM extraction, with fake LLMs (no network, deterministic)."""
import sqlite3
import threading
import time

import pytest

from finagent.graphs.ingest_graph import ingest
from finagent.graphs.query_graph import run_query
from finagent.sources.golden import golden_messages
from finagent.sql_guard import SQLGuardError, validate_sql


@pytest.mark.parametrize("sql", [
    "SELECT * FROM transactions", "SELECT * FROM messages", "DELETE FROM ledger", "DROP VIEW ledger",
    "PRAGMA table_info(ledger)", "ATTACH 'x.db' AS x", "SELECT 1; DELETE FROM transactions",
    "SELECT load_extension('x')", "SELECT readfile('/etc/passwd')",
    "WITH t AS (SELECT * FROM reviews) SELECT * FROM t",
])
def test_guard_blocks(sql):
    with pytest.raises(SQLGuardError):
        validate_sql(sql)


def test_guard_allows_ctes_over_ledger():
    validate_sql("WITH s AS (SELECT * FROM ledger WHERE is_spend = 1) SELECT transaction_id, amount FROM s")


def test_readonly_connection_blocks_writes(fresh_db):
    with pytest.raises(sqlite3.OperationalError):
        fresh_db.connect_ro().execute("DELETE FROM transactions")


def _seq(*plans):
    it = iter(plans)
    return lambda messages, provider: next(it)


def test_self_correction_loop_and_citations(fresh_db, golden):
    ingest(golden_messages(golden))
    good = {"sql": "SELECT transaction_id, effective_amount FROM ledger WHERE is_spend = 1 AND merchant LIKE '%swiggy%'",
            "aggregation": "sum", "value_column": "effective_amount", "label": "Swiggy spend"}
    a = run_query("Swiggy?", llm_fn=_seq(
        {"sql": "SELECT SUM(effective_amount) FROM ledger", "aggregation": "sum", "value_column": "effective_amount"},
        {"sql": "SELECT transaction_id, effective_amount FROM ledgr", "aggregation": "sum", "value_column": "effective_amount"},
        good))
    q = next(q for q in golden["sql_questions"] if "Swiggy" in q["question"])
    assert a.ok and a.attempts == 3 and len(a.errors) == 2
    assert a.value == q["expected_value"] and len(a.transaction_ids) == len(q["expected_ids"])
    assert "₹1,235.50" in a.answer


def test_gives_up_after_max_attempts(fresh_db):
    bad = {"sql": "DROP TABLE transactions", "aggregation": "sum", "value_column": "amount"}
    a = run_query("x", llm_fn=lambda m, p: bad)
    assert not a.ok and a.attempts == 3 and a.transaction_ids == []
    assert fresh_db.rows("SELECT count(*) n FROM sqlite_master WHERE name = 'transactions'")[0]["n"] == 1


def test_group_and_max_are_computed_in_python(fresh_db, golden):
    ingest(golden_messages(golden))
    q = next(q for q in golden["sql_questions"] if q.get("expected_group"))
    a = run_query(q["question"], llm_fn=lambda m, p: {
        "sql": "SELECT transaction_id, category, effective_amount FROM ledger WHERE is_spend = 1 "
               "AND txn_date >= '2026-10-01' AND txn_date < '2026-11-01'",
        "aggregation": "group_sum", "value_column": "effective_amount", "group_column": "category", "label": "Top"})
    assert a.groups[0]["group"] == q["expected_group"] and a.value == q["expected_value"]
    m = run_query("max", llm_fn=lambda m_, p: {
        "sql": "SELECT transaction_id, effective_amount FROM ledger WHERE is_spend = 1 AND txn_date >= '2026-11-01'",
        "aggregation": "max", "value_column": "effective_amount", "label": "Largest"})
    assert m.value == 6999.0 and len(m.transaction_ids) == 1


# ---------------------------------------------------------------- LLM extraction (fake model)
def test_llm_extract_repairs_invalid_json_and_caps_confidence(monkeypatch):
    from finagent.extract import llm_extract as le
    replies = iter([
        {"data": {"is_transaction": True, "merchant": "Chai Kings", "gross_amount": "95", "net_amount": "950",
                  "direction": "debit", "status": "success", "txn_type": "payment", "txn_date": "2026-11-08",
                  "confidence_score": 0.99}},  # invalid: net > gross -> repair
        {"data": {"is_transaction": True, "merchant": "Chai Kings", "gross_amount": "95", "net_amount": "95",
                  "direction": "debit", "status": "success", "txn_type": "payment", "txn_date": "2026-11-08",
                  "reference_id": "999999999999", "category": "Dining out", "confidence_score": 0.99}},
    ])
    monkeypatch.setattr(le, "chat_json", lambda *a, **k: next(replies))
    text = "Paid Rs.95 to Chai Kings from Paytm Payments Bank a/c 91XX4521. Ref: 631221093877."
    ex, conf, why = le.llm_extract(text)
    assert ex.merchant == "Chai Kings" and str(ex.net_amount) == "95.00"
    assert conf == 0.8 and "reference_id not found in text" in why  # hallucinated ref is caught


def test_low_confidence_rules_fall_back_to_llm_in_graph(fresh_db, monkeypatch):
    from datetime import datetime

    from finagent import llm
    from finagent.extract import llm_extract as le
    from finagent.schemas import RawMessage
    monkeypatch.setattr(llm, "available", lambda provider=None: True)
    monkeypatch.setattr(le, "chat_json", lambda *a, **k: {"data": {
        "is_transaction": True, "merchant": "Namma Yatri", "gross_amount": "184", "net_amount": "184",
        "direction": "debit", "status": "success", "txn_type": "payment", "reference_id": "631019554321",
        "txn_date": "2026-11-06", "category": "Transport", "confidence_score": 0.93}})
    msg = RawMessage(source_message_id="email:phonepe1", source="email", sender="noreply@phonepe.com",
                     received_at=datetime(2026, 11, 6, 19, 40),
                     body="<h2>₹ 184</h2><p>Paid to <b>Namma Yatri</b></p><p>UTR: 631019554321</p>")
    out = ingest([msg], provider="cloud")
    assert out["committed"] == 1 and out["by_extractor"] == {"llm": 1}
    t = fresh_db.rows("SELECT merchant, category, extractor FROM transactions")[0]
    assert t == {"merchant": "Namma Yatri", "category": "Transport", "extractor": "llm"}


# ---------------------------------------------------------------- real HTTP path against a fake OpenAI server
def test_openai_compatible_client_against_fake_server(monkeypatch):
    import uvicorn
    from fastapi import FastAPI

    from finagent import config, llm
    fake = FastAPI()

    @fake.post("/v1/chat/completions")
    def completions(body: dict):
        assert body["response_format"] == {"type": "json_object"} and body["temperature"] == 0
        return {"id": "x", "object": "chat.completion", "created": 0, "model": body["model"],
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": "```json\n{\"ok\": true}\n```"}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}}

    server = uvicorn.Server(uvicorn.Config(fake, host="127.0.0.1", port=8765, log_level="error"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.1)
    monkeypatch.setitem(config.PROVIDERS, "cloud", {**config.PROVIDERS["cloud"], "base_url": "http://127.0.0.1:8765/v1",
                                                     "api_key": "test", "extract_model": "m", "sql_model": "m",
                                                     "price_in": 1.0, "price_out": 2.0})
    llm._client.cache_clear()
    llm.METER.reset()
    try:
        out = llm.chat_json([{"role": "user", "content": "hi"}], provider="cloud")
        assert out["data"] == {"ok": True}  # JSON pulled out of a ``` fence (common with local models)
        assert llm.METER.calls == 1 and abs(llm.METER.cost_usd - (100 * 1 + 10 * 2) / 1e6) < 1e-12
    finally:
        server.should_exit = True
        llm._client.cache_clear()
