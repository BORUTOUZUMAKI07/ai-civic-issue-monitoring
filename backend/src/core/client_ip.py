from __future__ import annotations

import hashlib
import hmac
import ipaddress

from fastapi import Request

from src.core.config import settings

_CLIENT_IP_HEADER = "x-client-ip"
_CLIENT_IP_SIGNATURE_HEADER = "x-client-ip-signature"


def _valid_ip(value: str) -> str | None:
    """Return the normalised IP, or ``None`` if it is not a real address."""
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


def _signed_client_ip(request: Request) -> str | None:
    """Return the BFF-forwarded client IP only when its HMAC verifies.

    The backend is publicly reachable, so a bare ``X-Client-IP`` header would be
    trivially spoofable and could be used to rotate rate-limit buckets. The
    Next.js BFF derives the real browser address from the platform's forwarding
    headers and signs it with a secret shared only by the BFF and this service
    (HMAC-SHA256). An unsigned or forged value is ignored, so the caller falls
    back to the connection peer / trusted-proxy chain below.
    """
    secret = getattr(settings, "CLIENT_IP_HMAC_SECRET", "") or ""
    if not secret:
        return None

    raw_ip = request.headers.get(_CLIENT_IP_HEADER)
    signature = request.headers.get(_CLIENT_IP_SIGNATURE_HEADER)
    if not raw_ip or not signature:
        return None

    expected = hmac.new(secret.encode("utf-8"), raw_ip.encode("utf-8"), hashlib.sha256).hexdigest()
    # Constant-time comparison: a timing oracle here would let an attacker forge
    # a signature byte by byte.
    if not hmac.compare_digest(expected, signature.strip().lower()):
        return None

    return _valid_ip(raw_ip)


def resolve_client_ip(request: Request) -> str:
    signed = _signed_client_ip(request)
    if signed:
        return signed

    trusted = getattr(settings, "TRUSTED_PROXIES", None) or []
    if trusted and request.client and request.client.host in trusted:
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            candidate = _valid_ip(fwd.split(",")[0])
            if candidate:
                return candidate
        real = request.headers.get("x-real-ip")
        if real:
            candidate = _valid_ip(real)
            if candidate:
                return candidate
    if request.client and request.client.host:
        return request.client.host
    return "unknown"
