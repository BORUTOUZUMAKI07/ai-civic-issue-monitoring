#!/usr/bin/env python3
"""One-time Gmail API (HTTPS) sender setup.

Run from the repo root:

    pixi run -e default python backend/scripts/gmail_oauth_setup.py

The script opens a short-lived localhost redirect, prints an authorization URL,
and waits for Google to call it back. Approving the URL grants only
``gmail.send`` plus basic identity so the correct From address can be stored.
The resulting refresh token and sender address are written to the gitignored
``backend/.env`` file. No token value is printed.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

_BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_BACKEND_DIR))

from src.core.config import settings  # noqa: E402

_REDIRECT_PATH = "/oauth2/callback"
_REDIRECT_URI = f"http://localhost:8080{_REDIRECT_PATH}"
_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
_SCOPES = "openid email https://www.googleapis.com/auth/gmail.send"


class _CallbackState:
    def __init__(self) -> None:
        self.code: str | None = None
        self.error: str | None = None
        self.done = threading.Event()


def _make_handler(expected_state: str, state: _CallbackState):
    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            parsed = urlparse(self.path)
            if parsed.path != _REDIRECT_PATH:
                self.send_response(404)
                self.end_headers()
                return

            params = parse_qs(parsed.query)
            returned_state = params.get("state", [""])[0]
            if returned_state != expected_state:
                state.error = "OAuth state mismatch"
            elif params.get("error"):
                state.error = "Authorization was denied or failed"
            else:
                state.code = params.get("code", [""])[0] or None
                if not state.code:
                    state.error = "Authorization code missing"

            body = b"Gmail authorization complete. You can close this tab."
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            state.done.set()

        def log_message(self, *args) -> None:
            # The callback URL contains a one-time code; never echo it to logs.
            return

    return CallbackHandler


def _email_from_id_token(id_token: str) -> str:
    """Read the email claim for the From header; not used for authentication."""
    parts = id_token.split(".")
    if len(parts) != 3:
        raise RuntimeError("Google returned an invalid identity token")

    payload = parts[1]
    padded = payload + "=" * (-len(payload) % 4)
    try:
        decoded = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (ValueError, TypeError) as exc:
        raise RuntimeError("Google returned an invalid identity token") from exc
    if not isinstance(decoded, dict):
        raise RuntimeError("Google returned an invalid identity token")

    email = decoded.get("email", "")
    if not isinstance(email, str) or not email:
        raise RuntimeError("Google did not return an email claim")
    return email.lower()


def _update_env(values: dict[str, str]) -> None:
    """Update keys in backend/.env without touching any other local setting."""
    env_path = _BACKEND_DIR / ".env"
    original = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
    lines = original.splitlines()
    seen: set[str] = set()

    updated: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in values:
                if key not in seen:
                    updated.append(f"{key}={values[key]}")
                    seen.add(key)
                continue
        updated.append(line)

    for key, value in values.items():
        if key not in seen:
            if updated and updated[-1].strip():
                updated.append("")
            updated.append(f"{key}={value}")

    env_path.write_text("\n".join(updated).rstrip() + "\n", encoding="utf-8")


def main() -> int:
    if not settings.GOOGLE_CLIENT_ID or not settings.GOOGLE_CLIENT_SECRET:
        print("GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET must be set in backend/.env first.", file=sys.stderr)
        return 1

    expected_state = secrets.token_urlsafe(24)
    state = _CallbackState()
    server = ThreadingHTTPServer(("localhost", 8080), _make_handler(expected_state, state))
    params = {
        "response_type": "code",
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": _REDIRECT_URI,
        "scope": _SCOPES,
        "state": expected_state,
        "access_type": "offline",
        "prompt": "consent",
    }
    auth_url = f"{_AUTH_ENDPOINT}?{urlencode(params)}"

    url_file = Path(os.environ.get("TEMP", "/tmp")) / "civicpulse-gmail-oauth-url.txt"
    url_file.write_text(auth_url, encoding="utf-8")

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        print(f"Open this URL in the browser and approve Gmail sending:\n{auth_url}")
        print(f"(The same URL was written to {url_file} for browser automation.)")
        print("Waiting for Google callback on http://localhost:8080 ...")
        state.done.wait(timeout=300)
    finally:
        server.shutdown()
        server.server_close()

    if state.error:
        print(f"Gmail setup failed: {state.error}", file=sys.stderr)
        return 1
    if not state.code:
        print("Gmail setup timed out before receiving an authorization code.", file=sys.stderr)
        return 1

    try:
        with httpx.Client(timeout=20) as client:
            response = client.post(
                _TOKEN_ENDPOINT,
                data={
                    "code": state.code,
                    "client_id": settings.GOOGLE_CLIENT_ID,
                    "client_secret": settings.GOOGLE_CLIENT_SECRET,
                    "redirect_uri": _REDIRECT_URI,
                    "grant_type": "authorization_code",
                },
            )
        if response.status_code >= 400:
            # Only print the status and Google's short error code — never the
            # response body, request body, or exception text (all can carry a
            # code or secret).
            error_code = ""
            try:
                payload = response.json()
                if isinstance(payload, dict) and isinstance(payload.get("error"), str):
                    error_code = payload["error"]
            except Exception:
                pass
            print(
                f"Gmail token exchange failed with HTTP {response.status_code}"
                + (f" (error: {error_code})" if error_code else "")
                + "; no values were written.",
                file=sys.stderr,
            )
            return 1
        tokens = response.json()
        refresh_token = tokens.get("refresh_token")
        id_token = tokens.get("id_token")
        if not isinstance(refresh_token, str) or not refresh_token:
            print(
                "Google did not return a refresh token. Revoke this app in Google Account connections and retry.",
                file=sys.stderr,
            )
            return 1
        if not isinstance(id_token, str) or not id_token:
            print("Google did not return an identity token; cannot set GMAIL_FROM.", file=sys.stderr)
            return 1
        sender = _email_from_id_token(id_token)
    except Exception as exc:
        # Redact every known secret/coordinate from the diagnostic text before
        # printing. Nothing here is persisted or sent anywhere.
        detail = str(exc)
        for secret in (settings.GOOGLE_CLIENT_SECRET, settings.GOOGLE_CLIENT_ID, state.code or ""):
            if secret:
                detail = detail.replace(secret, "[REDACTED]")
        print(
            f"Gmail token exchange failed ({type(exc).__module__}.{type(exc).__name__}: {detail[:400]}); "
            "no values were written.",
            file=sys.stderr,
        )
        return 1

    _update_env({"GMAIL_REFRESH_TOKEN": refresh_token, "GMAIL_FROM": sender})
    url_file.unlink(missing_ok=True)
    print("Gmail sender configured in backend/.env. Token value not shown.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
