"""Deterministic extraction: noise filter, receipt templates, generic bank-alert parser.

Rules are fast, free and exact when they match. Each result carries a confidence score and
the reasons it was lowered, so the graph can decide between: accept, ask the LLM, or ask a human.
"""
import re
from dataclasses import dataclass, field
from datetime import date, datetime

from .merchants import display_name

AMT = r"(?:rs\.?|inr|₹)\s*([\d,]+(?:\.\d{1,2})?)"
AMOUNT_RE = re.compile(AMT, re.I)
NUM_AFTER = r"[:\s|]*(?:rs\.?|inr|₹)?\s*([\d,]+(?:\.\d{1,2})?)"


@dataclass
class RuleResult:
    data: dict
    confidence: float
    template: str
    reasons: list = field(default_factory=list)


# ---------------------------------------------------------------- small parsers
DATE_PATTERNS = [
    (r"\b(\d{4}-\d{2}-\d{2})", ["%Y-%m-%d"]),
    (r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{4})\b", ["%d/%m/%Y", "%d-%m-%Y"]),
    (r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{2})\b", ["%d/%m/%y", "%d-%m-%y"]),
    (r"\b(\d{1,2}[- ]?[A-Za-z]{3}[- ]?\d{4})\b", ["%d-%b-%Y", "%d %b %Y", "%d%b%Y"]),
    (r"\b(\d{1,2}[- ]?[A-Za-z]{3}[- ]?\d{2})\b", ["%d-%b-%y", "%d %b %y", "%d%b%y"]),
]


def parse_date(text: str, near: str | None = None) -> date | None:
    """First date in text (or right after the label `near`)."""
    if near:
        m = re.search(near + r"[:\s]*([^\n|]{6,24})", text, re.I)
        if m:
            d = parse_date(m.group(1))
            if d:
                return d
    for pat, fmts in DATE_PATTERNS:
        for m in re.finditer(pat, text):
            for fmt in fmts:
                try:
                    d = datetime.strptime(m.group(1), fmt).date()
                    if 2000 <= d.year <= 2100:
                        return d
                except ValueError:
                    continue
    return None


def money(s: str | None):
    return s.replace(",", "") if s else None


def labeled(text, *labels):
    for lab in labels:
        m = re.search(rf"{lab}{NUM_AFTER}", text, re.I)
        if m:
            return money(m.group(1))
    return None


def field_value(text, label):
    m = re.search(rf"{label}\s*[:|]\s*([^\n|]+)", text, re.I)
    return m.group(1).strip() if m else None


def strip_balances(text):
    """Avl bal / limit / min due amounts are never the transaction amount."""
    return re.sub(r"(avl\.?\s*(bal|lmt|limit)|available balance|balance|bal)\s*[:\-]?\s*(is\s*)?" + AMT,
                  " ", text, flags=re.I)


# ---------------------------------------------------------------- noise
OTP_RE = re.compile(r"\b(otp|one[- ]time password|verification code)\b", re.I)
REMINDER_RE = re.compile(r"\b(due date|is due|total due|min(imum)? due|will be (auto[- ]?)?debited|pre-debit|"
                         r"statement is generated|bill (for|of) .{0,40} is rs|pay by|due on)\b", re.I)
STRONG_RE = re.compile(r"\b(debited|credited|spent|sent rs|received rs|withdrawn|deposited|paid to|payment successful|"
                       r"refund (of|processed)|amount refunded|declined|has failed|failed|returned unpaid|"
                       r"could not be processed|grand total|total fare|amount paid)\b", re.I)
SPAM_RE = re.compile(r"\b(won|winner|lucky draw|lottery|claim (your|now)|will expire|expire today|kyc .* blocked)\b",
                     re.I)
PROMO_RE = re.compile(r"\b(off|cashback|offer|sale|pre-approved|apply now|use code|shop now|order now|t&c|"
                      r"limited period|free delivery)\b", re.I)
INFO_RE = re.compile(r"\b(available balance|avl bal|pin .{0,20}changed|password changed|registered successfully|"
                     r"login)\b", re.I)


def classify_noise(text: str) -> tuple[str, float] | None:
    """Returns (noise_type, confidence) or None if this looks like a transaction."""
    if OTP_RE.search(text):
        return "otp", 0.97
    if REMINDER_RE.search(text):
        return "reminder", 0.92
    if STRONG_RE.search(text):
        return None
    if SPAM_RE.search(text):
        return "spam", 0.93
    if PROMO_RE.search(text):
        return "promo", 0.92
    if INFO_RE.search(text) or not AMOUNT_RE.search(text):
        return "info", 0.9
    return None


# ---------------------------------------------------------------- receipt templates
def petpooja(t, low):
    if "grand total" not in low or "bill no" not in low:
        return None
    m = re.search(r"^#*\s*(.+)$", t.strip().split("\n")[0])
    net = labeled(t, r"grand total")
    disc = labeled(t, r"discount[:\s|]*-?")
    gross = f"{float(net) + float(disc):.2f}" if net and disc else net
    return {"merchant": m.group(1).strip("# ") if m else None, "net_amount": net, "gross_amount": gross,
            "direction": "debit", "status": "success", "txn_type": "bill",
            "reference_id": (re.search(r"bill no[:\s]*([A-Z0-9-]+)", t, re.I) or [None, None])[1],
            "txn_date": parse_date(t, near="date"), "category": "Dining out"}


def irctc(t, low):
    if "pnr" not in low:
        return None
    pnr = (re.search(r"pnr no[:\s.]*(\d{10})", t, re.I) or [None, None])[1]
    if "cancellation id" in low and "amount refunded" in low:
        return {"merchant": "IRCTC", "gross_amount": labeled(t, r"amount paid"),
                "net_amount": labeled(t, r"amount refunded"), "direction": "credit", "status": "success",
                "txn_type": "cancellation", "reference_id": field_value(t, "cancellation id"),
                "original_reference_id": pnr, "txn_date": parse_date(t, near="refund date")}
    if "total fare" in low:
        amt = labeled(t, r"total fare")
        return {"merchant": "IRCTC", "gross_amount": amt, "net_amount": amt, "direction": "debit",
                "status": "success", "txn_type": "booking", "reference_id": pnr,
                "txn_date": parse_date(t, near="date of booking"), "category": "Travel"}
    return None


def razorpay(t, low, sender):
    if "razorpay" not in low and "razorpay" not in sender.lower():
        return None
    pay_id = (re.search(r"\b(pay_[A-Za-z0-9]{8,20})", t) or [None, None])[1]
    if "refund" in low and "refund id" in low:
        m = re.search(r"initiated by\s+(.+?)\s+for your payment", t, re.I)
        amt = (AMOUNT_RE.search(t) or [None, None])[1]
        return {"merchant": m.group(1) if m else None, "gross_amount": money(amt), "net_amount": money(amt),
                "direction": "credit", "status": "success", "txn_type": "refund",
                "reference_id": field_value(t, "refund id"), "original_reference_id": pay_id,
                "txn_date": parse_date(t, near="processed on")}
    if "autopay" in low and re.search(r"failed|could not be processed", low):
        m = re.search(r"payment of\s*" + AMT + r"\s*to\s+(.+?)\s+on\b", t, re.I)
        return {"merchant": m.group(2) if m else None, "gross_amount": money(m.group(1)) if m else None,
                "net_amount": money(m.group(1)) if m else None, "direction": "debit", "status": "failed",
                "txn_type": "mandate", "reference_id": None, "txn_date": parse_date(t)}
    if "payment successful" in low:
        amt = labeled(t, r"amount\s*\|")
        rrn = field_value(t, "rrn")
        return {"merchant": field_value(t, "paid to"), "gross_amount": amt, "net_amount": amt,
                "direction": "debit", "status": "success", "txn_type": "payment",
                "reference_id": rrn or pay_id, "txn_date": parse_date(t, near="paid on")}
    return None


def cashfree(t, low, sender):
    if "cashfree" not in low and "cashfree" not in sender.lower():
        return None
    amt = labeled(t, r"amount paid")
    status = (field_value(t, "status") or "").lower()
    return {"merchant": field_value(t, "merchant"), "gross_amount": amt, "net_amount": amt, "direction": "debit",
            "status": "success" if status.startswith("succ") else "failed" if "fail" in status else "pending",
            "txn_type": "payment", "reference_id": field_value(t, "transaction id"),
            "txn_date": parse_date(t, near="date")}


NARR_PREFIX = r"^(UPI|IMPS|NEFT|RTGS|POS|ACH|NACH|ECS|BIL|ONL|INB|MMT)\b[\s/:-]*(CR|DR|D|C)?[\s/:-]*"
CITY = r"\b(HYD|HYDERABAD|BLR|BANGALORE|BENGALURU|MUMBAI|DELHI|CHENNAI|PUNE)\b"


def narration_merchant(narr: str) -> str | None:
    """'UPI/6317.../SWIGGY/swiggy@icici' -> Swiggy; 'ACH D- NETFLIX ENTERTAINMENT-HDFC70219' -> Netflix."""
    s = re.sub(NARR_PREFIX, "", narr.strip(), flags=re.I)
    parts = [p.strip() for p in re.split(r"[/*]", s) if p.strip()]
    parts = [p for p in parts if not re.fullmatch(r"[\d\s]+|UPI|P2M|P2A|PAYMENT|DR|CR", p, re.I)]
    if not parts:
        return None
    cand = re.split(r"-(?=[A-Z]{4}\d)|-SALARY\b", parts[0])[0]  # drop '-HDFC70219', '-SALARY ...'
    cand = re.sub(r"\b\d+\b", " ", cand)
    cand = re.sub(CITY, " ", cand, flags=re.I)
    cand = re.sub(r"^[A-Z]{4}0\w{6}-", "", cand.strip())  # IFSC prefix
    return display_name(cand) if cand.strip(" -") else None


def statement_row(t, low):
    if not low.startswith("statement row"):
        return None
    narr = field_value(t, "narration") or ""
    dr, cr = labeled(t, r"debit\s*:"), labeled(t, r"credit\s*:")
    direction = "debit" if dr else "credit"
    if re.search(r"\b(ACH|NACH|ECS|MANDATE|AUTOPAY|SI)\b", narr, re.I) and direction == "debit":
        txn_type = "mandate"
    elif re.search(r"salary", narr, re.I) and direction == "credit":
        txn_type = "salary"
    elif re.search(r"\bATM\b|\bNWD\b|CASH WDL", narr, re.I):
        txn_type = "atm"
    else:
        txn_type = "payment"
    merchant = narration_merchant(narr)
    if txn_type == "salary":
        m = re.search(r"-([A-Z][A-Z .&]{3,60}?)-SALARY", narr)
        merchant = display_name(m.group(1)) if m else merchant
    ref = field_value(t, "ref") or (re.search(r"\b(\d{12})\b", narr) or [None, None])[1]
    return {"merchant": merchant, "gross_amount": dr or cr, "net_amount": dr or cr, "direction": direction,
            "status": "success", "txn_type": txn_type, "reference_id": ref, "txn_date": parse_date(t, near="date")}


# ---------------------------------------------------------------- generic bank / card / UPI alert
FAIL_RE = re.compile(r"\b(failed|declined|returned unpaid|could not be processed|unsuccessful|rejected)\b", re.I)
CREDIT_RE = re.compile(r"\b(credited (by|with)|received|deposited|refund(ed)?)\b", re.I)
DEBIT_RE = re.compile(r"\b(debited|spent|sent|withdrawn|paid|purchase|debit of|transaction of|txn of|using your)\b", re.I)
REF_RES = [r"\bUPI\s*Ref(?:\s*No)?[:.\s]*([A-Z0-9]{6,22})", r"\bRef(?:\s*no)?\b[:.\s]*([A-Z0-9]{6,22})",
           r"\bRefno\b[:.\s]*([A-Z0-9]{6,22})", r"\bUPI[:/]\s*([0-9]{12})", r"UPI/P2[MA]/(\d{6,22})",
           r"\bRRN[:\s]*(\d{6,22})", r"Authori[sz]ation code[:\s-]*([A-Z0-9]{4,10})", r"Txn#\s*([A-Z0-9]{4,22})",
           r"\bUTR[:\s]*([A-Z0-9]{8,22})"]
STOP = r"(?=\s+(?:on|ref|refno|upi|avl|via|for|is|has|presented|credited|was)\b|[.;,(\n]|$)"
MERCHANT_RES = [
    r"^To\s+(.+)$",                                               # HDFC multiline
    r"\btrf to\s+(.+?)" + STOP,                                   # SBI
    r";\s*(.+?)\s+credited\b",                                    # ICICI
    r"UPI/P2[MA]/\d+/(.+)$",                                      # Axis
    r"\b(?:at|towards)\s+(?!ATM\b)(.+?)" + STOP,                  # card / mandate
    r"\bfor\s+((?!e-mandate|NEFT)[A-Z][A-Z .&']{2,40}?)" + STOP,  # e-NACH / AutoPay "for BAJAJ FINANCE LTD"
    r"\bto\s+(?:VPA\s+)?([\w.\-]+@[\w]+)",                       # "to (VPA) swiggy@icici"
    r"\bfrom\s+(?:VPA\s+)?(?!A/?c\b)([\w.\-]+@[\w]+)",           # credits from a VPA
    r"\bfrom\s+(?!A/?c\b|your\b)([A-Z][A-Z .]{2,40}?)" + STOP,   # "from CRED CASHBACK"
]


def generic_alert(t, low):
    body = strip_balances(t)
    amts = [money(a) for a in AMOUNT_RE.findall(body)]
    if not amts:
        m = re.search(r"\b(?:debited|credited) (?:by|for|with)\s*([\d,]+\.\d{2})", body, re.I)
        amts = [money(m.group(1))] if m else []
    if not amts:
        return None, ["no amount"]
    reasons = []
    if len(set(amts)) > 1:
        reasons.append("several amounts")
    status = "failed" if FAIL_RE.search(t) else "success"
    is_credit = bool(CREDIT_RE.search(t)) and not re.search(r"\b(debited|spent|withdrawn)\b", t, re.I)
    if re.search(r"\bdeposited\b", t, re.I):
        is_credit = True
    direction = "credit" if is_credit else "debit"
    if not is_credit and not DEBIT_RE.search(t) and status == "success":
        reasons.append("direction unclear")

    if re.search(r"\b(e-?mandate|e-?nach|nach|autopay|standing instruction|umrn)\b", t, re.I):
        txn_type = "mandate"
    elif re.search(r"\batm\b", t, re.I) and re.search(r"withdrawn|withdrawal", t, re.I):
        txn_type = "atm"
    elif re.search(r"\bsalary\b", t, re.I) and direction == "credit":
        txn_type = "salary"
    elif re.search(r"\brefund", t, re.I) and direction == "credit":
        txn_type = "refund"
    elif direction == "credit" and re.search(r"\bfrom\s+[\w.\-]+@", t):
        txn_type = "transfer"
    else:
        txn_type = "payment"

    merchant = None
    if txn_type == "salary":
        m = re.search(r"-([A-Z][A-Z .&]{3,60}?)-SALARY", t)
        merchant = m.group(1) if m else None
    elif txn_type == "atm":
        bank = re.search(r"-\s*(SBI|HDFC|ICICI|AXIS|KOTAK)\b|\b(SBI|HDFC|ICICI|Axis|Kotak)\b", t)
        merchant = f"{(bank.group(1) or bank.group(2)).upper()} ATM" if bank else "ATM"
    else:
        for rx in MERCHANT_RES:
            m = re.search(rx, t, re.I | re.M)
            cand = m.group(1).strip() if m else ""
            if cand and re.match(r"[A-Za-z]", cand) and not re.search(r"\b(a/?c|acct|account|card)\b", cand, re.I):
                merchant = m.group(1).strip()
                break
    if merchant:
        merchant = display_name(merchant)
    else:
        reasons.append("no merchant")

    ref = None
    for rx in REF_RES:
        m = re.search(rx, t, re.I)
        if m and not re.fullmatch(r"(NO|NOT|UPI)", m.group(1), re.I):
            ref = m.group(1)
            break
    d = parse_date(t)
    if d is None:
        reasons.append("no date")
    if txn_type == "payment" and direction == "debit" and merchant and re.match(r"^[A-Z][a-z]+ [A-Z][a-z]+$", merchant) \
            and re.search(r"@ok(axis|sbi|hdfcbank|icici)|\bP2A\b", t):
        txn_type = "transfer"
    return {"merchant": merchant, "gross_amount": amts[0], "net_amount": amts[0], "direction": direction,
            "status": status, "txn_type": txn_type, "reference_id": ref, "txn_date": d}, reasons


# ---------------------------------------------------------------- entry point
def extract(text: str, sender: str = "", received_at: datetime | None = None) -> RuleResult:
    low = text.lower()
    noise = None if low.startswith("statement row") else classify_noise(text)
    if noise:
        return RuleResult({"is_transaction": False, "noise_type": noise[0]}, noise[1], "noise")

    for name, fn in [("petpooja", lambda: petpooja(text, low)), ("irctc", lambda: irctc(text, low)),
                     ("razorpay", lambda: razorpay(text, low, sender)), ("cashfree", lambda: cashfree(text, low, sender)),
                     ("statement", lambda: statement_row(text, low))]:
        data = fn()
        if data:
            reasons = [f"no {k}" for k in ("merchant", "net_amount", "txn_date") if not data.get(k)]
            if not data.get("txn_date") and received_at:
                data["txn_date"] = received_at.date()
            conf = 0.97 - 0.3 * ("no merchant" in reasons) - 0.4 * ("no net_amount" in reasons) \
                - 0.1 * ("no txn_date" in reasons)
            return RuleResult({"is_transaction": True, **data}, max(conf, 0.05), name, reasons)

    data, reasons = generic_alert(text, low)
    if data is None:
        return RuleResult({"is_transaction": False, "noise_type": "info"}, 0.5, "none", reasons)
    if data["txn_date"] is None and received_at:
        data["txn_date"] = received_at.date()
    conf = 0.95
    conf -= 0.35 if "no merchant" in reasons else 0
    conf -= 0.15 if "no date" in reasons else 0
    conf -= 0.10 if "several amounts" in reasons else 0
    conf -= 0.20 if "direction unclear" in reasons else 0
    return RuleResult({"is_transaction": True, **data}, round(max(conf, 0.05), 2), "bank_alert", reasons)
