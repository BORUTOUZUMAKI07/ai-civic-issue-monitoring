"""Email delivery logs must not leak recipients, SMTP settings, or credentials."""
from __future__ import annotations

import logging
from unittest.mock import patch

from src.core.config import settings
from src.core.email import send_email


def test_successful_send_log_is_redacted(monkeypatch, caplog) -> None:
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.invalid")

    with patch("src.core.email._send_once"):
        with caplog.at_level(logging.DEBUG, logger="civicpulse"):
            assert send_email("Reset subject", "recipient@example.com", "body") is True

    assert any(record.getMessage() == "Email delivered" for record in caplog.records)
    assert "recipient@example.com" not in caplog.text
    assert "Reset subject" not in caplog.text


def test_failed_send_and_retries_do_not_log_secrets(monkeypatch, caplog) -> None:
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.invalid")
    monkeypatch.setattr("tenacity.nap.sleep", lambda _: None)

    secret_marker = "smtp.invalid user@example.com hunter2"
    with patch("src.core.email._send_once", side_effect=OSError(secret_marker)):
        with caplog.at_level(logging.DEBUG, logger="civicpulse"):
            assert send_email("Reset subject", "recipient@example.com", "body") is False

    assert any(record.getMessage() == "Failed to send email" for record in caplog.records)
    assert any(record.getMessage() == "Retrying email delivery" for record in caplog.records)
    assert "recipient@example.com" not in caplog.text
    assert "hunter2" not in caplog.text
    assert "smtp.invalid" not in caplog.text


def test_missing_smtp_config_log_is_redacted(monkeypatch, caplog) -> None:
    monkeypatch.setattr(settings, "SMTP_HOST", "")

    with caplog.at_level(logging.DEBUG, logger="civicpulse"):
        assert send_email("Reset subject", "recipient@example.com", "body") is False

    assert "recipient@example.com" not in caplog.text
