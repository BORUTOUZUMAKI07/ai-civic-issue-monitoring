"""Shared outbound HTTP client for high-frequency server-side requests.

A single process-wide ``httpx.AsyncClient`` avoids per-request TCP/TLS setup
for paths that make many outbound calls (currently HuggingFace embeddings).
Rare/auth flows (email, OAuth) keep their own short-lived clients so a slow
provider cannot consume this pool.

Call ``init_http_client()`` once at process startup and ``close_http_client()``
on shutdown. ``get_http_client()`` returns the singleton, or ``None`` when the
process has not initialized one (tests or ad-hoc scripts); callers that need a
client should fall back to a short-lived ``httpx.AsyncClient`` in that case.
"""

from __future__ import annotations

import httpx

from src.core.config import settings

_client: httpx.AsyncClient | None = None


def get_http_client() -> httpx.AsyncClient | None:
    return _client


async def init_http_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(
                settings.HTTP_CLIENT_TIMEOUT_SECONDS,
                connect=settings.HTTP_CLIENT_CONNECT_TIMEOUT_SECONDS,
            ),
            limits=httpx.Limits(
                max_connections=settings.HTTP_CLIENT_MAX_CONNECTIONS,
                max_keepalive_connections=settings.HTTP_CLIENT_MAX_KEEPALIVE_CONNECTIONS,
                keepalive_expiry=settings.HTTP_CLIENT_KEEPALIVE_EXPIRY_SECONDS,
            ),
            verify=True,
            follow_redirects=False,
        )
    return _client


async def close_http_client() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None
