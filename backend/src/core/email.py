"""Outbound email: HTTPS provider first, SMTP fallback.

Render Free blocks outbound SMTP ports 25/465/587, so an HTTPS email API (Resend)
is the reliable production path. SMTP remains supported for local development
and non-restricted hosts. A missing provider is a no-op (debug log only), which
keeps development, CI, and the test suite free of real mail delivery.

No recipient, subject, exception text, or provider credential is ever logged:
those can leak personal data or secrets into shared log streams.
"""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

import httpx
import tenacity

from src.core.config import settings

logger = logging.getLogger("civicpulse")

_RESEND_ENDPOINT = "https://api.resend.com/emails"


def resend_configured() -> bool:
    """True when the HTTPS email provider has a key configured."""
    return bool(settings.RESEND_API_KEY)


def smtp_configured() -> bool:
    """True when an SMTP host is configured so we can actually send mail."""
    return bool(settings.SMTP_HOST)


def email_channel() -> str:
    """Name the provider ``send_email`` would use, for safe structured logs."""
    if resend_configured():
        return "resend"
    if smtp_configured():
        return "smtp"
    return "none"


# Transient transport failures are worth a retry with backoff; everything else
# (bad credentials, refused recipients, malformed addresses) is not — retrying
# cannot fix it and can trip a provider's lockout policy. `OSError` covers
# `ConnectionRefusedError`/`socket.gaierror`/`TimeoutError`; the SMTP subclasses
# cover a server that dropped the connection mid-session.
_RETRYABLE_SMTP: tuple[type[Exception], ...] = (
    OSError,
    TimeoutError,
    smtplib.SMTPServerDisconnected,
    smtplib.SMTPConnectError,
)


def _log_email_retry(retry_state: tenacity.RetryCallState) -> None:
    """Log a retry without echoing the exception, which may contain credentials."""
    logger.warning(
        "Retrying email delivery",
        extra={"event_type": "email_send_retry", "attempt": retry_state.attempt_number},
    )


def _is_retryable_resend(exception: BaseException) -> bool:
    if isinstance(exception, (httpx.TimeoutException, httpx.TransportError)):
        return True
    return isinstance(exception, httpx.HTTPStatusError) and exception.response.status_code >= 500


def _send_resend_once(subject: str, to: str, text: str) -> None:
    payload = {
        "from": settings.RESEND_FROM or settings.SMTP_FROM,
        "to": [to],
        "subject": subject,
        "text": text,
    }
    headers = {"Authorization": f"Bearer {settings.RESEND_API_KEY}"}
    with httpx.Client(timeout=15) as client:
        response = client.post(_RESEND_ENDPOINT, headers=headers, json=payload)
    if response.status_code >= 500:
        raise httpx.HTTPStatusError(
            "Email provider server error",
            request=response.request,
            response=response,
        )
    response.raise_for_status()


@tenacity.retry(
    retry=tenacity.retry_if_exception(_is_retryable_resend),
    wait=tenacity.wait_exponential(multiplier=1, min=1, max=8),
    stop=tenacity.stop_after_attempt(3),
    reraise=True,
    before_sleep=_log_email_retry,
)
def _send_resend_with_retry(subject: str, to: str, text: str) -> None:
    _send_resend_once(subject, to, text)


def _send_smtp_once(subject: str, to: str, text: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.SMTP_FROM or settings.SMTP_USER or "no-reply@civicpulse.local"
    msg["To"] = to
    msg.set_content(text)

    with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as server:
        server.ehlo()
        server.starttls()
        server.ehlo()
        if settings.SMTP_USER and settings.SMTP_PASS:
            server.login(settings.SMTP_USER, settings.SMTP_PASS)
        server.send_message(msg)


@tenacity.retry(
    retry=tenacity.retry_if_exception_type(_RETRYABLE_SMTP),
    wait=tenacity.wait_exponential(multiplier=1, min=1, max=8),
    stop=tenacity.stop_after_attempt(3),
    reraise=True,
    before_sleep=_log_email_retry,
)
def _send_smtp_with_retry(subject: str, to: str, text: str) -> None:
    _send_smtp_once(subject, to, text)


def send_email(subject: str, to: str, text: str) -> bool:
    """Send a plain-text email. Returns True if a provider accepted the message.

    Raises no exception: transient transport failures are retried with
    exponential backoff, the outcome is logged, and the caller decides what to
    surface. The HTTPS provider is preferred because Render Free cannot reach
    SMTP submission ports; SMTP is the fallback.
    """
    if not to:
        logger.debug("No recipient; skipping email")
        return False

    if resend_configured():
        channel = "resend"
        send = _send_resend_with_retry
    elif smtp_configured():
        channel = "smtp"
        send = _send_smtp_with_retry
    else:
        logger.debug("No email provider configured; skipping email")
        return False

    try:
        send(subject, to, text)
        logger.info(
            "Email delivered",
            extra={"event_type": "email_send_succeeded", "channel": channel},
        )
        return True
    except Exception:  # pragma: no cover - network path
        # Never log the address, subject, exception text, or provider settings.
        logger.warning(
            "Failed to send email",
            extra={"event_type": "email_send_failed", "channel": channel},
        )
        return False
