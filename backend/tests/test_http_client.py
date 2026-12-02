"""Guardrails for the shared outbound HTTP client and its scale settings.

High-frequency outbound calls (HuggingFace embeddings today, any future
metadata/webhook fetch) must reuse one process-wide ``httpx.AsyncClient`` so
each request does not pay for a fresh TCP/TLS handshake. Rare mail/OAuth calls
stay per-request. These tests pin the pool budget, the embedding timeout, and
the lifespan ownership of the client.
"""

from __future__ import annotations

import sys
import types
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from pydantic import ValidationError

from src.core import embeddings, http_client
from src.core.config import Settings


def test_default_http_client_settings_are_scale_friendly() -> None:
    settings = Settings(_env_file=None)

    assert settings.HTTP_CLIENT_TIMEOUT_SECONDS == 10.0
    assert settings.HTTP_CLIENT_CONNECT_TIMEOUT_SECONDS == 5.0
    assert settings.HTTP_CLIENT_MAX_CONNECTIONS == 200
    assert settings.HTTP_CLIENT_MAX_KEEPALIVE_CONNECTIONS == 50
    assert settings.HTTP_CLIENT_KEEPALIVE_EXPIRY_SECONDS == 30.0


def test_http_client_settings_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTP_CLIENT_TIMEOUT_SECONDS", "12.5")
    monkeypatch.setenv("HTTP_CLIENT_CONNECT_TIMEOUT_SECONDS", "3.5")
    monkeypatch.setenv("HTTP_CLIENT_MAX_CONNECTIONS", "123")
    monkeypatch.setenv("HTTP_CLIENT_MAX_KEEPALIVE_CONNECTIONS", "45")
    monkeypatch.setenv("HTTP_CLIENT_KEEPALIVE_EXPIRY_SECONDS", "15")

    settings = Settings(_env_file=None)

    assert settings.HTTP_CLIENT_TIMEOUT_SECONDS == 12.5
    assert settings.HTTP_CLIENT_CONNECT_TIMEOUT_SECONDS == 3.5
    assert settings.HTTP_CLIENT_MAX_CONNECTIONS == 123
    assert settings.HTTP_CLIENT_MAX_KEEPALIVE_CONNECTIONS == 45
    assert settings.HTTP_CLIENT_KEEPALIVE_EXPIRY_SECONDS == 15.0


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("HTTP_CLIENT_TIMEOUT_SECONDS", "0"),
        ("HTTP_CLIENT_CONNECT_TIMEOUT_SECONDS", "0"),
        ("HTTP_CLIENT_MAX_CONNECTIONS", "0"),
        ("HTTP_CLIENT_MAX_KEEPALIVE_CONNECTIONS", "-1"),
        ("HTTP_CLIENT_KEEPALIVE_EXPIRY_SECONDS", "0"),
    ],
)
def test_invalid_http_client_settings_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
    value: str,
) -> None:
    monkeypatch.setenv(variable, value)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


class _FakeAsyncClient:
    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
async def _reset_shared_http_client():
    """Keep the module-level singleton from leaking between tests."""
    await http_client.close_http_client()
    yield
    await http_client.close_http_client()


async def test_shared_client_builds_with_configured_budget_and_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[_FakeAsyncClient] = []

    def factory(**kwargs: object) -> _FakeAsyncClient:
        client = _FakeAsyncClient(**kwargs)
        created.append(client)
        return client

    monkeypatch.setattr(http_client.httpx, "AsyncClient", factory)
    monkeypatch.setattr(http_client.settings, "HTTP_CLIENT_TIMEOUT_SECONDS", 12.0)
    monkeypatch.setattr(http_client.settings, "HTTP_CLIENT_CONNECT_TIMEOUT_SECONDS", 7.5)
    monkeypatch.setattr(http_client.settings, "HTTP_CLIENT_MAX_CONNECTIONS", 123)
    monkeypatch.setattr(http_client.settings, "HTTP_CLIENT_MAX_KEEPALIVE_CONNECTIONS", 45)
    monkeypatch.setattr(http_client.settings, "HTTP_CLIENT_KEEPALIVE_EXPIRY_SECONDS", 15.0)

    assert http_client.get_http_client() is None

    client = await http_client.init_http_client()

    assert client is created[0]
    assert http_client.get_http_client() is client
    # A second call reuses the singleton instead of opening another pool.
    assert await http_client.init_http_client() is client
    assert len(created) == 1

    timeout = client.kwargs["timeout"]
    assert isinstance(timeout, httpx.Timeout)
    assert timeout.read == 12.0
    assert timeout.connect == 7.5

    limits = client.kwargs["limits"]
    assert isinstance(limits, httpx.Limits)
    assert limits.max_connections == 123
    assert limits.max_keepalive_connections == 45
    assert limits.keepalive_expiry == 15.0

    assert client.kwargs["verify"] is True
    assert client.kwargs["follow_redirects"] is False

    await http_client.close_http_client()

    assert client.closed is True
    assert http_client.get_http_client() is None

    # Shutdown is idempotent: a second close must not raise or re-close.
    await http_client.close_http_client()


def _response(payload: object) -> httpx.Response:
    return httpx.Response(
        200,
        json=payload,
        request=httpx.Request("POST", "https://example.test/embed"),
    )


async def test_embedding_reuses_shared_client_with_30s_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shared = MagicMock()
    shared.post = AsyncMock(return_value=_response([[0.25, 0.75]]))
    monkeypatch.setattr(embeddings, "get_http_client", lambda: shared)

    vector = await embeddings.generate_embedding("pothole on Main St")

    assert vector == [[0.25, 0.75]]
    assert embeddings.HF_TIMEOUT_SECONDS == 30.0
    shared.post.assert_awaited_once()
    assert shared.post.await_args.kwargs["timeout"] == embeddings.HF_TIMEOUT_SECONDS


async def test_embedding_falls_back_when_no_shared_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(embeddings, "get_http_client", lambda: None)

    real_async_client = httpx.AsyncClient
    observed: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[[0.5, 0.25]], request=request)

    def factory(*args: object, **kwargs: object) -> httpx.AsyncClient:
        observed["timeout"] = kwargs.get("timeout")
        return real_async_client(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(embeddings.httpx, "AsyncClient", factory)

    vector = await embeddings.generate_embedding("pothole")

    assert vector == [[0.5, 0.25]]
    assert observed["timeout"] == embeddings.HF_TIMEOUT_SECONDS


async def test_embedding_failure_stays_fail_open(monkeypatch: pytest.MonkeyPatch) -> None:
    shared = MagicMock()
    shared.post = AsyncMock(side_effect=httpx.ConnectError("embedding provider down"))
    monkeypatch.setattr(embeddings, "get_http_client", lambda: shared)

    assert await embeddings.generate_embedding("pothole") is None


async def test_lifespan_owns_shared_http_client(monkeypatch: pytest.MonkeyPatch) -> None:
    import src.main as main_module
    from src.core import mongodb as mongodb_module

    events: list[str] = []

    async def init_shared() -> None:
        events.append("http-init")

    async def close_shared() -> None:
        events.append("http-close")

    async def noop_async(*args: object, **kwargs: object) -> bool:
        return False

    async def noop_thread(*args: object, **kwargs: object) -> None:
        return None

    fake_predict = types.ModuleType("src.ml.inference.predict")
    fake_predict.warmup_model = lambda: None  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "src.ml.inference.predict", fake_predict)

    monkeypatch.setattr(main_module, "setup_logging", lambda: None)
    monkeypatch.setattr(main_module, "verify_startup_telemetry", lambda: None)
    monkeypatch.setattr(main_module, "init_db", noop_async)
    monkeypatch.setattr(main_module, "init_redis", noop_async)
    monkeypatch.setattr(main_module, "init_mongodb", noop_async)
    monkeypatch.setattr(main_module, "init_http_client", init_shared)
    monkeypatch.setattr(main_module, "close_http_client", close_shared)
    monkeypatch.setattr(main_module.asyncio, "to_thread", noop_thread)
    monkeypatch.setattr(mongodb_module, "close_mongodb", noop_async)
    monkeypatch.setattr(main_module, "engine", types.SimpleNamespace(dispose=noop_async))
    monkeypatch.setattr(main_module, "shutdown_otlp_log_handler", lambda: None)
    monkeypatch.setattr(main_module, "shutdown_otlp_tracing", lambda: None)
    monkeypatch.setattr(main_module, "shutdown_otlp_metrics", lambda: None)

    async with main_module.lifespan(main_module.app):
        events.append("running")

    assert events == ["http-init", "running", "http-close"]
