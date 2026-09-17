"""HMAC-signed httpOnly session cookie for the operator SPA.

No new Python dependencies: stdlib ``hmac`` / ``hashlib`` / ``base64``. The
signing key is ``ADMIN_API_TOKEN`` (already required to serve ``/admin/*``).
The current ``ADMIN_UI_PASSWORD`` fingerprint is mixed into the MAC so a
password rotation drops outstanding cookies. The cookie value is not the
API token and is never sent to JavaScript.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

COOKIE_NAME = "labo_admin_session"
COOKIE_PATH = "/admin"
SESSION_TTL_SECONDS = 12 * 60 * 60


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64url(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _password_fp(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()[:16]


def mint_session(username: str, *, secret: str, password: str) -> str:
    """Return a signed cookie value. ``secret`` is ADMIN_API_TOKEN."""
    payload = json.dumps(
        {"u": username, "exp": int(time.time()) + SESSION_TTL_SECONDS},
        separators=(",", ":"),
    )
    body = _b64url(payload.encode("utf-8"))
    mac = hmac.new(
        secret.encode("utf-8"),
        f"{body}|{_password_fp(password)}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return f"v1.{body}.{mac}"


def verify_session(value: str, *, secret: str, password: str, username: str) -> bool:
    """True when the cookie is a current session for ``username``."""
    try:
        version, body, mac = value.split(".", 2)
    except ValueError:
        return False
    if version != "v1" or not body or not mac:
        return False
    expected = hmac.new(
        secret.encode("utf-8"),
        f"{body}|{_password_fp(password)}".encode(),
        hashlib.sha256,
    ).hexdigest()
    if len(mac) != len(expected) or not hmac.compare_digest(mac, expected):
        return False
    try:
        payload = json.loads(_unb64url(body))
    except (ValueError, json.JSONDecodeError):
        return False
    if not isinstance(payload, dict):
        return False
    exp = payload.get("exp")
    user = payload.get("u")
    if not isinstance(exp, int) or not isinstance(user, str):
        return False
    if exp < int(time.time()):
        return False
    if len(user) != len(username) or not hmac.compare_digest(user, username):
        return False
    return True
