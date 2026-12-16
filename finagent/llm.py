"""OpenAI-compatible LLM access for cloud APIs and local Ollama, with token/cost metering.

Calls go through Langfuse's OpenAI wrapper when it's installed, so every generation is traced.
"""
import json
import os
import random
import re
import threading
import time
from functools import lru_cache

import openai

from . import config

# Free tiers allow only a few requests per minute. LLM_MIN_INTERVAL spaces calls out (seconds);
# 429 / 5xx / timeouts are retried with exponential backoff, honouring Retry-After when sent.
MIN_INTERVAL = float(os.getenv("LLM_MIN_INTERVAL", 0))
MAX_RETRIES = int(os.getenv("LLM_MAX_RETRIES", 6))
_RETRYABLE = (openai.RateLimitError, openai.APITimeoutError, openai.APIConnectionError, openai.InternalServerError)
_last_call = {"t": 0.0}
_throttle_lock = threading.Lock()

from .tracing import ENABLED as _TRACING

if _TRACING:
    from langfuse.openai import OpenAI  # traced drop-in
else:
    from openai import OpenAI


class Meter:
    """Thread-safe usage counter (eval uses it for cost per 100 receipts)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.calls = self.prompt_tokens = self.completion_tokens = 0
        self.cost_usd = 0.0

    def add(self, provider: str, usage):
        if not usage:
            return
        p = config.PROVIDERS.get(provider, {})
        with self.lock:
            self.calls += 1
            self.prompt_tokens += usage.prompt_tokens or 0
            self.completion_tokens += usage.completion_tokens or 0
            self.cost_usd += ((usage.prompt_tokens or 0) * p.get("price_in", 0)
                              + (usage.completion_tokens or 0) * p.get("price_out", 0)) / 1e6


METER = Meter()
_active = {"provider": config.DEFAULT_PROVIDER}


def active_provider() -> str:
    return _active["provider"]


def set_provider(name: str):
    if name != "none" and name not in config.PROVIDERS:
        raise ValueError(f"unknown provider {name}")
    _active["provider"] = name


def available(provider: str | None = None) -> bool:
    return config.provider_ready(provider or active_provider())


@lru_cache(maxsize=4)
def _client(provider: str):
    p = config.PROVIDERS[provider]
    return OpenAI(api_key=p["api_key"], base_url=p["base_url"], timeout=60, max_retries=0)  # we retry ourselves


def _throttle():
    if MIN_INTERVAL <= 0:
        return
    with _throttle_lock:
        wait = _last_call["t"] + MIN_INTERVAL - time.time()
        if wait > 0:
            time.sleep(wait)
        _last_call["t"] = time.time()


def _retry_after(err) -> float | None:
    try:
        v = err.response.headers.get("retry-after")
        return float(v) if v else None
    except Exception:
        return None


def _create_with_retries(provider: str, kwargs: dict):
    for attempt in range(MAX_RETRIES + 1):
        _throttle()
        try:
            return _client(provider).chat.completions.create(**kwargs)
        except _RETRYABLE as e:
            if attempt == MAX_RETRIES:
                raise
            delay = _retry_after(e) or min(60.0, 2 ** (attempt + 1)) + random.uniform(0, 1)
            print(f"  [llm] {type(e).__name__}, retrying in {delay:.0f}s ({attempt + 1}/{MAX_RETRIES})", flush=True)
            time.sleep(delay)


def chat_json(messages: list[dict], kind: str = "extract", provider: str | None = None,
              name: str | None = None) -> dict:
    """One JSON-mode completion. kind = 'extract' | 'sql' picks the model from the provider profile."""
    provider = provider or active_provider()
    if not available(provider):
        raise RuntimeError(f"LLM provider '{provider}' is not configured (see .env.example)")
    model = config.PROVIDERS[provider][f"{kind}_model"]
    kwargs = dict(model=model, messages=messages, temperature=0, response_format={"type": "json_object"})
    if name and OpenAI.__module__.startswith("langfuse"):
        kwargs["name"] = name  # label in Langfuse
    t0 = time.time()
    resp = _create_with_retries(provider, kwargs)
    METER.add(provider, resp.usage)
    text = resp.choices[0].message.content or "{}"
    return {"data": _parse_json(text), "latency_s": time.time() - t0, "model": model}


def _parse_json(text: str) -> dict:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)  # some local models wrap JSON in prose or ``` fences
        if m:
            return json.loads(m.group(0))
        raise
