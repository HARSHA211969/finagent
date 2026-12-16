"""Data contracts. Everything that crosses a boundary (LLM output, API, DB, MCP) is one of these.

Money is Decimal with 2 places in Python and integer paise in the database, so no float
rounding ever reaches the ledger.
"""
import hashlib
import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .config import CATEGORIES

TWO_PLACES = Decimal("0.01")
MAX_AMOUNT = Decimal("10000000")  # ₹1 crore: anything bigger in a personal alert is a parse error


class Direction(str, Enum):
    debit = "debit"
    credit = "credit"


class Status(str, Enum):
    success = "success"
    failed = "failed"    # declined card, failed UPI, bounced mandate: never counts as spend
    pending = "pending"


class TxnType(str, Enum):
    payment = "payment"            # UPI / card / netbanking purchase
    transfer = "transfer"          # person-to-person
    mandate = "mandate"            # AutoPay / e-NACH / standing instruction
    bill = "bill"                  # itemized bill (e.g. Petpooja restaurant bill)
    booking = "booking"            # ticket booking (IRCTC, airlines)
    refund = "refund"
    cancellation = "cancellation"  # cancellation refund (e.g. IRCTC PNR)
    salary = "salary"
    atm = "atm"


NoiseType = Literal["promo", "otp", "reminder", "spam", "info"]


# ---------------------------------------------------------------- input
class RawMessage(BaseModel):
    """One alert/receipt from any source, before extraction."""
    model_config = ConfigDict(str_strip_whitespace=True)

    source_message_id: str = Field(min_length=4, max_length=200)
    source: Literal["sms", "email", "pdf", "manual"]
    sender: str = ""
    subject: str = ""
    received_at: datetime
    body: str = Field(min_length=1, max_length=50_000)

    @staticmethod
    def make_id(source: str, *parts: str) -> str:
        """Stable id from content, for sources that have no native id (SMS, PDF rows)."""
        h = hashlib.sha256("\x1f".join([source, *parts]).encode()).hexdigest()[:20]
        return f"{source}:{h}"


# ---------------------------------------------------------------- extraction
class Extraction(BaseModel):
    """What the extractor (rules or LLM) must return for every message."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, use_enum_values=True)

    is_transaction: bool
    noise_type: NoiseType | None = None

    merchant: str | None = Field(None, max_length=80)
    gross_amount: Decimal | None = None  # billed amount before discounts / cancellation charges
    net_amount: Decimal | None = None    # money that actually moved
    direction: Direction | None = None
    status: Status | None = None
    txn_type: TxnType | None = None
    reference_id: str | None = None           # UPI RRN, Razorpay pay_ id, PNR, bill no...
    original_reference_id: str | None = None  # for refunds/cancellations: the payment being reversed
    txn_date: date | None = None
    category: str | None = None
    confidence_score: float = Field(ge=0.0, le=1.0)

    @field_validator("merchant")
    @classmethod
    def clean_merchant(cls, v):
        if v is None:
            return v
        v = re.sub(r"\s+", " ", v).strip(" .,-*")
        if not v or re.fullmatch(r"[\d\W_]+", v):
            raise ValueError("merchant must contain letters")
        return v

    @field_validator("gross_amount", "net_amount", mode="before")
    @classmethod
    def parse_amount(cls, v):
        if v is None or v == "":
            return None
        if isinstance(v, str):
            v = re.sub(r"[₹,\s]|INR|Rs\.?", "", v, flags=re.I)
        d = Decimal(str(v)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        if d <= 0 or d > MAX_AMOUNT:
            raise ValueError(f"amount {d} out of range (0, {MAX_AMOUNT}]")
        return d

    @field_validator("reference_id", "original_reference_id", mode="before")
    @classmethod
    def clean_ref(cls, v):
        if v is None or str(v).strip() == "":
            return None
        v = re.sub(r"\s+", "", str(v)).upper()
        if not re.fullmatch(r"[A-Z0-9_\-/]{4,40}", v):
            raise ValueError(f"reference id {v!r} has an unexpected format")
        return v

    @field_validator("category")
    @classmethod
    def known_category(cls, v):
        if v is not None and v not in CATEGORIES:
            raise ValueError(f"category must be one of {CATEGORIES}")
        return v

    @model_validator(mode="after")
    def consistent(self):
        if not self.is_transaction:
            if self.noise_type is None:
                raise ValueError("noise needs a noise_type")
            return self
        missing = [f for f in ("merchant", "gross_amount", "net_amount", "direction", "status",
                               "txn_type", "txn_date") if getattr(self, f) is None]
        if missing:
            raise ValueError(f"transaction missing fields: {missing}")
        if self.net_amount > self.gross_amount:
            raise ValueError("net_amount cannot exceed gross_amount")
        if self.txn_type in ("refund", "cancellation", "salary") and self.direction != "credit":
            raise ValueError(f"{self.txn_type} must be a credit")
        if self.txn_type in ("bill", "booking", "atm", "mandate") and self.direction != "debit":
            raise ValueError(f"{self.txn_type} must be a debit")
        return self


def to_paise(amount: Decimal) -> int:
    return int((amount * 100).to_integral_value(rounding=ROUND_HALF_UP))


# ---------------------------------------------------------------- query answers
class QueryPlan(BaseModel):
    """What the LLM returns for an analytics question. Python does the math, not the LLM."""
    model_config = ConfigDict(extra="ignore")

    sql: str
    aggregation: Literal["sum", "count", "avg", "max", "min", "list", "group_sum", "group_count"]
    value_column: str | None = "amount"
    group_column: str | None = None
    label: str = "result"


class QueryAnswer(BaseModel):
    question: str
    answer: str
    value: float | None = None
    groups: list[dict] = []
    transaction_ids: list[int] = []
    sql: str | None = None
    attempts: int = 0
    errors: list[str] = []
    ok: bool = True
