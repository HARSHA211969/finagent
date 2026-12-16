"""Load the golden set as RawMessages (used by eval, demo mode and tests)."""
import json
from datetime import datetime

from .. import config
from ..schemas import RawMessage

GOLDEN_PATH = config.ROOT / "evals" / "golden_set.json"


def load_golden() -> dict:
    return json.loads(GOLDEN_PATH.read_text())


def golden_msg_id(item: dict) -> str:
    return f"golden:{item.get('redelivery_of') or item['id']}"


def golden_messages(data: dict | None = None) -> list[RawMessage]:
    data = data or load_golden()
    items = sorted(data["messages"], key=lambda i: (i["received_at"], i["id"]))
    return [RawMessage(source_message_id=golden_msg_id(i), source=i["source"], sender=i["sender"],
                       subject=i["subject"], received_at=datetime.fromisoformat(i["received_at"]), body=i["body"])
            for i in items]
