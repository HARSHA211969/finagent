"""Thin wrapper around Langfuse (SDK v5).

Every Langfuse call goes through this file, so:
  * without LANGFUSE_PUBLIC_KEY/SECRET_KEY the app runs with tracing fully off (no warnings), and
  * when the SDK renames something between major versions, you fix it in one place.
"""
import os
from contextlib import contextmanager, nullcontext

ENABLED = bool(os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY"))
_client = None
_propagate = None

if ENABLED:
    try:
        from langfuse import get_client, observe  # noqa: F401
        _client = get_client()
        try:
            from langfuse import propagate_attributes as _propagate
        except ImportError:
            _propagate = None
    except Exception:
        ENABLED = False

if not ENABLED:
    def observe(*dargs, **dkwargs):  # no-op decorator, same call shapes as langfuse.observe
        if dargs and callable(dargs[0]) and not dkwargs:
            return dargs[0]
        return lambda fn: fn


def span_metadata(**kw):
    """Attach metadata to the currently active span."""
    if not _client:
        return
    try:
        _client.update_current_span(metadata={k: v for k, v in kw.items() if v is not None})
    except Exception:
        pass


@contextmanager
def trace_attributes(user_id=None, session_id=None, tags=None, metadata=None):
    """Trace-level attributes applied to every observation created inside the block."""
    if not _propagate:
        with nullcontext():
            yield
        return
    md = {k: str(v)[:200] for k, v in (metadata or {}).items()}  # Langfuse wants dict[str, str]
    kwargs = {k: v for k, v in dict(user_id=user_id, session_id=session_id, tags=tags,
                                    metadata=md or None).items() if v}
    with _propagate(**kwargs):
        yield


def current_trace_id():
    try:
        return _client.get_current_trace_id() if _client else None
    except Exception:
        return None


def flush():
    if _client:
        try:
            _client.flush()
        except Exception:
            pass
