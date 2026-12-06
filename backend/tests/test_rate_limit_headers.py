"""Unit tests for the rate-limit middleware's response shaping and policy helpers.

The bucket arithmetic lives in Redis and is exercised end-to-end elsewhere; what
matters here is the contract clients actually observe — the IETF
``RateLimit-*`` headers (plus the legacy ``X-RateLimit-*`` aliases) and the
``Retry-After`` on a 429 — plus the guarantee that health endpoints are exempt,
expensive routes get a tighter bucket, and the client IP is resolved through the
trusted-proxy chain.
"""
from __future__ import annotations

import hashlib
import hmac

from starlette.requests import Request

from src.core.config import settings
from src.core.redis import RateLimitResult
from src.middleware.rate_limit import (
    _UNTHROTTLED_PATHS,
    _client_ip,
    _rate_limit_headers,
    _route_budget,
    _tightest,
    _too_many_requests,
)


def _result(**overrides) -> RateLimitResult:
    base = {"allowed": True, "remaining": 7, "reset_seconds": 42, "limit": 100}
    base.update(overrides)
    return RateLimitResult(**base)


def _request(host: str = "203.0.113.7", headers: list[tuple[bytes, bytes]] | None = None) -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/issues",
            "headers": headers or [],
            "client": (host, 12345),
        }
    )


def test_headers_report_the_budget_in_both_names() -> None:
    headers = _rate_limit_headers(_result())
    assert headers == {
        # IETF draft names — the forward-compatible contract.
        "RateLimit-Limit": "100",
        "RateLimit-Remaining": "7",
        "RateLimit-Reset": "42",
        # Legacy aliases kept for one release.
        "X-RateLimit-Limit": "100",
        "X-RateLimit-Remaining": "7",
        "X-RateLimit-Reset": "42",
    }


def test_platform_paths_are_never_throttled() -> None:
    # A probe denied on a busy host would blind monitoring precisely when it is
    # needed most, so these must stay exempt.
    assert "/health" in _UNTHROTTLED_PATHS
    assert "/health/live" in _UNTHROTTLED_PATHS
    assert "/health/ready" in _UNTHROTTLED_PATHS


def test_too_many_requests_is_429_with_retry_after() -> None:
    response = _too_many_requests(_result(allowed=False, remaining=0, reset_seconds=17))
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "17"
    assert response.headers["RateLimit-Remaining"] == "0"
    assert response.headers["RateLimit-Limit"] == "100"
    # Legacy aliases survive the transition.
    assert response.headers["X-RateLimit-Remaining"] == "0"
    # Body mirrors the app-wide error shape so clients parse it uniformly.
    import json

    assert json.loads(response.body)["error_code"] == "RATE_LIMITED"


def test_expensive_routes_get_a_dedicated_bucket() -> None:
    assert _route_budget("/api/v1/issues/upload").name == "upload"
    assert _route_budget("/api/v1/uploads/presign").name == "upload"
    assert _route_budget("/api/v1/ml/predict").name == "ml"
    assert _route_budget("/api/v1/admin/audit/export.csv").name == "export"
    assert _route_budget("/api/v1/auth/account/export").name == "export"


def test_ordinary_routes_have_no_route_budget() -> None:
    assert _route_budget("/api/v1/issues") is None
    assert _route_budget("/api/v1/wards") is None


def test_route_budget_can_be_disabled(monkeypatch) -> None:
    monkeypatch.setattr(settings, "RATE_LIMIT_UPLOAD_CAPACITY", 0)
    assert _route_budget("/api/v1/issues/upload") is None


def test_headers_reflect_the_tightest_bucket() -> None:
    loose = _result(remaining=50, limit=100)  # 50% left
    tight = _result(remaining=2, limit=10)  # 20% left
    assert _tightest([loose, tight]) is tight


def test_client_ip_uses_forwarded_header_from_a_trusted_proxy(monkeypatch) -> None:
    monkeypatch.setattr(settings, "TRUSTED_PROXIES", ["10.0.0.1"])
    request = _request("10.0.0.1", headers=[(b"x-forwarded-for", b"203.0.113.9, 10.0.0.1")])
    assert _client_ip(request) == "203.0.113.9"


def test_client_ip_ignores_forwarded_header_from_an_untrusted_peer(monkeypatch) -> None:
    monkeypatch.setattr(settings, "TRUSTED_PROXIES", ["10.0.0.1"])
    request = _request("198.51.100.4", headers=[(b"x-forwarded-for", b"203.0.113.9")])
    assert _client_ip(request) == "198.51.100.4"


def _signed(secret: str, ip: str) -> list[tuple[bytes, bytes]]:
    signature = hmac.new(secret.encode(), ip.encode(), hashlib.sha256).hexdigest()
    return [
        (b"x-client-ip", ip.encode()),
        (b"x-client-ip-signature", signature.encode()),
    ]


def test_signed_client_ip_is_trusted(monkeypatch) -> None:
    # The BFF is the only holder of the secret, so a valid signature proves the
    # value was derived from the real connection, not supplied by the caller.
    monkeypatch.setattr(settings, "CLIENT_IP_HMAC_SECRET", "s3cret")
    request = _request("10.0.0.1", headers=_signed("s3cret", "203.0.113.9"))
    assert _client_ip(request) == "203.0.113.9"


def test_forged_client_ip_is_ignored(monkeypatch) -> None:
    monkeypatch.setattr(settings, "CLIENT_IP_HMAC_SECRET", "s3cret")
    request = _request("10.0.0.1", headers=_signed("wrong-secret", "203.0.113.9"))
    assert _client_ip(request) == "10.0.0.1"


def test_client_ip_signature_needs_a_configured_secret(monkeypatch) -> None:
    # Without the shared secret nothing can be verified, so the forwarded value
    # must never be trusted.
    monkeypatch.setattr(settings, "CLIENT_IP_HMAC_SECRET", "")
    request = _request("10.0.0.1", headers=_signed("", "203.0.113.9"))
    assert _client_ip(request) == "10.0.0.1"


def test_signed_client_ip_must_parse_as_an_address(monkeypatch) -> None:
    # A correct signature over garbage still must not become a bucket key.
    monkeypatch.setattr(settings, "CLIENT_IP_HMAC_SECRET", "s3cret")
    request = _request("10.0.0.1", headers=_signed("s3cret", "not-an-ip"))
    assert _client_ip(request) == "10.0.0.1"


async def _run_dispatch(monkeypatch, *, user_id: str | None) -> list[str]:
    """Run the middleware once and return the bucket keys it consumed."""
    from starlette.responses import Response

    from src.middleware import rate_limit as rl

    calls: list[str] = []

    async def fake_consume(key, capacity, refill, **kwargs):
        calls.append(key)
        return _result()

    monkeypatch.setattr(rl, "consume_rate_limit", fake_consume)
    monkeypatch.setattr(rl, "_user_id_from_request", lambda request: user_id)

    middleware = rl.RateLimitMiddleware(app=None)
    request = _request("10.0.0.5")

    async def call_next(req):
        return Response("ok")

    response = await middleware.dispatch(request, call_next)
    assert response.status_code == 200
    return calls


async def test_authenticated_traffic_is_bucketed_by_user_not_shared_ip(monkeypatch) -> None:
    # Behind a platform proxy every request shares the proxy's IP; charging that
    # bucket for signed-in users would let one account throttle all of them.
    calls = await _run_dispatch(monkeypatch, user_id="42")
    assert calls == ["rl:user:42"]


async def test_anonymous_traffic_falls_back_to_the_ip_bucket(monkeypatch) -> None:
    calls = await _run_dispatch(monkeypatch, user_id=None)
    assert calls == ["rl:ip:10.0.0.5"]

