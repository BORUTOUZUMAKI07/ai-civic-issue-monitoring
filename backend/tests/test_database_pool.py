"""Guardrails for the configurable SQLAlchemy connection pool.

Production runs behind Neon's pooled Postgres host. The app-side QueuePool must
stay small enough that multiplying it by workers/instances does not exhaust the
database, while still being tunable without a code change.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from src.core import database
from src.core.config import Settings


def test_default_pool_settings_are_bounded_for_single_worker() -> None:
    settings = Settings(_env_file=None)

    assert settings.DB_POOL_SIZE == 10
    assert settings.DB_MAX_OVERFLOW == 5
    assert settings.DB_POOL_TIMEOUT == 30.0
    assert settings.DB_POOL_RECYCLE == 300


def test_pool_settings_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DB_POOL_SIZE", "6")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "3")
    monkeypatch.setenv("DB_POOL_TIMEOUT", "12.5")
    monkeypatch.setenv("DB_POOL_RECYCLE", "600")

    settings = Settings(_env_file=None)

    assert settings.DB_POOL_SIZE == 6
    assert settings.DB_MAX_OVERFLOW == 3
    assert settings.DB_POOL_TIMEOUT == 12.5
    assert settings.DB_POOL_RECYCLE == 600


def test_non_positive_pool_size_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DB_POOL_SIZE", "0")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_postgres_engine_kwargs_use_configured_pool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(database.settings, "DB_POOL_SIZE", 7)
    monkeypatch.setattr(database.settings, "DB_MAX_OVERFLOW", 4)
    monkeypatch.setattr(database.settings, "DB_POOL_TIMEOUT", 9.0)
    monkeypatch.setattr(database.settings, "DB_POOL_RECYCLE", 450)

    kwargs = database.build_engine_kwargs("postgresql+asyncpg://user:pass@localhost/db")

    assert kwargs["pool_size"] == 7
    assert kwargs["max_overflow"] == 4
    assert kwargs["pool_timeout"] == 9.0
    assert kwargs["pool_recycle"] == 450
    assert kwargs["pool_pre_ping"] is True
    assert kwargs["connect_args"]["statement_cache_size"] == 0


def test_sqlite_engine_kwargs_omit_pool_sizing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(database.settings, "DB_POOL_SIZE", 7)
    monkeypatch.setattr(database.settings, "DB_MAX_OVERFLOW", 4)
    monkeypatch.setattr(database.settings, "DB_POOL_TIMEOUT", 9.0)

    kwargs = database.build_engine_kwargs("sqlite+aiosqlite:///:memory:")

    assert "pool_size" not in kwargs
    assert "max_overflow" not in kwargs
    assert "pool_timeout" not in kwargs
