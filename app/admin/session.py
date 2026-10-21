"""HMAC-signed httpOnly session cookie for the operator SPA.

No new Python dependencies: stdlib ``hmac`` / ``hashlib`` / ``base64``. The
signing key is ``ADMIN_API_TOKEN`` (already required to serve ``/admin/*``).
The current password-hash fingerprint is mixed into the MAC so a password
rotation drops outstanding cookies. The cookie value is not the API token
and is never sent to JavaScript.

Payload: username + tenant_id + exp. Bearer callers never get a cookie.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from typing import NamedTuple

from app.admin.passwords import password_fingerprint

COOKIE_NAME = "labo_admin_session"
COOKIE_PATH = "/admin"
SESSION_TTL_SECONDS = 12 * 60 * 60


class SessionClaims(NamedTuple):
    username: str
    tenant_id: uuid.UUID
    exp: int
    body: str


def secrets_match(provided: str, expected: str) -> bool:
    """Constant-time, length-independent compare of a caller's secret (the
    bearer, Meta's webhook verify token). Empty expected is never a match."""
    if not expected:
        return False
    left = hashlib.sha256(provided.encode("utf-8")).digest()
    right = hashlib.sha256(expected.encode("utf-8")).digest()
    return hmac.compare_digest(left, right)


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64url(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def mint_session(
    username: str,
    *,
    tenant_id: uuid.UUID,
    secret: str,
    password_hash: str,
) -> str:
    """Return a signed cookie value. ``secret`` is ADMIN_API_TOKEN."""
    payload = json.dumps(
        {
            "u": username,
            "t": str(tenant_id),
            "exp": int(time.time()) + SESSION_TTL_SECONDS,
        },
        separators=(",", ":"),
    )
    body = _b64url(payload.encode("utf-8"))
    mac = hmac.new(
        secret.encode("utf-8"),
        f"{body}|{password_fingerprint(password_hash)}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return f"v1.{body}.{mac}"


def read_claims(value: str) -> SessionClaims | None:
    try:
        version, body, _mac = value.split(".", 2)
    except ValueError:
        return None
    if version != "v1" or not body:
        return None
    try:
        payload = json.loads(_unb64url(body))
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    exp = payload.get("exp")
    user = payload.get("u")
    tenant = payload.get("t")
    if not isinstance(exp, int) or not isinstance(user, str) or not isinstance(tenant, str):
        return None
    try:
        tenant_id = uuid.UUID(tenant)
    except ValueError:
        return None
    return SessionClaims(username=user, tenant_id=tenant_id, exp=exp, body=body)


def verify_session(value: str, *, secret: str, password_hash: str) -> SessionClaims | None:
    """Claims when the cookie is current for this operator hash; else None.

    Old cookies (no tenant_id, MAC over the env password) fail closed here.
    """
    claims = read_claims(value)
    if claims is None:
        return None
    try:
        _version, _body, mac = value.split(".", 2)
    except ValueError:
        return None
    if not mac:
        return None
    expected = hmac.new(
        secret.encode("utf-8"),
        f"{claims.body}|{password_fingerprint(password_hash)}".encode(),
        hashlib.sha256,
    ).hexdigest()
    if len(mac) != len(expected) or not hmac.compare_digest(mac, expected):
        return None
    if claims.exp < int(time.time()):
        return None
    return claims
