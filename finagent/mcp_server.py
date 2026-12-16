"""MCP server: plug the financial agent into Claude Desktop, Cursor or any MCP client.

  stdio (Claude Desktop / Cursor):  python -m finagent.mcp_server
  HTTP (Docker / remote):           python -m finagent.mcp_server --http --port 8001   -> /mcp
"""
import argparse
import json

from mcp.server.mcpserver import MCPServer

from . import db, service

db.init_db()

mcp = MCPServer(
    name="finagent-ledger",
    instructions=("Personal finance ledger built from Indian bank alerts, UPI messages and receipts. "
                  "Use query_ledger for any question about spending or income: it answers with Python-computed "
                  "numbers and cites transaction ids. Never do arithmetic yourself on top of its results. "
                  "Low-confidence extractions wait in get_pending_reviews; only resolve them when the user asks."),
)


@mcp.tool(description="Ingest new financial messages. source: golden (demo data) | sms (paste text, messages "
                      "separated by blank lines) | sms_json | eml | mbox | pdf | gmail. Use `text` for sms/sms_json, "
                      "`path` for eml/mbox/pdf files. Re-running is safe: already-seen messages are skipped.")
def sync_receipts(source: str, text: str | None = None, path: str | None = None, gmail_query: str | None = None,
                  max_results: int = 50) -> str:
    stats = service.sync(source, text=text, path=path, query=gmail_query, max_results=max_results)
    return json.dumps(stats, default=str)


@mcp.tool(description="Answer a natural-language question about the ledger (spend, income, refunds, failed "
                      "payments, categories, merchants, dates). Returns the answer, the value, the SQL that was run "
                      "and the transaction_ids it is based on.")
def query_ledger(question: str) -> str:
    out = service.query(question)
    out["transactions"] = out["transactions"][:25]
    return json.dumps(out, default=str)


@mcp.tool(description="List extractions waiting for human approval (confidence below threshold or failed "
                      "validation), with the original message and the proposed fields.")
def get_pending_reviews() -> str:
    items = service.pending_reviews()
    return json.dumps([{k: r[k] for k in ("id", "reason", "sender", "subject", "received_at", "body", "extraction")}
                       for r in items], default=str)


@mcp.tool(description="Approve or reject one pending review. action: approve | reject. Optional `edits` is a JSON "
                      "object of corrected fields, e.g. {\"merchant\": \"Landlord\", \"category\": \"Rent\"}. "
                      "Only call this when the user explicitly decides.")
def resolve_review(review_id: int, action: str, edits: str | None = None) -> str:
    return json.dumps(service.resolve(review_id, action, json.loads(edits) if edits else None), default=str)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--http", action="store_true", help="serve streamable HTTP instead of stdio")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8001)
    a = ap.parse_args()
    if a.http:
        mcp.run(transport="streamable-http", host=a.host, port=a.port)
    else:
        mcp.run()


if __name__ == "__main__":
    main()
