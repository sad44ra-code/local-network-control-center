from __future__ import annotations

import re
import time

import pytest
from fastapi.testclient import TestClient

from lncc.config import Config
from lncc.db import Database
from lncc.main import create_app
from lncc.security import hash_password


class StubMonitor:
    def snapshot(self):
        now = int(time.time())
        return {
            "started_at": now - 100, "updated_at": now,
            "interfaces": [{
                "name": "enp3s0", "kind": "ethernet", "mac": "02:00:00:00:00:01",
                "operstate": "up", "mtu": 1500, "speed_mbps": 1000,
                "addresses": ["192.168.1.10/24"], "is_default": True, "ssid": None,
                "channel": None, "frequency_mhz": None, "signal_dbm": None,
                "link_quality": None, "tx_bitrate": None, "driver": "test",
            }],
            "upstream": {"name": "enp3s0", "kind": "ethernet", "addresses": ["192.168.1.10/24"],
                         "gateway": "192.168.1.1", "is_default": True},
            "rates": {"enp3s0": {"rx_bps": 1000.0, "tx_bps": 500.0}},
            "total_rx_bytes": 10000, "total_tx_bytes": 5000,
            "latency_ms": 8.0, "internet_ok": True,
            "online_devices": 1, "devices": [{
                "mac": "aa:bb:cc:dd:ee:01", "ip": "192.168.1.20", "hostname": "phone",
                "vendor": "Acme", "connection_type": "wifi", "iface": "ap0",
                "online": True, "neighbor_state": "REACHABLE", "first_seen": now - 500,
                "last_seen": now, "connected_seconds": 100, "signal_dbm": -55,
                "link_speed": "300 Mbps", "session_rx_bytes": 10, "session_tx_bytes": 5,
                "rx_bytes": None, "tx_bytes": None, "trusted": False, "blocked": False,
                "allowed": False, "label": "", "notes": "", "rx_bps": 10.0, "tx_bps": 5.0,
                "blocked_attempts": 0,
            }],
            "speed_history": [{"ts": now - 2, "rx_bps": 10.0, "tx_bps": 4.0},
                              {"ts": now, "rx_bps": 12.0, "tx_bps": 5.0}],
            "network_since": now - 3600, "hotspot": {"unavailable": True},
            "bypass": {"unavailable": True}, "helper_available": False,
            "system_uptime_seconds": 7200,
            "wireless": {"adapters": [], "ap_capable": []},
        }


def make_client(config: Config) -> TestClient:
    app = create_app(config, start_monitor=False)
    app.state.ctx.monitor = StubMonitor()
    return TestClient(app, client=("127.0.0.1", 5555))


def csrf(client: TestClient, path: str = "/") -> str:
    response = client.get(path)
    assert response.status_code == 200, response.text
    match = re.search(r'name="csrf-token" content="([^"]+)"', response.text)
    assert match, "csrf meta tag missing"
    return match.group(1)


@pytest.fixture
def client(config: Config) -> TestClient:
    with make_client(config) as test_client:
        yield test_client


def test_pages_render(client: TestClient):
    for path in ("/", "/devices", "/hotspot", "/bypass", "/security", "/settings"):
        response = client.get(path)
        assert response.status_code == 200, (path, response.text[:200])
        assert "text/html" in response.headers["content-type"]


def test_persian_rtl(client: TestClient):
    response = client.get("/?lang=fa")
    assert response.status_code == 200
    assert 'dir="rtl"' in response.text
    assert response.cookies.get("lncc_lang") == "fa"


def test_dashboard_api(client: TestClient):
    data = client.get("/api/dashboard").json()
    assert data["network"]["internet_ok"] is True
    assert data["network"]["upstream"]["name"] == "enp3s0"
    assert data["devices"]["online"] == 1
    assert data["helper_available"] is False
    assert data["hotspot"]["unavailable"] is True
    live = client.get("/api/traffic/live").json()
    assert live["rx_bps"] == 1000.0


def test_api_requires_csrf_for_mutation(client: TestClient, config: Config, db: Database):
    db.upsert_device("aa:bb:cc:dd:ee:01", ip="192.168.1.20")
    response = client.patch("/api/devices/aa:bb:cc:dd:ee:01", json={"trusted": True})
    assert response.status_code == 403
    token = csrf(client)
    response = client.patch("/api/devices/aa:bb:cc:dd:ee:01", json={"trusted": True},
                            headers={"X-CSRF-Token": token})
    assert response.status_code == 200, response.text
    assert response.json()["device"]["trusted"] == 1


def test_device_patch_validates_mac(client: TestClient):
    token = csrf(client)
    response = client.patch("/api/devices/not-a-mac", json={"trusted": True},
                            headers={"X-CSRF-Token": token})
    assert response.status_code == 400


def test_thresholds_and_allowlist(client: TestClient, db: Database):
    token = csrf(client)
    headers = {"X-CSRF-Token": token}
    response = client.post("/api/security/thresholds", headers=headers, json={
        "download_alert_mbps": 42.5, "upload_alert_mbps": 7.5,
        "device_daily_limit_gb": 3.5, "allowlist_mode": True,
    })
    assert response.status_code == 200, response.text
    assert db.get_setting("monitor.download_alert_mbps") == "42.5"
    assert db.get_setting("security.allowlist_mode") == "1"
    data = client.get("/api/security/thresholds").json()
    assert data["download_alert_mbps"] == 42.5
    assert data["allowlist_mode"] is True


def test_non_local_client_forbidden(config: Config):
    app = create_app(config, start_monitor=False)
    app.state.ctx.monitor = StubMonitor()
    with TestClient(app, client=("192.168.1.50", 1234)) as remote:
        assert remote.get("/").status_code == 403
        assert remote.get("/healthz").status_code == 403


def test_healthz_is_public_when_authorized(client: TestClient):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_login_flow(make_config):
    config = make_config(server={"admin_password_hash": hash_password("test-password-123")})
    with make_client(config) as client:
        assert client.get("/", follow_redirects=False).status_code == 303
        login = client.get("/login")
        assert login.status_code == 200
        login_csrf = client.cookies.get("lncc_login_csrf")
        assert login_csrf
        bad = client.post("/login", data={"csrf_token": login_csrf, "password": "wrong-password", "next": "/"},
                          follow_redirects=False)
        assert bad.status_code == 401
        good = client.post("/login", data={"csrf_token": login_csrf,
                                           "password": "test-password-123", "next": "/"},
                           follow_redirects=False)
        assert good.status_code == 303
        assert client.get("/api/settings").status_code == 200


def test_login_rejects_bad_csrf(make_config):
    config = make_config(server={"admin_password_hash": hash_password("test-password-123")})
    with make_client(config) as client:
        client.get("/login")
        response = client.post("/login", data={"csrf_token": "wrong", "password": "test-password-123"})
        assert response.status_code == 403


def test_settings_hides_secrets(make_config):
    config = make_config(hotspot={"password": "VerySecret123"})
    with make_client(config) as client:
        text = client.get("/api/settings").text
        assert "VerySecret123" not in text
