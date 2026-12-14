from __future__ import annotations

import pytest

from lncc.security import (
    LoginRateLimiter,
    SessionSigner,
    client_allowed,
    hash_password,
    is_loopback,
    verify_password,
)


def test_password_hash_roundtrip():
    encoded = hash_password("correct horse battery staple")
    assert encoded.startswith("scrypt$")
    assert verify_password("correct horse battery staple", encoded)
    assert not verify_password("wrong password", encoded)
    assert not verify_password("correct horse battery staple", "garbage")


def test_short_password_rejected():
    with pytest.raises(ValueError):
        hash_password("short")


def test_session_signing_and_tampering():
    signer = SessionSigner(b"x" * 32, max_age_seconds=60)
    token, csrf = signer.issue(sub="admin", language="fa")
    payload = signer.verify(token)
    assert payload and payload["sub"] == "admin" and payload["csrf"] == csrf
    assert payload["lang"] == "fa"
    assert signer.verify(token[:-2] + "xx") is None
    assert signer.verify("not-a-token") is None


def test_session_expiry():
    signer = SessionSigner(b"y" * 32, max_age_seconds=-1)
    token, _ = signer.issue()
    assert signer.verify(token) is None


def test_login_rate_limiter():
    limiter = LoginRateLimiter(max_attempts=3, window_seconds=60)
    assert not limiter.blocked("1.2.3.4")
    for _ in range(3):
        limiter.failure("1.2.3.4")
    assert limiter.blocked("1.2.3.4")
    assert not limiter.blocked("5.6.7.8")
    limiter.reset("1.2.3.4")
    assert not limiter.blocked("1.2.3.4")


def test_client_allowed_rules():
    assert is_loopback("127.0.0.1")
    assert client_allowed("127.0.0.1", "127.0.0.1", ())
    assert not client_allowed("192.168.1.20", "127.0.0.1", ())
    assert not client_allowed("192.168.1.20", "0.0.0.0", ())
    assert client_allowed("192.168.1.20", "0.0.0.0", ("192.168.1.0/24",))
    assert not client_allowed("10.0.0.5", "0.0.0.0", ("192.168.1.0/24",))
    assert not client_allowed("not-an-ip", "0.0.0.0", ("0.0.0.0/0",))
