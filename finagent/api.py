"""FastAPI backend for the React dashboard.   uvicorn finagent.api:app --reload --port 8000"""
import os
import tempfile
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, db, service

app = FastAPI(title="FinAgent API", version="1.0.0",
              description="Ingestion, HITL review, guarded text-to-SQL analyst and money-flow data.")
app.add_middleware(CORSMiddleware, allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:5173").split(","),
                   allow_methods=["*"], allow_headers=["*"])
db.init_db()

# Hosted demo mode: free hosts wipe the disk on restart, so reload the synthetic golden set when the
# ledger is empty, and switch off features that shouldn't be public (Gmail sync of the host's account).
PUBLIC_DEMO = os.getenv("PUBLIC_DEMO", "0") == "1"
if os.getenv("DEMO_AUTOLOAD", "0") == "1" and not db.rows("SELECT 1 FROM transactions LIMIT 1"):
    service.reset_demo(load_golden=True)


def _bad(e: Exception, code=400):
    raise HTTPException(code, str(e))


# ---------------------------------------------------------------- meta
@app.get("/api/health")
def health():
    return {"ok": True, **service.settings()}


@app.get("/api/categories")
def categories():
    return config.CATEGORIES


class ProviderIn(BaseModel):
    provider: str


@app.put("/api/settings/provider")
def put_provider(body: ProviderIn):
    try:
        return service.set_provider(body.provider)
    except ValueError as e:
        _bad(e)


# ---------------------------------------------------------------- ingest
class SmsIn(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)


@app.post("/api/ingest/sms")
def ingest_sms(body: SmsIn):
    try:
        return service.sync("sms", text=body.text)
    except ValueError as e:
        _bad(e)


@app.post("/api/ingest/files")
async def ingest_files(files: list[UploadFile] = File(...)):
    """.eml, .mbox, .pdf (bank statement), .json (SMS export) or .txt (SMS dump)."""
    totals: dict = {}
    for f in files:
        raw = await f.read()
        if len(raw) > 20_000_000:
            _bad(ValueError(f"{f.filename}: file too large (20 MB max)"), 413)
        ext = Path(f.filename or "").suffix.lower()
        try:
            if ext == ".eml":
                out = service.sync("eml", data=raw)
            elif ext in (".txt",):
                out = service.sync("sms", text=raw.decode("utf-8", "replace"))
            elif ext == ".json":
                out = service.sync("sms_json", text=raw.decode("utf-8", "replace"))
            elif ext in (".mbox", ".pdf"):
                with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
                    tmp.write(raw)
                try:
                    out = service.sync(ext[1:], path=tmp.name)
                finally:
                    os.unlink(tmp.name)
            else:
                _bad(ValueError(f"{f.filename}: unsupported type (use .eml .mbox .pdf .json .txt)"))
        except (ValueError, KeyError) as e:
            _bad(ValueError(f"{f.filename}: {e}"))
        for k, v in out.items():
            if isinstance(v, (int, float)) and k != "p95_ms":
                totals[k] = totals.get(k, 0) + v
    return totals


class GmailIn(BaseModel):
    query: str | None = None
    max_results: int = Field(50, le=500)


@app.post("/api/ingest/gmail")
def ingest_gmail(body: GmailIn):
    if PUBLIC_DEMO:
        _bad(PermissionError("Gmail sync is disabled on the public demo"), 403)
    try:
        return service.sync("gmail", query=body.query, max_results=body.max_results)
    except FileNotFoundError as e:
        _bad(e, 412)


@app.post("/api/demo/reset")
def demo_reset(load_golden: bool = True):
    return service.reset_demo(load_golden)


# ---------------------------------------------------------------- reviews
@app.get("/api/reviews")
def reviews():
    return service.pending_reviews()


class DecisionIn(BaseModel):
    action: str
    edits: dict | None = None


@app.post("/api/reviews/{review_id}")
def decide(review_id: int, body: DecisionIn):
    try:
        return service.resolve(review_id, body.action, body.edits)
    except KeyError as e:
        _bad(e, 404)
    except ValueError as e:
        _bad(e, 409)


# ---------------------------------------------------------------- ledger + dashboard
@app.get("/api/transactions")
def transactions(start: str | None = None, end: str | None = None, category: str | None = None,
                 q: str | None = None, status: str | None = None, limit: int = 200, offset: int = 0):
    return service.transactions(start, end, category, q, status, limit=min(limit, 1000), offset=offset)


@app.get("/api/transactions/{txn_id}")
def transaction(txn_id: int):
    out = service.transaction_detail(txn_id)
    if not out:
        _bad(KeyError("not found"), 404)
    return out


@app.get("/api/messages")
def messages(outcome: str | None = None):
    return service.messages(outcome)


@app.get("/api/summary")
def summary(start: str | None = None, end: str | None = None):
    return service.summary(start, end)


@app.get("/api/sankey")
def sankey(start: str | None = None, end: str | None = None):
    return service.sankey(start, end)


# ---------------------------------------------------------------- analyst
class QueryIn(BaseModel):
    question: str = Field(min_length=3, max_length=500)


@app.post("/api/query")
def query(body: QueryIn):
    from . import llm
    if not llm.available():
        _bad(RuntimeError(f"LLM provider '{llm.active_provider()}' is not configured. Add keys to .env "
                          f"or switch provider in Settings."), 503)
    try:
        return service.query(body.question)
    except Exception as e:  # provider/network errors
        _bad(e, 502)


# ---------------------------------------------------------------- built React app
DIST = config.ROOT / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = (DIST / path).resolve()
        if path and f.is_file() and f.is_relative_to(DIST.resolve()):
            return FileResponse(f)
        return FileResponse(DIST / "index.html")
