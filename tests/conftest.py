import os
import sys
import tempfile
from pathlib import Path

import pytest

_tmp = tempfile.mkdtemp(prefix="finagent_test_")
os.environ["DB_PATH"] = str(Path(_tmp) / "ledger.sqlite")
os.environ["CHECKPOINT_PATH"] = str(Path(_tmp) / "ck.sqlite")
os.environ["LLM_PROVIDER"] = "none"
os.environ.pop("LANGFUSE_PUBLIC_KEY", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture
def fresh_db():
    from finagent import db, llm
    llm.set_provider("none")
    db.init_db()
    db.reset_db()
    yield db


@pytest.fixture
def golden():
    from finagent.sources.golden import load_golden
    return load_golden()
