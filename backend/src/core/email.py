"""Outbound email: Gmail API over HTTPS.

Render Free blocks outbound SMTP ports 25/465/587, so CivicPulse sends through
the Gmail API instead. A refresh token authorized with the ``gmail.send`` scope
is exchanged for a short-lived access token, then a base64url RFC 2822 message
is POSTed to Gmail's HTTPS endpoint.

The existing Google *login* OAuth consent is identity-only and is never used as
a mail access token. Only its client ID/secret are reused to refresh the mail
token. A missing configuration is a no-op (debug log only), which keeps
development, CI, and the test suite free of real mail delivery.

No recipient, subject, exception text, or credential is ever logged: those can
leak personal data or secrets into shared log streams.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from email.message import EmailMessage

import httpx
import tenacity

from src.core.config import settings

logger = logging.getLogger("civicpulse")

_GOOGLE_OAUTH_EXCHANGE_URL = "https://oauth2.googleapis.com/token"
_GMAIL_SEND_ENDPOINT = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
_GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.send"


def gmail_configured() -> bool:
    """True when the Gmail HTTPS sender has everything it needs."""
    return bool(
        settings.GMAIL_REFRESH_TOKEN
        and settings.GMAIL_FROM
        and settings.GOOGLE_CLIENT_ID
        and settings.GOOGLE_CLIENT_SECRET
    )


def email_channel() -> str:
    """Name the provider ``send_email`` would use, for safe structured logs."""
    return "gmail" if gmail_configured() else "none"


def _log_email_retry(retry_state: tenacity.RetryCallState) -> None:
    """Log a retry without echoing the exception, which may contain secrets."""
    logger.warning(
        "Retrying email delivery",
        extra={"event_type": "email_send_retry", "attempt": retry_state.attempt_number},
    )


def _is_retryable_gmail(exception: BaseException) -> bool:
    if isinstance(exception, (httpx.TimeoutException, httpx.TransportError)):
        return True
    if isinstance(exception, httpx.HTTPStatusError):
        return exception.response.status_code == 429 or exception.response.status_code >= 500
    return False


def _fetch_access_token(client: httpx.Client) -> str:
    """Exchange the mail refresh token for a Gmail API access token."""
    response = client.post(
        _GOOGLE_OAUTH_EXCHANGE_URL,
        data={
            "client_id": settings.GOOGLE_CLIENT_ID,
            "client_secret": settings.GOOGLE_CLIENT_SECRET,
            "refresh_token": settings.GMAIL_REFRESH_TOKEN,
            "grant_type": "refresh_token",
        },
    )
    if response.status_code >= 500:
        raise httpx.HTTPStatusError(
            "Gmail token endpoint server error",
            request=response.request,
            response=response,
        )
    response.raise_for_status()
    token = response.json().get("access_token")
    if not isinstance(token, str) or not token:
        raise ValueError("Gmail token response did not include an access token")
    return token


def _send_gmail_once(subject: str, to: str, text: str) -> None:
    message = EmailMessage()
    message["From"] = settings.GMAIL_FROM
    message["To"] = to
    message["Subject"] = subject
    message.set_content(text)
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii").rstrip("=")

    with httpx.Client(timeout=15) as client:
        access_token = _fetch_access_token(client)
        response = client.post(
            _GMAIL_SEND_ENDPOINT,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            json={"raw": raw},
        )
    if response.status_code == 429 or response.status_code >= 500:
        raise httpx.HTTPStatusError(
            "Gmail send endpoint unavailable",
            request=response.request,
            response=response,
        )
    response.raise_for_status()


@tenacity.retry(
    retry=tenacity.retry_if_exception(_is_retryable_gmail),
    wait=tenacity.wait_exponential(multiplier=1, min=1, max=8),
    stop=tenacity.stop_after_attempt(3),
    reraise=True,
    before_sleep=_log_email_retry,
)
def _send_gmail_with_retry(subject: str, to: str, text: str) -> None:
    _send_gmail_once(subject, to, text)


def send_email(subject: str, to: str, text: str) -> bool:
    """Send a plain-text email. Returns True if Gmail accepted the message.

    Raises no exception: transient transport failures are retried with
    exponential backoff, the outcome is logged, and the caller decides what to
    surface. Gmail is the only provider so there is no silent fallback that
    could fail behind a successful-looking send.
    """
    if not to:
        logger.debug("No recipient; skipping email")
        return False

    if not gmail_configured():
        logger.debug("No email provider configured; skipping email")
        return False

    try:
        _send_gmail_with_retry(subject, to, text)
        logger.info(
            "Email delivered",
            extra={"event_type": "email_send_succeeded", "channel": "gmail"},
        )
        return True
    except Exception:  # pragma: no cover - network path
        # Never log the address, subject, exception text, or provider settings.
        logger.warning(
            "Failed to send email",
            extra={"event_type": "email_send_failed", "channel": "gmail"},
        )
        return False


async def send_email_async(subject: str, to: str, text: str) -> bool:
    """Await :func:`send_email` without blocking the event loop.

    The Gmail exchange uses a synchronous ``httpx.Client`` with retries, so it
    can occupy a worker for several seconds. Async request handlers must call
    this wrapper; running the sync path inline would stall every concurrent
    request handled by that process.
    """
    return await asyncio.to_thread(send_email, subject, to, text)
