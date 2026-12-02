from __future__ import annotations

import logging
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
    """Generate embedding via HuggingFace Inference API."""
    try:
        url = HF_API_URL.format(model=HF_MODEL)
        resp = await _post_embedding(url, {"inputs": text}, _hf_headers())
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, list) and len(data) > 0:
            return data
        return None
    except Exception as e:
        logger.warning("HuggingFace embedding failed: %s", e)
        return None
