"""Security primitives: password hashing, signed sessions, CSRF, rate limits.

No third-party crypto dependency is required; only the Python standard library
is used.  Passwords are hashed with scrypt, sessions are HMAC-signed cookies and
mutating requests require a per-session CSRF token.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

SCRYPT_N = 2 ** 15
SCRYPT_R = 8
SCRYPT_P = 1
SESSION_COOKIE = "lncc_session"
CSRF_HEADER = "X-CSRF-Token"


# ------------------------------------------------------------------ passwords
def hash_password(password: str) -> str:
    if not password or len(password) < 8:
        raise ValueError("password must be at least 8 characters")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=SCRYPT_N,
                           r=SCRYPT_R, p=SCRYPT_P, dklen=32,
                           maxmem=128 * 1024 * 1024)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, encoded: str) -> bool:
    if not encoded:
        return False
    try:
        scheme, n, r, p, salt_b64, hash_b64 = encoded.split("$")
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
        digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=int(n),
                               r=int(r), p=int(p), dklen=len(expected),
                               maxmem=128 * 1024 * 1024)
        return hmac.compare_digest(digest, expected)
    except (ValueError, TypeError):
        return False


# ------------------------------------------------------------------- secrets
def load_or_create_secret(path: str | Path) -> bytes:
    p = Path(path)
    if p.exists():
        data = p.read_bytes().strip()
        if len(data) >= 32:
            return data
    p.parent.mkdir(parents=True, exist_ok=True)
    secret = secrets.token_hex(32).encode()
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(secret)
    return secret


# ------------------------------------------------------------------- sessions
class SessionSigner:
    """HMAC-signed, stateless session cookies."""

    def __init__(self, secret: bytes, max_age_seconds: int = 12 * 3600):
        self.secret = secret
        self.max_age = max_age_seconds

    def _sign(self, payload: bytes) -> str:
        return hmac.new(self.secret, payload, hashlib.sha256).hexdigest()

    def issue(self, *, sub: str = "local", language: str = "en",
              csrf: str | None = None) -> tuple[str, str]:
        csrf_token = csrf or secrets.token_urlsafe(32)
        payload = {
            "sub": sub,
            "lang": language,
            "csrf": csrf_token,
            "exp": int(time.time()) + self.max_age,
            "nonce": secrets.token_urlsafe(8),
        }
        raw = json.dumps(payload, separators=(",", ":")).encode()
        token = base64.urlsafe_b64encode(raw).decode().rstrip("=") + "." + self._sign(raw)
        return token, csrf_token

    def verify(self, token: str | None) -> dict[str, Any] | None:
        if not token or "." not in token:
            return None
        body, signature = token.rsplit(".", 1)
        try:
            padded = body + "=" * (-len(body) % 4)
            raw = base64.urlsafe_b64decode(padded.encode())
        except (ValueError, TypeError):
            return None
        if not hmac.compare_digest(self._sign(raw), signature):
            return None
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return None
        if not isinstance(payload, dict) or int(payload.get("exp", 0)) < time.time():
            return None
        return payload


# ---------------------------------------------------------------- rate limit
class LoginRateLimiter:
    def __init__(self, max_attempts: int = 8, window_seconds: int = 300):
        self.max_attempts = max_attempts
        self.window = window_seconds
        self._attempts: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        q = self._attempts.setdefault(key, deque())
        while q and now - q[0] > self.window:
            q.popleft()
        return q

    def blocked(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            return len(self._prune(key, now)) >= self.max_attempts

    def failure(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._prune(key, now).append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._attempts.pop(key, None)


# ------------------------------------------------------------------ access
def is_loopback(value: str) -> bool:
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


def client_allowed(client_ip: str, bind_ip: str, allowed_cidrs: tuple[str, ...]) -> bool:
    """Only loopback clients are trusted by default.

    When the dashboard listens on a non-loopback interface, clients must match
    an explicitly configured management CIDR.
    """
    if is_loopback(client_ip):
        return True
    if is_loopback(bind_ip):
        return False
    try:
        addr = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    for cidr in allowed_cidrs:
        try:
            if addr in ipaddress.ip_network(cidr, strict=False):
                return True
        except ValueError:
            continue
    return False


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "geolocation=(), camera=(), microphone=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}
