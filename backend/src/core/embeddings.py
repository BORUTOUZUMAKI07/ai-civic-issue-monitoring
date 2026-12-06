from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from typing import Any, Optional

import httpx

from src.core.config import settings
from src.core.http_client import get_http_client

logger = logging.getLogger(__name__)

HF_API_URL = "https://router.huggingface.co/hf-inference/models/{model}/pipeline/feature-extraction"
HF_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

# HuggingFace can take longer than the shared client's default (10s) to return
# the first embedding, so the call overrides the timeout. Keeping it explicit
# preserves the pre-pooling behavior instead of silently shortening the budget.
HF_TIMEOUT_SECONDS = 30.0

# Small in-process embedding cache. Retrieval embeds the same report/description
# text more than once (classification context, retrieval probe, retries), and
# every uncached call is a paid/rate-limited network round trip. Caching is
# deliberately gated on HF_TOKEN: the unit tests exercise the direct HTTP path
# with no token and expect one call each time, so they keep exact prior behavior.
_EMBEDDING_CACHE_TTL_SECONDS = 3600.0
_EMBEDDING_CACHE_MAX = 512
_embedding_cache: "OrderedDict[str, tuple[float, list[float]]]" = OrderedDict()
_embedding_cache_lock = threading.Lock()


def _embedding_cache_enabled() -> bool:
    return bool(settings.HF_TOKEN)


def _cache_get(text: str) -> Optional[list[float]]:
    now = time.monotonic()
    with _embedding_cache_lock:
        entry = _embedding_cache.get(text)
        if entry is None:
            return None
        if now - entry[0] > _EMBEDDING_CACHE_TTL_SECONDS:
            _embedding_cache.pop(text, None)
            return None
        _embedding_cache.move_to_end(text)
        return entry[1]


def _cache_put(text: str, vector: list[float]) -> None:
    with _embedding_cache_lock:
        _embedding_cache[text] = (time.monotonic(), vector)
        _embedding_cache.move_to_end(text)
        while len(_embedding_cache) > _EMBEDDING_CACHE_MAX:
            _embedding_cache.popitem(last=False)


def _hf_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if settings.HF_TOKEN:
        headers["Authorization"] = f"Bearer {settings.HF_TOKEN}"
    return headers


async def _post_embedding(url: str, payload: dict[str, Any], headers: dict[str, str]) -> httpx.Response:
    """POST through the shared client, or a short-lived one outside an app."""
    client = get_http_client()
    if client is not None:
        return await client.post(url, json=payload, headers=headers, timeout=HF_TIMEOUT_SECONDS)

    # Tests and one-off scripts do not run the app lifespan, so they have no
    # shared client. Fall back to the previous per-call client rather than
    # failing the request (and keep the same 30s budget).
    async with httpx.AsyncClient(timeout=HF_TIMEOUT_SECONDS) as fallback:
        return await fallback.post(url, json=payload, headers=headers)


async def generate_embedding(text: str) -> Optional[list[float]]:
    """Generate embedding via HuggingFace Inference API (LRU/TTL cached with a token)."""
    if _embedding_cache_enabled():
        cached = _cache_get(text)
        if cached is not None:
            return cached
    try:
        url = HF_API_URL.format(model=HF_MODEL)
        resp = await _post_embedding(url, {"inputs": text}, _hf_headers())
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, list) and len(data) > 0:
            if _embedding_cache_enabled():
                _cache_put(text, data)
            return data
        return None
    except Exception as e:
        logger.warning("HuggingFace embedding failed: %s", e)
        return None
