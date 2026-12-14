from __future__ import annotations

from types import SimpleNamespace

import pytest

from lncc.helper.ops import Operations, OpError
from lncc.helper.runner import FakeRunner


class StubHotspot:
    manual_hold = __import__("pathlib").Path("/nonexistent/lncc-hold")

    def __init__(self, running: bool = False):
        self.running = running
        self.applied: list[dict] = []

    def load_state(self):
        return SimpleNamespace(running=self.running)

    def detect_nm_wifi(self):
        return None

    def _nm_ap_profile(self):
        return None

    def route_mode(self):
        return {"mode": "vpn", "applied": False, "direct_mark": "0x2024", "vpn_path": "none"}

    def set_route_mode(self, mode):
        self.route = mode
        return {"mode": mode, "applied": mode == "direct", "direct_mark": "0x2024",
                "vpn_path": "none"}

    def apply_firewall(self, **kwargs):
        self.applied.append(kwargs)
        return {"applied": True}

    def status(self):
        return {"running": self.running}

    def start(self, bypass_active=False):
        self.running = True
        return {"running": True}

    def stop(self):
        self.running = False
        return {"running": False}


class StubHiddify:
    def __init__(self):
        self.running = False
        self.stopped = 0

    def load_state(self):
        return SimpleNamespace(running=self.running)

    def start(self, refresh=False):
        self.running = True
        return {"running": True, "selected_config": "node-1"}

    def stop(self):
        self.running = False
        self.stopped += 1
        return {"running": False}

    def select_best(self, refresh=False):
        return {"selected": "node-1", "latency_ms": 12.5}

    def detect(self, use_cache=True):
        return {"desktop_tunnel_active": False}

    def status(self):
        return {"running": self.running, "desktop_tunnel_active": False}


@pytest.fixture
def ops(config):
    hotspot = StubHotspot()
    hiddify = StubHiddify()
    operations = Operations(config, runner=FakeRunner(), hotspot=hotspot, hiddify=hiddify)
    return operations, hotspot, hiddify


def test_unknown_op(ops):
    operations, _, _ = ops
    with pytest.raises(OpError) as exc:
        operations.dispatch("shell.exec", {})
    assert exc.value.code == "unknown_op"


def test_nft_sync_skipped_when_hotspot_stopped(ops):
    operations, _, _ = ops
    assert operations.dispatch("nft.sync", {}) == {"applied": False, "reason": "hotspot_not_running"}


def test_nft_sync_validates_macs(ops):
    operations, hotspot, _ = ops
    hotspot.running = True
    with pytest.raises(OpError) as exc:
        operations.dispatch("nft.sync", {"blocked_macs": ["not-a-mac"]})
    assert exc.value.code == "invalid_params"
    with pytest.raises(OpError):
        operations.dispatch("nft.sync", {"accounting_ips": ["8.8.8.8"]})
    result = operations.dispatch("nft.sync", {"blocked_macs": ["AA:BB:CC:DD:EE:FF"],
                                              "accounting_ips": ["10.42.0.5"],
                                              "bypass_active": False})
    assert result == {"applied": True}
    assert hotspot.applied[-1]["blocked_macs"] == ["aa:bb:cc:dd:ee:ff"]


def test_bypass_lifecycle(ops):
    operations, hotspot, hiddify = ops
    result = operations.dispatch("bypass.start", {"refresh": False})
    assert result["running"] is True
    assert hotspot.running is True
    assert hotspot.applied[-1]["bypass_active"] is True
    operations.dispatch("bypass.stop", {})
    assert hiddify.stopped == 1
    assert hotspot.applied[-1]["bypass_active"] is False


def test_password_length_validation(ops):
    operations, _, _ = ops
    with pytest.raises(OpError) as exc:
        operations.dispatch("hotspot.set_password", {"length": 5})
    assert exc.value.code == "invalid_params"


def test_ping(ops):
    operations, _, _ = ops
    data = operations.dispatch("ping", {})
    assert data["pong"] is True
