import asyncio
import hashlib
import json
import logging
import math
import time
from typing import Any, Awaitable, Callable

from upstash_redis.asyncio import Redis as UpstashRedis

from src.core.config import settings
from src.core.observability import record_rate_limit_decision, record_rate_limit_duration

logger = logging.getLogger(__name__)


class UpstashRedisAdapter:
    def __init__(self, url: str, token: str):
        self._client = UpstashRedis(url=url, token=token)

    async def ping(self):
        return await self._client.ping()

    async def get(self, key: str):
        return await self._client.get(key)

    async def setex(self, key: str, ttl: int, value: str):
        return await self._client.set(key, value, ex=ttl)

    async def set(self, key: str, value: str, ex: int | None = None, nx: bool = False):
        """SET with the two options single-use markers depend on.

        The adapter previously exposed only `get`/`setex`/`delete`, so any
        caller reaching for `SET NX` — the atomic primitive that makes "first
        writer wins" possible — hit `AttributeError: UpstashRedisAdapter has
        no attribute 'set'`. Password-reset tokens and 2FA challenges were
        both written against it and failed open (caught and swallowed), so
        neither was ever actually marked consumed; this existed before those
        call sites and silently disabled them.

        `nx=True` makes the call return falsy when the key already exists,
        which is exactly the "someone else got here first" signal.
        """
        return await self._client.set(key, value, ex=ex, nx=nx)

    async def delete(self, key: str):
        return await self._client.delete(key)

    async def getdel(self, key: str):
        """Atomic GET+DEL — one round trip, so only one caller can win.

        Used for one-time OAuth state and handoff codes. A plain get() followed
        by delete() leaves an await window in which two concurrent callbacks both
        read the same secret and both establish a session.
        """
        return await self._client.execute(["GETDEL", key])

    async def incr(self, key: str):
        return await self._client.incr(key)

    async def expire(self, key: str, ttl: int):
        return await self._client.expire(key, ttl)

    async def eval(self, script: str, numkeys: int, *args):
        cmd = ["EVAL", script, str(numkeys)] + list(args)
        return await self._client.execute(cmd)

    async def evalsha(self, sha: str, numkeys: int, *args):
        """Run a cached script by SHA (Upstash supports EVAL but not the module API)."""
        cmd = ["EVALSHA", sha, str(numkeys)] + list(args)
        return await self._client.execute(cmd)

    async def publish(self, channel: str, message: str):
        """PUBLISH over Upstash REST. Subscribe still needs a real Redis URL."""
        return await self._client.execute(["PUBLISH", channel, message])


def _build_redis_client() -> Any:
    """Pick the Redis backend from settings, once, at import time.

    Production uses the Upstash TCP `rediss://` URL in REDIS_URL. That is a
    native Redis connection, so `redis.asyncio.Redis` provides PUBLISH/SUBSCRIBE
    as well as the ordinary verbs (get/set/setex/ping/delete/incr/expire/eval).

    The old REST adapter is kept for compatibility with deployments that set
    UPSTASH_REDIS_REST_URL + _TOKEN, but REST cannot SUBSCRIBE, so it silently
    disables cross-instance WebSocket fan-out. Leave those two variables unset
    in production. Local dev falls back to REDIS_URL (the compose `redis`
    service by default); tests patch `redis_client` wholesale with fakeredis.
    """
    upstash_url = (settings.UPSTASH_REDIS_REST_URL or "").strip()
    upstash_token = (settings.UPSTASH_REDIS_REST_TOKEN or "").strip()
    if upstash_url and upstash_token:
        return UpstashRedisAdapter(url=upstash_url, token=upstash_token)

    from redis.asyncio import Redis as AsyncRedis

    return AsyncRedis.from_url(
        settings.REDIS_URL,
        decode_responses=True,
        max_connections=settings.REDIS_MAX_CONNECTIONS,
    )


redis_client: Any = _build_redis_client()

# Single channel for all real-time issue events. Every backend instance
# publishes here and every instance with connected WebSockets subscribes here,
# so an event raised on instance A reaches clients attached to instance B.
ISSUE_UPDATES_CHANNEL = "civicpulse:issue-updates"

_RETRY_DELAYS = [1, 2, 4, 8, 16]


async def init_redis():
    for attempt, delay in enumerate(_RETRY_DELAYS):
        try:
            await redis_client.ping()
            logger.info("Redis connected successfully.")
            return redis_client
        except Exception as e:
            logger.warning("Redis ping attempt %d failed: %s", attempt + 1, e)
            if attempt < len(_RETRY_DELAYS) - 1:
                await asyncio.sleep(delay)
            else:
                logger.error("Redis failed to connect after %d attempts", len(_RETRY_DELAYS))
                raise


def create_pubsub() -> Any | None:
    """Return a live pub/sub object, or ``None`` if subscriptions are impossible.

    Upstash REST is request/response only; its adapter can PUBLISH but cannot
    SUBSCRIBE. Production therefore uses the Upstash TCP `rediss://` URL in
    REDIS_URL, which does support SUBSCRIBE. The subscriber is optional: without
    it an instance can still deliver events to its own connected clients.
    """
    try:
        return redis_client.pubsub()  # type: ignore[attr-defined]
    except Exception as exc:
        logger.warning("Redis pub/sub unavailable, WebSocket fan-out is local only: %s", exc)
        return None


async def publish_message(channel: str, message: dict[str, Any]) -> bool:
    """Publish a JSON message. Returns ``False`` and keeps going on failure.

    Same fail-open rule as the other Redis-backed features: an outage must not
    turn a successful issue creation into a 500. Local clients are still served
    by the caller even when this returns ``False``.
    """
    try:
        await redis_client.publish(channel, json.dumps(message, default=str))  # type: ignore[attr-defined]
        return True
    except Exception as exc:
        logger.warning("Redis publish to %s failed: %s", channel, exc)
        return False


RATE_LIMIT_BUCKET_LUA = """
local key = KEYS[1]
local capacity = tonumber(ARGV[1])
local refill_rate = tonumber(ARGV[2])
local requested = tonumber(ARGV[3] or 1)

-- Use the Redis server clock, not the caller's: instances drift, and a bucket
-- must not refill at a different rate depending on which worker served the
-- request. TIME is safe in an effects-replicated script (Redis >= 5).
local clock = redis.call('TIME')
local current_time = tonumber(clock[1]) + tonumber(clock[2]) / 1000000

local bucket = redis.call('HMGET', key, 'tokens', 'last_updated')
local tokens = tonumber(bucket[1])
local last_updated = tonumber(bucket[2])

if not tokens then
    tokens = capacity
    last_updated = current_time
else
    local delta = math.max(0, current_time - last_updated)
    tokens = math.min(capacity, tokens + delta * refill_rate)
end

local limited = 0
if tokens >= requested then
    tokens = tokens - requested
else
    limited = 1
end

redis.call('HMSET', key, 'tokens', tokens, 'last_updated', current_time)
redis.call('EXPIRE', key, 86400)

-- Return status plus the numbers a client needs to pace itself:
--   remaining tokens after this request, and seconds until the bucket is full
--   again. Both feed the RateLimit-* / X-RateLimit-* response headers.
local remaining = math.floor(tokens)
if remaining < 0 then remaining = 0 end
local reset = math.max(1, math.ceil((capacity - tokens) / refill_rate))
return {limited, remaining, reset}
"""


class RateLimitResult:
    """Outcome of one token-bucket consume, header-friendly.

    ``allowed`` is the decision; ``remaining``/``reset_seconds``/``limit`` are
    propagated to the caller as ``RateLimit-*`` (and, transitionally,
    ``X-RateLimit-*``).
    """

    __slots__ = ("allowed", "remaining", "reset_seconds", "limit")

    def __init__(self, *, allowed: bool, remaining: int, reset_seconds: int, limit: int) -> None:
        self.allowed = allowed
        self.remaining = remaining
        self.reset_seconds = reset_seconds
        self.limit = limit


# The Lua body is cached by Redis after the first EVAL. Computing the SHA here
# lets later calls use EVALSHA, so the hot path sends a 40-byte digest instead
# of the full script on every request.
_RATE_LIMIT_SCRIPT_SHA = hashlib.sha1(RATE_LIMIT_BUCKET_LUA.encode("utf-8"), usedforsecurity=False).hexdigest()  # nosec B324 - this is Redis' script-cache id, not a security primitive

# Bound on the process-local fallback map. Redis is the shared source of truth;
# this only exists for the window in which Redis is unreachable, and a bounded
# map keeps a flood of distinct keys from becoming a memory leak.
_IN_PROCESS_MAX_BUCKETS = 4096


class _InProcessTokenBucket:
    """Process-local token bucket used when Redis is unavailable.

    It mirrors the Lua arithmetic exactly (same capacity, refill and reset
    maths), so a security-sensitive caller keeps enforcing its budget during an
    outage instead of silently switching protection off. It is a per-instance
    approximation: N app instances get up to ~Nx the Redis capacity, which is
    still far safer than unlimited attempts.

    No lock is needed: ``consume`` performs no ``await`` between reading and
    writing its in-memory state, so a single event loop cannot interleave two
    updates. Each uvicorn worker owns its own dict.
    """

    def __init__(self) -> None:
        self._buckets: dict[str, list[float]] = {}
        self._last_prune = 0.0

    def _prune(self, now: float) -> None:
        if now - self._last_prune < 60.0:
            return
        self._last_prune = now
        stale = [bucket_key for bucket_key, state in self._buckets.items() if now - state[1] > 3600.0]
        for bucket_key in stale:
            self._buckets.pop(bucket_key, None)
        # Evict the coldest buckets if a flood of distinct keys still outgrows
        # the cap within the prune interval.
        while len(self._buckets) > _IN_PROCESS_MAX_BUCKETS:
            oldest = min(self._buckets, key=lambda bucket_key: self._buckets[bucket_key][1])
            self._buckets.pop(oldest, None)

    async def consume(
        self,
        key: str,
        capacity: int,
        refill_rate_per_sec: float,
        requested: int = 1,
    ) -> RateLimitResult:
        now = time.time()
        self._prune(now)
        state = self._buckets.get(key)
        if state is None:
            tokens, last_updated = float(capacity), now
        else:
            tokens, last_updated = state
            tokens = min(float(capacity), tokens + (now - last_updated) * refill_rate_per_sec)

        if tokens >= requested:
            tokens -= requested
            allowed = True
        else:
            allowed = False
        self._buckets[key] = [tokens, now]

        remaining = max(0, int(tokens))
        if refill_rate_per_sec > 0:
            reset_seconds = max(1, int(math.ceil((capacity - tokens) / refill_rate_per_sec)))
        else:
            reset_seconds = 1
        return RateLimitResult(
            allowed=allowed,
            remaining=remaining,
            reset_seconds=reset_seconds,
            limit=capacity,
        )


_in_process_limiter = _InProcessTokenBucket()


def reset_in_process_rate_limit_state() -> None:
    """Drop process-local buckets. Used by tests to isolate one case from another."""
    _in_process_limiter._buckets.clear()
    _in_process_limiter._last_prune = 0.0


async def _run_bucket_script(
    key: str,
    capacity: int,
    refill_rate_per_sec: float,
    requested: int,
) -> Any:
    """Run the bucket script via EVALSHA, falling back to EVAL on a cold cache.

    ``EVALSHA`` is one round trip and a short digest; the first call after a
    Redis restart (or on a backend without a script cache) raises ``NOSCRIPT``,
    so the full script is sent once to populate the cache. Any EVALSHA failure
    falls through to EVAL — the caller decides whether a subsequent failure is
    fail-open or a degrade.
    """
    args = (key, str(capacity), str(refill_rate_per_sec), str(requested))
    evalsha = getattr(redis_client, "evalsha", None)
    if evalsha is not None:
        try:
            return await evalsha(_RATE_LIMIT_SCRIPT_SHA, 1, *args)
        except Exception as exc:  # noqa: BLE001 - NOSCRIPT, or a backend without EVALSHA
            logger.debug("EVALSHA failed for %s, retrying with EVAL: %s", key, exc)
    return await redis_client.eval(RATE_LIMIT_BUCKET_LUA, 1, *args)


async def consume_rate_limit(
    key: str,
    capacity: int,
    refill_rate_per_sec: float,
    *,
    requested: int = 1,
    degrade: bool = False,
) -> RateLimitResult:
    """Consume ``requested`` tokens from ``key``'s bucket and report the budget.

    ``degrade`` selects the Redis-outage policy:

    * ``True`` (security-sensitive: login/register/refresh/forgot/reset) falls
      back to the in-process bucket, so brute-force protection never switches
      off just because the cache store is down.
    * ``False`` (general traffic) **fails open** with a full budget — a limiter
      that takes the API down when its own store is degraded is worse than the
      traffic it protects — but records ``source="fail_open"`` so the outage is
      visible instead of silent.
    """
    started = time.perf_counter()
    try:
        result = await _run_bucket_script(key, capacity, refill_rate_per_sec, requested)
        if isinstance(result, (list, tuple)) and len(result) >= 3:
            parsed = RateLimitResult(
                allowed=int(result[0]) == 0,
                remaining=max(0, int(result[1])),
                reset_seconds=max(1, int(result[2])),
                limit=capacity,
            )
            record_rate_limit_decision(parsed.allowed, "redis")
            record_rate_limit_duration(time.perf_counter() - started)
            return parsed
        logger.warning("Rate limit script returned an unexpected value for %s: %r", key, result)
    except Exception as e:
        logger.error("Rate limit check failed for key %s: %s", key, e)

    if degrade:
        fallback = await _in_process_limiter.consume(key, capacity, refill_rate_per_sec, requested)
        record_rate_limit_decision(fallback.allowed, "in_process")
        record_rate_limit_duration(time.perf_counter() - started)
        return fallback

    # Stub Redis (no Lua) or a Redis outage: allow, with a full budget.
    fallback = RateLimitResult(allowed=True, remaining=capacity, reset_seconds=1, limit=capacity)
    record_rate_limit_decision(fallback.allowed, "fail_open")
    record_rate_limit_duration(time.perf_counter() - started)
    return fallback


async def get_cached(key: str) -> Any | None:
    """Read a JSON value back out of the cache.

    Returned as `Any` rather than `dict | None` for the same reason
    :func:`set_cached` accepts `Any`: the cache stores whatever was written,
    lists included, and pretending otherwise only pushed the mismatch onto
    the caller.
    """
    try:
        data = await redis_client.get(key)
        if data:
            return json.loads(data)  # type: ignore[no-any-return]
        return None
    except Exception as e:
        logger.debug("Cache read failed for %s: %s", key, e)
        return None


async def set_cached(key: str, value: Any, ttl: int = 86400) -> None:
    """Cache an arbitrary JSON-serialisable value.

    Widened from `dict` because callers legitimately cache lists too (the
    heatmap endpoint caches a `list[dict]`, which does not satisfy `dict`) —
    the runtime behaviour was always `json.dumps`, so the narrower annotation
    was simply wrong.
    """
    try:
        await redis_client.setex(key, ttl, json.dumps(value))
    except Exception as e:
        logger.warning("Cache write failed for %s: %s", key, e)


async def delete_cached(key: str) -> None:
    try:
        await redis_client.delete(key)
    except Exception as e:
        logger.debug("Cache delete failed for %s: %s", key, e)


# Per-process in-flight map shared by get_cached_or_compute. A cache stampede
# (many concurrent requests for the same cold key) is a *per-process* concern
# here: one uvicorn worker holds one event loop, and the dashboard caches are
# read at the same instant by every client after an invalidation. Keys are
# removed in `finally`, so a crash in the factory cannot leak an entry.
_inflight: dict[str, "asyncio.Future[Any]"] = {}


async def get_cached_or_compute(key: str, ttl: int, factory: "Callable[[], Awaitable[Any]]") -> Any:
    """Cache-aside with a single-flight guard around ``factory``.

    Returns the cached value when present. Otherwise the first caller runs
    ``factory`` and stores the result; concurrent callers for the same key
    await that same result instead of each hammering the database — so a cold
    or just-invalidated key produces exactly one upstream computation rather
    than one per request.

    The guard is deliberately process-local: Redis would be the place for a
    cross-worker lock, but that adds a lock round-trip and its own failure
    modes to every read, and a single-deployment API does not need it.
    """
    cached = await get_cached(key)
    if cached is not None:
        return cached

    existing = _inflight.get(key)
    if existing is not None and not existing.done():
        # Someone is already computing this key; share their result.
        return await asyncio.shield(existing)

    loop = asyncio.get_running_loop()
    future: "asyncio.Future[Any]" = loop.create_future()
    _inflight[key] = future
    try:
        value = await factory()
        await set_cached(key, value, ttl=ttl)
        future.set_result(value)
        return value
    except BaseException as exc:  # surface the failure to every waiter
        if not future.done():
            future.set_exception(exc)
        raise
    finally:
        _inflight.pop(key, None)


async def check_redis_health() -> bool:
    try:
        await redis_client.ping()
        return True
    except Exception:
        return False
