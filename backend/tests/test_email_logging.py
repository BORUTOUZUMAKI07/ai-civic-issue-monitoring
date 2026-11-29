"""Email delivery logs must not leak recipients, subjects, or credentials.

CivicPulse sends only through the Gmail API over HTTPS. Both the refresh-token
exchange and the messages.send call must stay redacted in structured logs.
"""

from __future__ import annotations

import logging
from unittest.mock import patch

import httpx

from src.core.config import settings
from src.core.email import email_channel, send_email

_TOKEN_REQUEST = httpx.Request("POST", "https://oauth2.googleapis.com/token")
_SEND_REQUEST = httpx.Request("POST", "https://gmail.googleapis.com/gmail/v1/users/me/messages/send")


def _configure_gmail(monkeypatch) -> None:
    monkeypatch.setattr(settings, "GMAIL_REFRESH_TOKEN", "refresh-token-marker")
    monkeypatch.setattr(settings, "GMAIL_FROM", "sender@example.com")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "client-id-marker")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "client-secret-marker")


def _token_response(status: int = 200) -> httpx.Response:
    return httpx.Response(
        status,
        json={"access_token": "access-token-marker"},
        request=_TOKEN_REQUEST,
    )


def _send_response(status: int = 200) -> httpx.Response:
    return httpx.Response(status, json={"id": "message-id"}, request=_SEND_REQUEST)


def test_successful_send_log_is_redacted(monkeypatch, caplog) -> None:
    _configure_gmail(monkeypatch)

    with patch("src.core.email.httpx.Client") as client_cls:
        client = client_cls.return_value.__enter__.return_value
        client.post.side_effect = [_token_response(), _send_response()]
        with caplog.at_level(logging.DEBUG, logger="civicpulse"):
            assert send_email("Reset subject", "recipient@example.com", "body") is True

    assert any(record.getMessage() == "Email delivered" for record in caplog.records)
    assert "recipient@example.com" not in caplog.text
    assert "Reset subject" not in caplog.text
    assert "refresh-token-marker" not in caplog.text
    assert "access-token-marker" not in caplog.text


def test_failed_send_and_retries_do_not_log_secrets(monkeypatch, caplog) -> None:
    _configure_gmail(monkeypatch)
    monkeypatch.setattr("tenacity.nap.sleep", lambda _: None)

    with patch("src.core.email.httpx.Client") as client_cls:
        client = client_cls.return_value.__enter__.return_value
        client.post.side_effect = [
            _token_response(),
            _send_response(503),
            _token_response(),
            _send_response(200),
        ]
        with caplog.at_level(logging.DEBUG, logger="civicpulse"):
            assert send_email("Reset subject", "recipient@example.com", "body") is True

    assert any(record.getMessage() == "Retrying email delivery" for record in caplog.records)
    assert any(record.getMessage() == "Email delivered" for record in caplog.records)
    assert "recipient@example.com" not in caplog.text
    assert "Reset subject" not in caplog.text
    assert "client-secret-marker" not in caplog.text
    assert "access-token-marker" not in caplog.text


def test_permanent_failure_is_observable_without_leaking_secrets(monkeypatch, caplog) -> None:
    _configure_gmail(monkeypatch)

    with patch("src.core.email.httpx.Client") as client_cls:
        client = client_cls.return_value.__enter__.return_value
        client.post.side_effect = [_token_response(), _send_response(401)]
        with caplog.at_level(logging.DEBUG, logger="civicpulse"):
            assert send_email("Reset subject", "recipient@example.com", "body") is False

    assert any(record.getMessage() == "Failed to send email" for record in caplog.records)
    assert "recipient@example.com" not in caplog.text
    assert "client-secret-marker" not in caplog.text
    assert "access-token-marker" not in caplog.text


def test_selected_channel_is_safe(monkeypatch) -> None:
    _configure_gmail(monkeypatch)
    assert email_channel() == "gmail"

    monkeypatch.setattr(settings, "GMAIL_REFRESH_TOKEN", "")
    assert email_channel() == "none"


def test_missing_provider_log_is_redacted(monkeypatch, caplog) -> None:
    monkeypatch.setattr(settings, "GMAIL_REFRESH_TOKEN", "")

    with caplog.at_level(logging.DEBUG, logger="civicpulse"):
        assert send_email("Reset subject", "recipient@example.com", "body") is False

    assert "recipient@example.com" not in caplog.text
    assert "Reset subject" not in caplog.text
