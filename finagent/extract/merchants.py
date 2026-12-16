"""Merchant display names and categories: rules -> merchant cache -> (LLM) -> 'Other'."""
import re

from .. import db

# UPI handle / raw token -> display name. Extend freely; unknown handles fall back to a cleaned name.
ALIASES = {
    "swiggy": "Swiggy", "zomato": "Zomato", "blinkit": "Blinkit", "zeptonow": "Zepto", "zepto": "Zepto",
    "uber": "Uber", "olacabs": "Ola", "ola": "Ola", "rapido": "Rapido", "bookmyshow": "BookMyShow",
    "amazon": "Amazon", "amzn": "Amazon", "flipkart": "Flipkart", "myntra": "Myntra", "netflix": "Netflix",
    "spotify": "Spotify", "irctc": "IRCTC", "hpcl": "HPCL Petrol Pump", "apollo": "Apollo Pharmacy",
    "cred": "CRED",
}

ACRONYMS = {"HPCL", "BPCL", "IOCL", "SBI", "ATM", "IRCTC", "ACT", "TSSPDCL", "BESCOM", "LIC", "HDFC", "ICICI", "PVR", "KFC"}

CATEGORY_RULES = [  # (regex on merchant, category). First match wins; keep specific before generic.
    (r"swiggy instamart|blinkit|zepto|bigbasket|dmart|kirana|supermarket|fresh|grocer", "Groceries"),
    (r"swiggy|zomato|eatsure|dominos|faasos", "Food delivery"),
    (r"biryani|cafe|coffee|restaurant|chutneys|jiva|dhaba|kitchen|bakery|chai|bistro|pizza|bar\b", "Dining out"),
    (r"uber|ola\b|rapido|metro|redbus|namma yatri", "Transport"),
    (r"hpcl|bpcl|iocl|indian oil|petrol|fuel|shell", "Fuel"),
    (r"irctc|indigo|air india|vistara|makemytrip|goibibo|cleartrip|ixigo", "Travel"),
    (r"netflix|spotify|hotstar|prime video|youtube premium|jiocinema|zee5", "Subscriptions"),
    (r"amazon|flipkart|myntra|ajio|croma|decathlon|meesho|nykaa|reliance digital", "Shopping"),
    (r"tsspdcl|bescom|electricity|fibernet|broadband|airtel|jio|vodafone|\bvi\b|water board|gas", "Utilities"),
    (r"unacademy|udemy|coursera|coaching|academy|school|college|university|book depot|byju", "Education"),
    (r"apollo|pharm|hospital|clinic|medplus|1mg|diagnostic|cult\.?fit|gym|fitness", "Health"),
    (r"bookmyshow|pvr|inox|cinema|gaming", "Entertainment"),
    (r"\batm\b", "Cash"),
]


def display_name(raw: str) -> str:
    """'swiggy@icici' -> 'Swiggy'; 'BAJAJ FINANCE LTD' -> 'Bajaj Finance'; 'raviteja93@oksbi' -> 'Raviteja'."""
    s = raw.strip().strip(".,;:-*")
    if "@" in s:
        s = s.split("@")[0]
    s = re.sub(r"[._-]+", " ", s)
    s = re.sub(r"\d+", "", s).strip()
    low = s.lower().replace(" ", "")
    for k, v in ALIASES.items():
        if low == k or low.startswith(k) and len(low) - len(k) <= 6 and k not in ("ola", "cred"):
            return v
    s = re.sub(r"\b(PVT|PRIVATE|LTD|LIMITED|INDIA|SERVICES|ENTERTAINMENT|TECHNOLOGIES|ORDER|PAYMENT|PAY)\b\.?",
               "", s, flags=re.I)
    s = re.sub(r"\s+", " ", s).strip()
    if not s:
        return raw.strip()
    if (s.isupper() or s.islower()) and len(s) > 3:
        s = " ".join(w.upper() if w.upper() in ACRONYMS else w.title() for w in s.split())
    return s


def merchant_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def categorize(merchant: str | None, txn_type: str | None, direction: str | None) -> tuple[str | None, str]:
    """Returns (category or None, source). None means 'ask the LLM or default to Other'."""
    if txn_type in ("salary",):
        return "Income", "rule"
    if txn_type == "atm":
        return "Cash", "rule"
    if not merchant:
        return None, "none"
    cached = db.cached_category(merchant_key(merchant))
    if cached:
        return cached, "cache"
    low = merchant.lower()
    if direction == "credit" and "cashback" in low or merchant == "CRED":
        return "Income", "rule"
    for pattern, cat in CATEGORY_RULES:
        if re.search(pattern, low):
            return cat, "rule"
    if txn_type == "transfer":
        return "Transfers", "rule"
    return None, "none"
