"""Bank / UPI statement PDFs via pdfplumber. Each table row becomes one RawMessage.

The row is rewritten as a single 'Statement row' line so it flows through the same
extraction graph as SMS and email (one pipeline, one set of evals).
"""
import hashlib
import re
from datetime import datetime
from pathlib import Path

import pdfplumber

from ..schemas import RawMessage

HEADER_ALIASES = {
    "date": ("date", "txn date", "transaction date", "value date", "tran date"),
    "narration": ("narration", "description", "particulars", "remarks", "details", "transaction details"),
    "debit": ("debit", "withdrawal", "withdrawal amt", "withdrawal amt.", "dr", "debit amount"),
    "credit": ("credit", "deposit", "deposit amt", "deposit amt.", "cr", "credit amount"),
    "ref": ("ref", "ref no", "chq/ref no", "chq./ref.no.", "reference", "utr"),
}


def _map_header(row):
    cells = [(c or "").strip().lower() for c in row]
    found = {}
    for key, aliases in HEADER_ALIASES.items():
        for i, c in enumerate(cells):
            if c in aliases:
                found[key] = i
                break
    return found if {"date", "narration"} <= found.keys() and ({"debit", "credit"} & found.keys()) else None


def from_pdf(path: str | Path, password: str | None = None) -> list[RawMessage]:
    path = Path(path)
    file_hash = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    out, cols = [], None
    with pdfplumber.open(path, password=password) as pdf:
        for pno, page in enumerate(pdf.pages):
            for table in page.extract_tables():
                for rno, row in enumerate(table):
                    if not row or not any(row):
                        continue
                    header = _map_header(row)
                    if header:
                        cols = header
                        continue
                    if not cols:
                        continue
                    get = lambda k: (row[cols[k]] or "").replace("\n", " ").strip() if k in cols else ""  # noqa: E731
                    date_s, narr = get("date"), get("narration")
                    if not re.search(r"\d", date_s) or not narr:
                        continue
                    body = (f"Statement row | Date: {date_s} | Narration: {narr} | Debit: {get('debit')} | "
                            f"Credit: {get('credit')} | Ref: {get('ref')}")
                    out.append(RawMessage(
                        source_message_id=f"pdf:{file_hash}:{pno}:{rno}", source="pdf",
                        sender=path.name, subject="Bank statement", received_at=datetime.now(), body=body))
    return out
