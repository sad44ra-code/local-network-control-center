from __future__ import annotations

import base64

import pytest

from lncc.helper.hiddify import (
    BypassState,
    HiddifyError,
    HiddifyManager,
    decode_subscription,
    link_endpoint,
    link_name,
)


def test_decode_plain_links():
    text = "vless://a@example.com:443#one\n# comment\ntrojan://b@example.org:8443#two\n"
    links = decode_subscription(text)
    assert len(links) == 2
    assert links[0].startswith("vless://")


def test_decode_base64_subscription():
    raw = "vless://a@example.com:443#one\nvmess://abc#two\n"
    encoded = base64.b64encode(raw.encode()).decode()
    assert len(decode_subscription(encoded)) == 2


def test_decode_garbage_returns_empty():
    assert decode_subscription("") == []
    assert decode_subscription("not a subscription") == []


def test_link_name_and_endpoint():
    assert link_name("vless://uuid@example.com:443?x=1#My%20Node", 0) == "My Node"
    assert link_name("vless://uuid@example.com:443", 2) == "config-3"
    assert link_endpoint("vless://uuid@example.com:443?x=1#n") == ("example.com", 443)
    assert link_endpoint("trojan://pw@[2001:db8::1]:8443") == ("2001:db8::1", 8443)
    assert link_endpoint("garbage") is None


def test_bypass_state_roundtrip():
    state = BypassState(running=True, pid=123, selected_config="node", latency_ms=42.5,
                        tested=[{"name": "node", "ok": True}])
    restored = BypassState.from_dict(state.to_dict())
    assert restored == state
    assert BypassState.from_dict({"unknown": 1}).running is False


def test_detect_reports_port_conflict(config, monkeypatch):
    import lncc.helper.hiddify as module
    monkeypatch.setattr(module, "_port_open", lambda port, host="127.0.0.1", timeout=0.4: port == 17078)
    manager = HiddifyManager(config, which_fn=lambda name: None)
    info = manager.detect(use_cache=False)
    assert info["port_conflict"] is True
    assert info["conflict_ports"] == [17078]
    assert info["installed"] is False


def test_test_candidates_refuses_port_conflict(make_config, monkeypatch, tmp_path):
    import lncc.helper.hiddify as module
    monkeypatch.setattr(module, "_port_open", lambda port, host="127.0.0.1", timeout=0.4: port == 17078)
    config_file = tmp_path / "config.json"
    config_file.write_text("{}")
    config = make_config(hiddify={"config_path": str(config_file)})
    manager = HiddifyManager(config, which_fn=lambda name: "/usr/bin/HiddifyCli" if name == "HiddifyCli" else None)
    with pytest.raises(HiddifyError) as exc:
        manager.test_candidates()
    assert exc.value.code == "hiddify_port_conflict"


def test_cli_missing_errors(config):
    manager = HiddifyManager(config, which_fn=lambda name: None)
    with pytest.raises(HiddifyError) as exc:
        manager.start()
    assert exc.value.code == "hiddify_cli_missing"
