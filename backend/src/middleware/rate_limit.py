from dataclasses import dataclass
from typing import cast

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, Response

from src.core.client_ip import resolve_client_ip
from src.core.config import settings
from src.core.redis import RateLimitResult, consume_rate_limit

# Paths that must never be throttled: liveness/readiness probes and the favicon.
# A probe denied on a busy host would blind monitoring exactly when it is needed
# most -- and an orchestrator reads a 429 as "unhealthy".
_UNTHROTTLED_PATHS = ("/health", "/health/live", "/health/ready", "/favicon.ico")


@dataclass(frozen=True)
class _RouteBudget:
    """A tighter bucket for an expensive surface, on top of the global one."""

    name: str
    capacity: int
    refill: float


def _route_budget(path: str) -> _RouteBudget | None:
    """Pick the per-route budget for ``path``, or ``None`` for normal traffic.

    The global IP/user buckets are sized for ordinary reads. ML inference,
    uploads and exports each cost orders of magnitude more per request, so a
    caller that stays inside the global budget could still exhaust the box.
    These categories are additive: the global bucket is always checked first.
    """
    if path.endswith("/issues/upload") or path.startswith("/api/v1/uploads/"):
        budget = _RouteBudget(
            "upload",
            settings.RATE_LIMIT_UPLOAD_CAPACITY,
            settings.RATE_LIMIT_UPLOAD_REFILL,
        )
    elif path.startswith("/api/v1/ml/"):
        budget = _RouteBudget(
            "ml",
            settings.RATE_LIMIT_ML_CAPACITY,
            settings.RATE_LIMIT_ML_REFILL,
        )
    elif path.endswith("/export.csv") or path.endswith("/account/export"):
        budget = _RouteBudget(
            "export",
            settings.RATE_LIMIT_EXPORT_CAPACITY,
            settings.RATE_LIMIT_EXPORT_REFILL,
        )
    else:
        return None
    # A non-positive capacity is the documented "disabled" switch.
    return budget if budget.capacity > 0 else None


def _client_ip(request: Request) -> str:
    """Resolve the caller's IP through the trusted-proxy chain.

    The middleware used to read ``request.client.host`` directly. Behind
    Render's proxy that is the proxy's address, so every visitor collapsed into
    one bucket (a self-inflicted DoS) while the auth path resolved the real IP
    correctly. Both now share ``resolve_client_ip``.
    """
    return resolve_client_ip(request)


def _rate_limit_headers(result: RateLimitResult) -> dict[str, str]:
    """The budget headers every throttled response carries.

    Emits the IETF ``RateLimit-*`` trio and keeps the legacy ``X-RateLimit-*``
    names for one release so existing clients do not break.
    """
    return {
        "RateLimit-Limit": str(result.limit),
        "RateLimit-Remaining": str(result.remaining),
        "RateLimit-Reset": str(result.reset_seconds),
        "X-RateLimit-Limit": str(result.limit),
        "X-RateLimit-Remaining": str(result.remaining),
        "X-RateLimit-Reset": str(result.reset_seconds),
    }


def _tightest(results: list[RateLimitResult]) -> RateLimitResult:
    """Return the bucket with the least headroom, for the response headers."""
    return min(
        results,
        key=lambda result: (result.remaining / result.limit) if result.limit else 1.0,
    )


def _too_many_requests(result: RateLimitResult) -> JSONResponse:
    """A 429 built as a response rather than raised as an exception.

    Raising ``HTTPException`` from inside ``BaseHTTPMiddleware.dispatch`` puts
    the raise *outside* Starlette's ``ExceptionMiddleware``, which is what
    normally converts ``HTTPException`` into a status code. Nothing catches it
    there, so a rate-limited caller received a 500 — indistinguishable from a
    crash, wrong for the client's retry logic, and alarming in every dashboard.
    Returning the response directly is the correct shape for middleware.

    The body matches the ``AppError`` handler's ``{detail, error_code}`` shape
    so clients parse it like any other error, and carries ``Retry-After`` plus
    the budget so an automated caller knows when to come back and how much
    headroom it has, instead of hammering blindly.
    """
    headers = {
        "Retry-After": str(result.reset_seconds),
        **_rate_limit_headers(result),
    }
    return JSONResponse(
        status_code=429,
        content={
            "detail": "Rate limit exceeded. Try again later.",
            "error_code": "RATE_LIMITED",
        },
        headers=headers,
    )


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        if request.url.path in _UNTHROTTLED_PATHS:
            return cast(Response, await call_next(request))

        client_ip = _client_ip(request)
        user_id = _user_id_from_request(request)

        # An identified caller is limited per account; anonymous traffic falls
        # back to the per-IP bucket. The per-IP bucket used to be checked for
        # *everyone*, which was wrong once the app runs behind a platform proxy:
        # `request.client.host` is then the proxy's address, so every signed-in
        # user shared one bucket and one busy account could 429 the whole
        # service. Per-user limits bound each account on their own, so the
        # shared bucket is only needed for callers we cannot identify.
        applied: list[RateLimitResult] = []
        if user_id:
            user_result = await consume_rate_limit(
                f"rl:user:{user_id}",
                settings.RATE_LIMIT_USER_CAPACITY,
                settings.RATE_LIMIT_USER_REFILL,
            )
            if not user_result.allowed:
                return _too_many_requests(user_result)
            applied.append(user_result)
        else:
            ip_result = await consume_rate_limit(
                f"rl:ip:{client_ip}",
                settings.RATE_LIMIT_IP_CAPACITY,
                settings.RATE_LIMIT_IP_REFILL,
            )
            if not ip_result.allowed:
                return _too_many_requests(ip_result)
            applied.append(ip_result)

        # The headers reflect the *tightest* bucket that applied: a per-route
        # bucket when the path is expensive, the per-user bucket when the caller
        # is identified, the per-IP bucket otherwise.
        route = _route_budget(request.url.path)
        if route is not None:
            identity = f"user:{user_id}" if user_id else f"ip:{client_ip}"
            route_result = await consume_rate_limit(
                f"rl:route:{route.name}:{identity}",
                route.capacity,
                route.refill,
            )
            if not route_result.allowed:
                return _too_many_requests(route_result)
            applied.append(route_result)

        try:
            request.state.user_id = int(user_id) if user_id else None
        except (ValueError, TypeError):
            request.state.user_id = None

        effective = _tightest(applied)
        response = await call_next(request)
        for header, value in _rate_limit_headers(effective).items():
            response.headers[header] = value
        return cast(Response, response)


def _user_id_from_request(request: Request) -> str | None:
    """Best-effort subject extraction for the per-user bucket.

    A malformed or absent token simply falls back to the per-IP bucket — this
    runs before routing, so it must never raise.
    """
    auth_header = request.headers.get("Authorization", "")
    token = auth_header[7:] if auth_header.startswith("Bearer ") else request.cookies.get("access_token")
    if not token:
        return None
    try:
        from src.core.security import decode_token

        return decode_token(token).get("sub") or None
    except Exception:  # bad/expired token -> anonymous bucket
        return None
