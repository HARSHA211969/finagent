"""SMS sources: pasted text (messages separated by a blank line or '---') or a JSON export."""
import json
import re
from datetime import datetime

from ..schemas import RawMessage


def from_text(text: str, received_at: datetime | None = None, sender: str = "") -> list[RawMessage]:
    blocks = [b.strip() for b in re.split(r"\n\s*(?:---+\s*)?\n", text.strip()) if b.strip()]
    now = received_at or datetime.now()
    return [RawMessage(source_message_id=RawMessage.make_id("sms", sender, b), source="sms",
                       sender=sender, received_at=now, body=b) for b in blocks]


def from_json(data: str | list) -> list[RawMessage]:
    """[{"sender": "AD-HDFCBK", "date": "2026-11-02T10:31:00", "body": "..."}] (SMS Backup style)."""
    items = json.loads(data) if isinstance(data, str) else data
    out = []
    for it in items:
        at = datetime.fromisoformat(str(it.get("date") or it.get("received_at")))
        body, sender = it["body"], it.get("sender") or it.get("address") or ""
        out.append(RawMessage(source_message_id=it.get("id") or RawMessage.make_id("sms", sender, at.isoformat(), body),
                              source="sms", sender=sender, received_at=at, body=body))
    return out
