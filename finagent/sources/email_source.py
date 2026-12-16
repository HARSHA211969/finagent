"""Email sources: Gmail API, plus .eml / .mbox files (same parsing, no Google account needed)."""
import base64
import email
import mailbox
from datetime import datetime
from email import policy
from email.utils import parsedate_to_datetime
from pathlib import Path

from .. import config
from ..schemas import RawMessage

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]


def _body_from_email(msg: email.message.EmailMessage) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        return part.get_content()
    except Exception:
        return (part.get_payload(decode=True) or b"").decode("utf-8", "replace")


def from_email_message(msg: email.message.EmailMessage) -> RawMessage | None:
    body = _body_from_email(msg)
    if not body.strip():
        return None
    try:
        at = parsedate_to_datetime(msg["Date"]) if msg["Date"] else datetime.now()
    except (TypeError, ValueError):
        at = datetime.now()
    mid = (msg["Message-ID"] or "").strip("<> ")
    sender, subject = str(msg["From"] or ""), str(msg["Subject"] or "")
    return RawMessage(source_message_id=f"email:{mid}" if mid else RawMessage.make_id("email", sender, subject, body),
                      source="email", sender=sender, subject=subject, received_at=at.replace(tzinfo=None),
                      body=body[:50_000])


def from_eml_bytes(raw: bytes) -> RawMessage | None:
    return from_email_message(email.message_from_bytes(raw, policy=policy.default))


def from_mbox(path: str | Path) -> list[RawMessage]:
    out = []
    for m in mailbox.mbox(str(path), factory=lambda f: email.message_from_binary_file(f, policy=policy.default)):
        r = from_email_message(m)
        if r:
            out.append(r)
    return out


# ---------------------------------------------------------------- Gmail API
def gmail_service():
    """OAuth (read-only). First run opens a browser for consent and saves a token file."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    creds = None
    if config.GMAIL_TOKEN.exists():
        creds = Credentials.from_authorized_user_file(str(config.GMAIL_TOKEN), SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not config.GMAIL_CREDENTIALS.exists():
                raise FileNotFoundError(f"Put your OAuth client JSON at {config.GMAIL_CREDENTIALS} (see README)")
            creds = InstalledAppFlow.from_client_secrets_file(str(config.GMAIL_CREDENTIALS), SCOPES).run_local_server(port=0)
        config.GMAIL_TOKEN.parent.mkdir(parents=True, exist_ok=True)
        config.GMAIL_TOKEN.write_text(creds.to_json())
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def from_gmail(query: str | None = None, max_results: int = 100) -> list[RawMessage]:
    svc = gmail_service()
    ids, page = [], None
    while len(ids) < max_results:
        resp = svc.users().messages().list(userId="me", q=query or config.GMAIL_QUERY, pageToken=page,
                                           maxResults=min(100, max_results - len(ids))).execute()
        ids += [m["id"] for m in resp.get("messages", [])]
        page = resp.get("nextPageToken")
        if not page:
            break
    out = []
    for gid in ids:
        raw = svc.users().messages().get(userId="me", id=gid, format="raw").execute()["raw"]
        r = from_eml_bytes(base64.urlsafe_b64decode(raw))
        if r:
            out.append(r.model_copy(update={"source_message_id": f"gmail:{gid}"}))
    return out
