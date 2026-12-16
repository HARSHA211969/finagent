from datetime import date, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from finagent.extract.rules import extract
from finagent.schemas import Extraction, RawMessage, to_paise
from finagent.sources import email_source, pdf_statement, sms
from finagent.sources.text_utils import clean_text

BASE = dict(is_transaction=True, merchant="Swiggy", gross_amount="412.00", net_amount="412.00", direction="debit",
            status="success", txn_type="payment", txn_date="2026-10-04", confidence_score=0.9)


def test_amount_parsing_and_paise():
    ex = Extraction(**{**BASE, "gross_amount": "₹1,24,999.50", "net_amount": "Rs. 1,24,999.50"})
    assert ex.net_amount == Decimal("124999.50") and to_paise(ex.net_amount) == 12499950


@pytest.mark.parametrize("bad", [
    {"net_amount": "500", "gross_amount": "400"},          # net > gross
    {"net_amount": "0"},                                   # non-positive
    {"merchant": "1234"},                                  # no letters
    {"reference_id": "has spaces & symbols!"},
    {"txn_type": "refund"},                                # refund must be credit
    {"category": "Snacks"},                                # unknown category
    {"merchant": None},                                    # missing field
    {"confidence_score": 1.5},
])
def test_validators_reject(bad):
    with pytest.raises(ValidationError):
        Extraction(**{**BASE, **bad})


def test_noise_needs_type():
    with pytest.raises(ValidationError):
        Extraction(is_transaction=False, confidence_score=0.9)
    assert Extraction(is_transaction=False, noise_type="otp", confidence_score=0.9).noise_type == "otp"


def test_rules_on_golden_regression(golden):
    """Guardrail: rules must keep >= 95% of golden messages fully correct on core fields."""
    ok = total = 0
    for m in golden["messages"]:
        e = m["expected"]
        r = extract(clean_text(m["body"]), m["sender"], datetime.fromisoformat(m["received_at"]))
        total += 1
        if not e["is_transaction"]:
            ok += r.data["is_transaction"] is False and r.data["noise_type"] == e["noise_type"]
            continue
        d = r.data
        ok += (d.get("is_transaction") and d.get("net_amount") and abs(float(d["net_amount"]) - float(e["net_amount"])) < 0.01
               and d.get("direction") == e["direction"] and d.get("status") == e["status"]
               and str(d.get("txn_date")) == e["txn_date"])
    assert ok / total >= 0.95, f"{ok}/{total}"


def test_balance_amount_is_never_the_transaction_amount():
    r = extract("Rs 2,000.00 debited from a/c **4521 on 14-11-26. Avl bal Rs 18,230.00")
    assert r.data["net_amount"] == "2000.00"
    assert r.confidence < 0.85  # no merchant -> must go to human review


def test_reminder_with_debit_word_is_noise():
    r = extract("Pre-debit notification: Rs.649.00 will be debited from A/c XX4521 on 05-11-26 towards NETFLIX")
    assert r.data == {"is_transaction": False, "noise_type": "reminder"}


def test_sms_splitting_keeps_multiline_messages():
    msgs = sms.from_text("Sent Rs.10.00\nFrom HDFC Bank A/C *1\nTo X\n\nOTP is 1234", received_at=datetime(2026, 1, 1))
    assert len(msgs) == 2 and msgs[0].body.count("\n") == 2
    assert msgs[0].source_message_id == sms.from_text("Sent Rs.10.00\nFrom HDFC Bank A/C *1\nTo X")[0].source_message_id


def test_eml_html_receipt():
    raw = (b"From: no-reply@razorpay.com\r\nSubject: Payment successful\r\nDate: Tue, 08 Dec 2026 10:00:00 +0530\r\n"
           b"Message-ID: <x1@rzp>\r\nContent-Type: text/html\r\n\r\n<html><body><h2>Payment successful</h2><table>"
           b"<tr><td>Paid to</td><td>Zepto</td></tr><tr><td>Amount</td><td>&#8377;450.00</td></tr>"
           b"<tr><td>Payment ID</td><td>pay_ABCDEFGH123456</td></tr><tr><td>Paid on</td><td>08 Dec 2026, 10:00 AM</td></tr>"
           b"</table></body></html>")
    m = email_source.from_eml_bytes(raw)
    assert m.source_message_id == "email:x1@rzp"
    r = extract(clean_text(m.body), m.sender)
    assert r.data["merchant"] == "Zepto" and r.data["net_amount"] == "450.00"
    assert r.data["reference_id"] == "pay_ABCDEFGH123456" and r.data["txn_date"] == date(2026, 12, 8)


def test_pdf_statement(tmp_path):
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    pdf = root / "data" / "sample_statement.pdf"
    if not pdf.exists():
        subprocess.run([sys.executable, str(root / "scripts" / "make_sample_pdf.py")], check=True)
    msgs = pdf_statement.from_pdf(pdf)
    assert len(msgs) == 7
    rs = [extract(clean_text(m.body)) for m in msgs]
    assert [r.data["merchant"] for r in rs][:4] == ["Acme Analytics", "Swiggy", "Blinkit", "Netflix"]
    assert rs[0].data["txn_type"] == "salary" and rs[3].data["txn_type"] == "mandate"
    assert all(r.confidence >= 0.85 for r in rs)


def test_raw_message_id_is_stable():
    a = RawMessage.make_id("sms", "AD-HDFCBK", "body")
    assert a == RawMessage.make_id("sms", "AD-HDFCBK", "body") != RawMessage.make_id("sms", "AD-HDFCBK", "body2")
