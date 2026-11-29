"""Email delivery logs must not leak recipients, subjects, or credentials.

Both providers are covered: the HTTPS provider (preferred on Render Free) and
the SMTP fallback.
"""
from __future__ import annotations

import logging
from unittest.mock import patch

import httpx

from src.core.config import settings
from src.core.email import email_channel, send_email

_REQUEST = httpx.Request("POST", "https://api.resend.com/emails")


def _smtp_only(monkeypatch) -> None:
    monkeypatch.setattr(settings, "RESEND_API_KEY", "")
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.invalid")


def test_successful_send_log_is_redacted(monkeypatch, caplog) -> None:
    _smtp_only(monkeypatch)

    with patch("src.core.email._send_smtp_once"):
        with caplog.at_level(logging.DEBUG, logger="civicpulse"):
            assert send_email("Reset subject", "recipient@example.com", "body") is True

    assert any(record.getMessage() == "Email delivered" for record in caplog.records)
    assert "recipient@example.com" not in caplog.text
    assert "Reset subject" not in caplog.text


def test_failed_send_and_retries_do_not_log_secrets(monkeypatch, caplog) -> None:
    _smtp_only(monkeypatch)
    monkeypatch.setattr("tenacity.nap.sleep", lambda _: None)

    secret_marker = "smtp.invalid user@example.com hunter2"
    with patch("src.core.email._send_smtp_once", side_effect=OSError(secret_marker)):
        with caplog.at_level(logging.DEBUG, logger="civicpulse"):
            assert send_email("Reset subject", "recipient@example.com", "body") is False

    assert any(record.getMessage() == "Failed to send email" for record in caplog.records)
    assert any(record.getMessage() == "Retrying email delivery" for record in caplog.records)
    assert "recipient@example.com" not in caplog.text
    assert "hunter2" not in caplog.text
    assert "smtp.invalid" not in caplog.text


def test_selected_channel_is_safe_and_ordered(monkeypatch) -> None:
    monkeypatch.setattr(settings, "RESEND_API_KEY", "resend-secret-marker")
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.invalid")
    assert email_channel() == "resend"

    monkeypatch.setattr(settings, "RESEND_API_KEY", "")
    assert email_channel() == "smtp"

    monkeypatch.setattr(settings, "SMTP_HOST", "")
    assert email_channel() == "none"


def test_missing_providers_log_is_redacted(monkeypatch, caplog) -> None:
    monkeypatch.setattr(settings, "RESEND_API_KEY", "")
    monkeypatch.setattr(settings, "SMTP_HOST", "")

    with caplog.at_level(logging.DEBUG, logger="civicpulse"):
        assert send_email("Reset subject", "recipient@example.com", "body") is False

    assert "recipient@example.com" not in caplog.text


def test_https_provider_is_preferred_and_redacted(monkeypatch, caplog) -> None:
    monkeypatch.setattr(settings, "RESEND_API_KEY", "resend-secret-marker")
    monkeypatch.setattr(settings, "RESEND_FROM", "sender@example.com")
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.invalid")

    with patch("src.core.email.httpx.Client") as client_cls, patch(
        "src.core.email._send_smtp_once"
    ) as smtp_send:
        client = client_cls.return_value.__enter__.return_value
        client.post.return_value = httpx.Response(202, request=_REQUEST)
        with caplog.at_level(logging.DEBUG, logger="civicpulse"):
            assert send_email("Reset subject", "recipient@example.com", "body") is True

    assert not smtp_send.called
    assert any(record.getMessage() == "Email delivered" for record in caplog.records)
    assert "resend-secret-marker" not in caplog.text
    assert "recipient@example.com" not in caplog.text
    assert "Reset subject" not in caplog.text


def test_https_provider_failure_is_observable_without_leaking_key(monkeypatch, caplog) -> None:
    monkeypatch.setattr(settings, "RESEND_API_KEY", "resend-secret-marker")
    monkeypatch.setattr(settings, "RESEND_FROM", "sender@example.com")

    with patch("src.core.email.httpx.Client") as client_cls:
        client = client_cls.return_value.__enter__.return_value
        client.post.return_value = httpx.Response(401, request=_REQUEST)
        with caplog.at_level(logging.DEBUG, logger="civicpulse"):
            assert send_email("Reset subject", "recipient@example.com", "body") is False

    assert any(record.getMessage() == "Failed to send email" for record in caplog.records)
    assert "resend-secret-marker" not in caplog.text
    assert "recipient@example.com" not in caplog.text
