"""Settings from environment variables (.env). See .env.example for every option."""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("DATA_DIR", ROOT / "data"))
DB_PATH = Path(os.getenv("DB_PATH", DATA_DIR / "ledger.sqlite"))
CHECKPOINT_PATH = Path(os.getenv("CHECKPOINT_PATH", DATA_DIR / "checkpoints.sqlite"))

# Human-in-the-loop: extractions below this confidence pause for approval.
REVIEW_THRESHOLD = float(os.getenv("REVIEW_THRESHOLD", 0.85))
SQL_MAX_ATTEMPTS = int(os.getenv("SQL_MAX_ATTEMPTS", 3))
SQL_ROW_LIMIT = int(os.getenv("SQL_ROW_LIMIT", 500))

# ---------------------------------------------------------------- LLM providers
# Any OpenAI-compatible endpoint. Two named profiles so the UI/eval can switch between them.
PROVIDERS = {
    "cloud": {
        "base_url": os.getenv("CLOUD_BASE_URL") or None,  # None = api.openai.com
        "api_key": os.getenv("CLOUD_API_KEY", ""),
        "extract_model": os.getenv("CLOUD_EXTRACT_MODEL", ""),
        "sql_model": os.getenv("CLOUD_SQL_MODEL", ""),
        # USD per 1M tokens, for cost-per-100-receipts in eval
        "price_in": float(os.getenv("CLOUD_PRICE_IN", 0)),
        "price_out": float(os.getenv("CLOUD_PRICE_OUT", 0)),
    },
    "ollama": {
        "base_url": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1"),
        "api_key": "ollama",
        "extract_model": os.getenv("OLLAMA_EXTRACT_MODEL", ""),
        "sql_model": os.getenv("OLLAMA_SQL_MODEL", ""),
        "price_in": 0.0,
        "price_out": 0.0,
    },
}
DEFAULT_PROVIDER = os.getenv("LLM_PROVIDER", "cloud")  # cloud | ollama | none

# Gmail API (optional). Create an OAuth "Desktop app" client in Google Cloud and download JSON.
GMAIL_CREDENTIALS = Path(os.getenv("GMAIL_CREDENTIALS", ROOT / "secrets" / "gmail_credentials.json"))
GMAIL_TOKEN = Path(os.getenv("GMAIL_TOKEN", ROOT / "secrets" / "gmail_token.json"))
GMAIL_QUERY = os.getenv(
    "GMAIL_QUERY",
    "newer_than:90d (from:razorpay OR from:cashfree OR from:petpooja OR from:irctc OR "
    "from:alerts OR subject:(debited OR credited OR receipt OR refund OR payment))")

CATEGORIES = [
    "Food delivery", "Dining out", "Groceries", "Transport", "Fuel", "Shopping", "Subscriptions",
    "Utilities", "Rent", "Travel", "Education", "Health", "Entertainment", "Transfers",
    "Income", "Cash", "Other",
]


def provider_ready(name: str) -> bool:
    if name == "none" or name not in PROVIDERS:
        return False
    p = PROVIDERS[name]
    return bool(p["api_key"] and p["extract_model"] and p["sql_model"])
