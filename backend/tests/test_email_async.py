"""The blocking Gmail sender must never run on the event loop thread."""

from __future__ import annotations

import threading

import pytest

from src.core.email import send_email_async


@pytest.mark.asyncio
async def test_send_email_async_runs_the_blocking_sender_in_a_worker_thread(monkeypatch) -> None:
    main_thread = threading.get_ident()
    seen: dict[str, int] = {}

    def fake_send(subject: str, to: str, text: str) -> bool:
        seen["thread"] = threading.get_ident()
        return True

    monkeypatch.setattr("src.core.email.send_email", fake_send)

    result = await send_email_async("Reset subject", "recipient@example.com", "body")

    assert result is True
    assert "thread" in seen
    assert seen["thread"] != main_thread


@pytest.mark.asyncio
async def test_send_email_async_returns_the_sender_failure_result(monkeypatch) -> None:
    monkeypatch.setattr("src.core.email.send_email", lambda *args: False)

    assert await send_email_async("Reset subject", "recipient@example.com", "body") is False


@pytest.mark.asyncio
async def test_password_reset_awaits_the_async_sender(monkeypatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from src.domains.auth import password_reset

    user = SimpleNamespace(id=7, email="user@example.com")

    class FakeRepo:
        def __init__(self, db) -> None:
            self.db = db

        async def get_by_email(self, email: str):
            return user

    fake_send = AsyncMock(return_value=True)
    monkeypatch.setattr(password_reset, "UserRepository", FakeRepo)
    monkeypatch.setattr(password_reset, "send_email_async", fake_send)

    assert await password_reset.send_password_reset_email(object(), "user@example.com") is True
    fake_send.assert_awaited_once()


@pytest.mark.asyncio
async def test_email_verification_awaits_the_async_sender(monkeypatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from src.domains.auth import email_verification

    user = SimpleNamespace(id=7, email="user@example.com", email_verified=False)
    fake_send = AsyncMock(return_value=True)
    monkeypatch.setattr(email_verification, "send_email_async", fake_send)

    assert await email_verification.send_verification_email(object(), user) is True
    fake_send.assert_awaited_once()
