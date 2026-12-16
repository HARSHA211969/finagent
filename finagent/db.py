"""Idempotent SQLite ledger.

Guarantees:
  * UNIQUE(source_message_id): the same alert can never create two transactions.
  * partial UNIQUE(reference_id, direction, status): the same payment reported by two sources
    (bank SMS + Razorpay email with the same RRN) is stored once.
  * refund_of_txn_id is a real FOREIGN KEY to the debit being reversed.
  * money is stored as integer paise; the `ledger` view exposes rupees for analytics.
  * analytics/agent code uses connect_ro(): SQLite opened with mode=ro, so writes are impossible.
"""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime

from . import config
from .schemas import Extraction, RawMessage, to_paise

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS messages (
    source_message_id TEXT PRIMARY KEY,
    source       TEXT NOT NULL,
    sender       TEXT,
    subject      TEXT,
    received_at  TEXT NOT NULL,
    body         TEXT NOT NULL,
    outcome      TEXT NOT NULL DEFAULT 'processing'
                 CHECK (outcome IN ('processing','committed','noise','duplicate',
                                    'pending_review','rejected','invalid')),
    detail       TEXT,
    ingested_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS transactions (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    source_message_id     TEXT NOT NULL UNIQUE REFERENCES messages(source_message_id),
    txn_date              TEXT NOT NULL,
    merchant              TEXT NOT NULL,
    category              TEXT NOT NULL,
    gross_paise           INTEGER NOT NULL CHECK (gross_paise > 0),
    net_paise             INTEGER NOT NULL CHECK (net_paise > 0 AND net_paise <= gross_paise),
    direction             TEXT NOT NULL CHECK (direction IN ('debit','credit')),
    status                TEXT NOT NULL CHECK (status IN ('success','failed','pending')),
    txn_type              TEXT NOT NULL,
    reference_id          TEXT,
    original_reference_id TEXT,
    refund_of_txn_id      INTEGER REFERENCES transactions(id),
    confidence_score      REAL NOT NULL,
    extractor             TEXT NOT NULL,
    approved_by           TEXT NOT NULL DEFAULT 'auto',
    created_at            TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_txn_reference
    ON transactions(reference_id, direction, status) WHERE reference_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_txn_date ON transactions(txn_date);

CREATE TABLE IF NOT EXISTS reviews (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    source_message_id TEXT NOT NULL UNIQUE REFERENCES messages(source_message_id),
    thread_id         TEXT NOT NULL,
    extraction_json   TEXT NOT NULL,
    reason            TEXT,
    status            TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')),
    created_at        TEXT NOT NULL DEFAULT (datetime('now')),
    decided_at        TEXT
);

CREATE TABLE IF NOT EXISTS merchant_cache (
    merchant_key TEXT PRIMARY KEY,
    category     TEXT NOT NULL,
    source       TEXT NOT NULL
);

-- What the analyst agent is allowed to see. Rupees, refunds already netted off.
CREATE VIEW IF NOT EXISTS ledger AS
SELECT
    t.id                                   AS transaction_id,
    t.txn_date,
    t.merchant,
    t.category,
    t.direction,
    t.status,
    t.txn_type,
    t.gross_paise / 100.0                  AS gross_amount,
    t.net_paise / 100.0                    AS amount,
    (t.net_paise - COALESCE((SELECT SUM(r.net_paise) FROM transactions r
                             WHERE r.refund_of_txn_id = t.id AND r.status = 'success'), 0)) / 100.0
                                           AS effective_amount,
    t.refund_of_txn_id,
    CASE WHEN t.direction = 'debit' AND t.status = 'success' THEN 1 ELSE 0 END AS is_spend,
    t.reference_id
FROM transactions t;
"""

AGENT_TABLES = {"ledger"}


def connect() -> sqlite3.Connection:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def connect_ro() -> sqlite3.Connection:
    """Read-only at the SQLite level: INSERT/UPDATE/DROP fail even if the SQL guard missed them."""
    conn = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


@contextmanager
def tx():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with tx() as c:
        c.executescript(SCHEMA)


def reset_db():
    with tx() as c:
        c.executescript("""
            DELETE FROM reviews; UPDATE transactions SET refund_of_txn_id = NULL;
            DELETE FROM transactions; DELETE FROM messages; DELETE FROM merchant_cache;
            DELETE FROM sqlite_sequence WHERE name IN ('transactions','reviews');""")


def rows(sql: str, params=()) -> list[dict]:
    with tx() as c:
        return [dict(r) for r in c.execute(sql, params).fetchall()]


# ---------------------------------------------------------------- messages
def message_outcome(source_message_id: str) -> str | None:
    r = rows("SELECT outcome FROM messages WHERE source_message_id = ?", (source_message_id,))
    return r[0]["outcome"] if r else None


def save_message(msg: RawMessage) -> bool:
    """Returns False if we've already seen this message (idempotency check #1)."""
    with tx() as c:
        cur = c.execute(
            "INSERT INTO messages (source_message_id, source, sender, subject, received_at, body) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(source_message_id) DO NOTHING",
            (msg.source_message_id, msg.source, msg.sender, msg.subject,
             msg.received_at.isoformat(), msg.body))
        return cur.rowcount == 1


def set_outcome(source_message_id: str, outcome: str, detail: str | None = None):
    with tx() as c:
        c.execute("UPDATE messages SET outcome = ?, detail = ? WHERE source_message_id = ?",
                  (outcome, detail, source_message_id))


# ---------------------------------------------------------------- transactions
def find_original(original_reference_id: str | None, merchant: str, txn_date: str,
                  max_paise: int) -> int | None:
    """Reconciliation lookup: the debit a refund/cancellation reverses."""
    with tx() as c:
        if original_reference_id:
            r = c.execute("SELECT id FROM transactions WHERE reference_id = ? AND direction = 'debit' "
                          "AND status = 'success'", (original_reference_id,)).fetchone()
            # an explicit reference that isn't in the ledger means the original isn't ours (yet);
            # guessing by merchant here would link the refund to the wrong payment
            return r["id"] if r else None
        # no reference at all -> fallback: same merchant, earlier successful debit within 60 days, big enough, not yet refunded
        r = c.execute("""
            SELECT t.id FROM transactions t
            WHERE t.direction = 'debit' AND t.status = 'success' AND lower(t.merchant) = lower(?)
              AND t.txn_date <= ? AND t.txn_date >= date(?, '-60 days') AND t.net_paise >= ?
              AND NOT EXISTS (SELECT 1 FROM transactions r WHERE r.refund_of_txn_id = t.id)
            ORDER BY t.txn_date DESC LIMIT 1""", (merchant, txn_date, txn_date, max_paise)).fetchone()
        return r["id"] if r else None


def commit_transaction(msg_id: str, ex: Extraction, extractor: str, approved_by: str = "auto",
                       refund_of_txn_id: int | None = None) -> int | None:
    """Insert one transaction. Returns its id, or None if it was a duplicate (idempotency check #2)."""
    with tx() as c:
        cur = c.execute("""
            INSERT INTO transactions (source_message_id, txn_date, merchant, category, gross_paise, net_paise,
                direction, status, txn_type, reference_id, original_reference_id, refund_of_txn_id,
                confidence_score, extractor, approved_by)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT DO NOTHING""",
            (msg_id, ex.txn_date.isoformat(), ex.merchant, ex.category or "Other",
             to_paise(ex.gross_amount), to_paise(ex.net_amount), ex.direction, ex.status, ex.txn_type,
             ex.reference_id, ex.original_reference_id, refund_of_txn_id,
             ex.confidence_score, extractor, approved_by))
        if cur.rowcount == 0:
            return None
        new_id = cur.lastrowid
        # a refund may have arrived before its original payment: link any orphans now
        if ex.direction == "debit" and ex.reference_id:
            c.execute("UPDATE transactions SET refund_of_txn_id = ? WHERE original_reference_id = ? "
                      "AND refund_of_txn_id IS NULL AND direction = 'credit'", (new_id, ex.reference_id))
        return new_id


# ---------------------------------------------------------------- reviews
def create_review(msg_id: str, thread_id: str, ex: dict, reason: str) -> int:
    with tx() as c:
        c.execute("INSERT INTO reviews (source_message_id, thread_id, extraction_json, reason) VALUES (?,?,?,?) "
                  "ON CONFLICT(source_message_id) DO UPDATE SET extraction_json = excluded.extraction_json, "
                  "reason = excluded.reason, status = 'pending', thread_id = excluded.thread_id",
                  (msg_id, thread_id, json.dumps(ex, default=str), reason))
        return c.execute("SELECT id FROM reviews WHERE source_message_id = ?", (msg_id,)).fetchone()["id"]


def decide_review(review_id: int, status: str):
    with tx() as c:
        c.execute("UPDATE reviews SET status = ?, decided_at = ? WHERE id = ?",
                  (status, datetime.now().isoformat(timespec="seconds"), review_id))


def pending_reviews() -> list[dict]:
    out = rows("""SELECT r.id, r.source_message_id, r.thread_id, r.extraction_json, r.reason, r.created_at,
                         m.source, m.sender, m.subject, m.body, m.received_at
                  FROM reviews r JOIN messages m USING (source_message_id)
                  WHERE r.status = 'pending' ORDER BY r.id""")
    for r in out:
        r["extraction"] = json.loads(r.pop("extraction_json"))
    return out


# ---------------------------------------------------------------- merchant cache
def cached_category(key: str) -> str | None:
    r = rows("SELECT category FROM merchant_cache WHERE merchant_key = ?", (key,))
    return r[0]["category"] if r else None


def cache_category(key: str, category: str, source: str):
    with tx() as c:
        c.execute("INSERT INTO merchant_cache VALUES (?,?,?) ON CONFLICT(merchant_key) DO UPDATE SET "
                  "category = excluded.category, source = excluded.source "
                  "WHERE merchant_cache.source != 'user' OR excluded.source = 'user'", (key, category, source))
