"""LLM extraction for messages the rules can't handle confidently.

The model must return the Extraction schema; Pydantic validates it, and one repair attempt
is made with the validation error. Its self-reported confidence is then capped by checks we
can verify (is the amount literally in the text? is the merchant?), never trusted blindly.
"""
import json
import re

from pydantic import ValidationError

from .. import config
from ..llm import chat_json
from ..schemas import Extraction
from ..tracing import observe

SYSTEM = """You extract structured data from Indian bank alerts, UPI messages, receipts and bills.
Return ONLY a JSON object with these keys:
  is_transaction (bool), noise_type ("promo"|"otp"|"reminder"|"spam"|"info"|null),
  merchant (str|null), gross_amount (str|null), net_amount (str|null), direction ("debit"|"credit"|null),
  status ("success"|"failed"|"pending"|null),
  txn_type ("payment"|"transfer"|"mandate"|"bill"|"booking"|"refund"|"cancellation"|"salary"|"atm"|null),
  reference_id (str|null), original_reference_id (str|null), txn_date ("YYYY-MM-DD"|null),
  category (one of: {cats}; or null), confidence_score (0..1)

Definitions:
- Not a transaction (is_transaction=false): OTPs, offers/ads, due-date or pre-debit reminders, statement
  generated notices, balance enquiries, scams. Set noise_type and leave other fields null.
- net_amount = money that actually moved. gross_amount = amount before discounts/coupons or cancellation
  charges (gross = net + discount); equal to net when there is none. Never include "Avl bal" amounts.
- status: "failed" for declined / failed / returned unpaid / could not be processed (money did not move).
- txn_type: "mandate" for AutoPay / e-NACH / e-mandate; "transfer" for person-to-person;
  "refund" / "cancellation" are credits; for them put the reversed payment's id (pay_..., PNR, order id)
  in original_reference_id.
- reference_id: UPI Ref / RRN / UTR, gateway payment id, bill no, PNR or booking id, exactly as written.
- merchant: the business or person on the other side, short and clean ("Swiggy", not "swiggy@icici").
- txn_date: the transaction date in the message (dd/mm is day first). Not a future travel date.
- confidence_score: how sure you are that every field is right. Use < 0.85 if anything is guessed."""


def _verify_cap(ex: Extraction, text: str) -> tuple[float, list[str]]:
    """Cap confidence with checks against the source text."""
    cap, why = 1.0, []
    if not ex.is_transaction:
        return cap, why
    flat = text.replace(",", "")
    amt = f"{ex.net_amount:.2f}".rstrip("0").rstrip(".")
    if amt not in flat:
        cap, why = min(cap, 0.6), why + ["net_amount not found in text"]
    if ex.merchant:
        tokens = [w for w in re.findall(r"[a-z]{3,}", ex.merchant.lower())]
        if tokens and not any(w in text.lower() for w in tokens):
            cap, why = min(cap, 0.7), why + ["merchant not found in text"]
    if ex.reference_id and ex.reference_id.lower() not in text.lower().replace(" ", ""):
        cap, why = min(cap, 0.8), why + ["reference_id not found in text"]
    return cap, why


@observe(name="llm_extract")
def llm_extract(text: str, sender: str = "", subject: str = "", provider: str | None = None):
    """Returns (Extraction | None, confidence, reasons)."""
    user = f"Sender: {sender}\nSubject: {subject}\n---\n{text[:6000]}"
    messages = [{"role": "system", "content": SYSTEM.format(cats=", ".join(config.CATEGORIES))},
                {"role": "user", "content": user}]
    last_err = None
    for attempt in range(2):
        data = chat_json(messages, kind="extract", provider=provider, name="extract")["data"]
        data = {k: data.get(k) for k in Extraction.model_fields if k in data}
        data.setdefault("confidence_score", 0.5)
        try:
            ex = Extraction(**data)
            cap, why = _verify_cap(ex, text)
            conf = min(ex.confidence_score, cap)
            return ex.model_copy(update={"confidence_score": conf}), conf, why
        except (ValidationError, TypeError, ValueError) as e:
            last_err = str(e)[:800]
            messages += [{"role": "assistant", "content": json.dumps(data, default=str)},
                         {"role": "user", "content": f"That JSON failed validation:\n{last_err}\n"
                                                     f"Fix it and return the corrected JSON only."}]
    return None, 0.0, [f"LLM output invalid: {last_err}"]
