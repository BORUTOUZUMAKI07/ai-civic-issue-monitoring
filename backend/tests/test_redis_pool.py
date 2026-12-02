"""Guardrails for the configurable redis-py connection pool.

Redis carries rate-limit counters, sessions and pub/sub fan-out on every request,
so its per-process pool must be bounded and tunable without a redeploy. The
default matches the sibling projects' production scale setting.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from pydantic import ValidationError

from src.core import redis as redis_module
from src.core.config import Settings


def test_default_redis_pool_is_bounded() -> None:
    assert Settings(_env_file=None).REDIS_MAX_CONNECTIONS == 20


def test_redis_pool_reads_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDIS_MAX_CONNECTIONS", "42")

    assert Settings(_env_file=None).REDIS_MAX_CONNECTIONS == 42


def test_non_positive_redis_pool_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDIS_MAX_CONNECTIONS", "0")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_native_redis_client_uses_configured_pool_size(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(redis_module.settings, "UPSTASH_REDIS_REST_URL", None)
    monkeypatch.setattr(redis_module.settings, "UPSTASH_REDIS_REST_TOKEN", None)
    monkeypatch.setattr(redis_module.settings, "REDIS_URL", "rediss://cache.example:6379")
    monkeypatch.setattr(redis_module.settings, "REDIS_MAX_CONNECTIONS", 37)

    sentinel = object()
    with patch("redis.asyncio.Redis.from_url", return_value=sentinel) as from_url:
        client = redis_module._build_redis_client()

    assert client is sentinel
    from_url.assert_called_once_with(
        "rediss://cache.example:6379",
        decode_responses=True,
        max_connections=37,
    )
