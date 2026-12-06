"""Unit tests for the limiter's outage policy and primitive.

These pin the two behaviours that differ by surface:

* security-sensitive callers pass ``degrade=True`` and keep enforcing limits
  from the process-local bucket when Redis is down;
* general callers pass ``degrade=False`` and fail open, but the decision is
  recorded with ``source="fail_open"`` so an outage cannot silently remove
  protection.

They also pin the script contract: the bucket uses the Redis clock (not the
app's) and the hot path tries ``EVALSHA`` before sending the script body.
"""
from __future__ import annotations

import pytest

from src.core import redis as redis_mod


@pytest.fixture(autouse=True)
def _clean_fallback():
    redis_mod.reset_in_process_rate_limit_state()
    yield
    redis_mod.reset_in_process_rate_limit_state()


async def test_security_path_degrades_to_in_process_bucket(monkeypatch) -> None:
    async def redis_down(*args, **kwargs):
        raise RuntimeError("redis down")

    monkeypatch.setattr(redis_mod, "_run_bucket_script", redis_down)
    calls: list[tuple[bool, str]] = []
    monkeypatch.setattr(
        redis_mod,
        "record_rate_limit_decision",
        lambda allowed, source: calls.append((allowed, source)),
    )
    monkeypatch.setattr(redis_mod, "record_rate_limit_duration", lambda seconds: None)

    key = "auth:login:ip:203.0.113.7"
    first = await redis_mod.consume_rate_limit(key, 2, 0.0, degrade=True)
    second = await redis_mod.consume_rate_limit(key, 2, 0.0, degrade=True)
    third = await redis_mod.consume_rate_limit(key, 2, 0.0, degrade=True)

    assert first.allowed is True
    assert second.allowed is True
    assert third.allowed is False
    assert [source for _, source in calls] == ["in_process", "in_process", "in_process"]


async def test_general_path_fails_open_but_is_recorded(monkeypatch) -> None:
    async def redis_down(*args, **kwargs):
        raise RuntimeError("redis down")

    monkeypatch.setattr(redis_mod, "_run_bucket_script", redis_down)
    calls: list[tuple[bool, str]] = []
    monkeypatch.setattr(
        redis_mod,
        "record_rate_limit_decision",
        lambda allowed, source: calls.append((allowed, source)),
    )
    monkeypatch.setattr(redis_mod, "record_rate_limit_duration", lambda seconds: None)

    result = await redis_mod.consume_rate_limit("rl:ip:203.0.113.7", 60, 1.0, degrade=False)

    assert result.allowed is True
    assert result.remaining == 60
    assert calls == [(True, "fail_open")]


async def test_hot_path_tries_evalsha_then_eval(monkeypatch) -> None:
    class _Client:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def evalsha(self, sha, numkeys, *args):
            self.calls.append("evalsha")
            raise RuntimeError("NOSCRIPT No matching script")

        async def eval(self, script, numkeys, *args):
            self.calls.append("eval")
            return [0, 4, 60]

    client = _Client()
    monkeypatch.setattr(redis_mod, "redis_client", client)
    monkeypatch.setattr(redis_mod, "record_rate_limit_decision", lambda allowed, source: None)
    monkeypatch.setattr(redis_mod, "record_rate_limit_duration", lambda seconds: None)

    result = await redis_mod.consume_rate_limit("rl:ip:203.0.113.7", 10, 1.0)

    assert client.calls == ["evalsha", "eval"]
    assert result.allowed is True
    assert result.remaining == 4


def test_bucket_script_uses_the_redis_clock() -> None:
    script = redis_mod.RATE_LIMIT_BUCKET_LUA
    assert "redis.call('TIME')" in script
    # The old contract passed app time as ARGV[3]; now that slot is the cost.
    assert "local requested = tonumber(ARGV[3] or 1)" in script
