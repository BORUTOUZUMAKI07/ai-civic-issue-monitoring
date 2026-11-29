"""Unit tests for the one-time Gmail sender setup helper.

``scripts/`` is not an importable package, so the module is loaded by path.
These tests only exercise pure helpers — no network or browser is involved.
"""

from __future__ import annotations

import base64
import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "gmail_oauth_setup.py"


def _load_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("_gmail_oauth_setup_script", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mod = _load_module()


def _id_token(email: str) -> str:
    def part(payload: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")

    return f"{part({'alg': 'none'})}.{part({'email': email})}.{part({'sig': 1})}"


def test_email_from_id_token_reads_only_the_payload_segment() -> None:
    # Regression: splitting on the first dot used to include the signature,
    # which broke base64 decoding with a binascii.Error.
    assert mod._email_from_id_token(_id_token("Sender@Example.com")) == "sender@example.com"


@pytest.mark.parametrize("token", ["", "header.only", "a.b.c.d"])
def test_email_from_id_token_rejects_malformed_tokens(token: str) -> None:
    with pytest.raises(RuntimeError):
        mod._email_from_id_token(token)
