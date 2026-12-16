import asyncio
import json

from fastapi.testclient import TestClient


def test_api_end_to_end(fresh_db):
    from finagent.api import app
    c = TestClient(app)
    assert c.get("/api/health").json()["ok"]
    r = c.post("/api/demo/reset").json()
    assert r["committed"] == 54 and r["pending_review"] == 2
    s = c.get("/api/summary", params={"start": "2026-10-01", "end": "2026-10-31"}).json()
    assert s["spent"] == 21965.8
    k = c.get("/api/sankey").json()
    assert k["nodes"][0]["name"] == "Inflow" and any(n["name"] == "Saved" for n in k["nodes"])
    rv = c.get("/api/reviews").json()
    assert c.post(f"/api/reviews/{rv[0]['id']}", json={"action": "approve", "edits": {"merchant": "Landlord",
                                                                                         "category": "Rent"}}).status_code == 200
    assert c.post(f"/api/reviews/{rv[0]['id']}", json={"action": "approve"}).status_code == 409
    d = c.get("/api/transactions/22").json()
    assert d["refunds"] and d["body"]
    assert c.post("/api/query", json={"question": "how much on food?"}).status_code == 503  # no LLM configured
    up = c.post("/api/ingest/files", files=[("files", ("bad.exe", b"x"))])
    assert up.status_code == 400


def test_mcp_tools(fresh_db):
    from finagent.mcp_server import mcp

    async def run():
        names = [t.name for t in await mcp.list_tools()]
        assert names == ["sync_receipts", "query_ledger", "get_pending_reviews", "resolve_review"]
        out = await mcp.call_tool("sync_receipts", {"source": "golden"})
        stats = json.loads(out.content[0].text)
        assert stats["committed"] == 54
        pending = json.loads((await mcp.call_tool("get_pending_reviews", {})).content[0].text)
        assert len(pending) == 2
    asyncio.run(run())
