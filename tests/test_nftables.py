from __future__ import annotations

import pytest

from lncc.helper.nftables import (
    FirewallError,
    FirewallManager,
    FirewallSync,
    parse_nft_json,
)
from lncc.helper.runner import FakeRunner


def base_sync(**kwargs) -> FirewallSync:
    values = dict(ap_iface="ap0", upstream_iface="enp3s0", subnet="10.42.0.0/24",
                  gateway="10.42.0.1")
    values.update(kwargs)
    return FirewallSync(**values)


def test_normal_mode_script_has_nat_and_accept():
    script = FirewallManager(FakeRunner()).build_script(base_sync(
        blocked_macs=["aa:bb:cc:dd:ee:ff"], accounting_ips=["10.42.0.100"]))
    assert "table inet lncc" in script
    assert 'ether saddr aa:bb:cc:dd:ee:ff counter drop' in script
    assert "masquerade" in script
    assert 'iifname "ap0" accept' in script
    assert "lncc:up:10.42.0.100" in script
    assert 'udp dport 67 accept' in script


def test_bypass_mode_removes_nat_and_broad_accept():
    script = FirewallManager(FakeRunner()).build_script(base_sync(bypass_active=True))
    assert "masquerade" not in script
    assert 'iifname "ap0" accept' not in script
    assert "ct state established,related accept" in script


def test_allowlist_rule():
    script = FirewallManager(FakeRunner()).build_script(base_sync(
        allowlist_enabled=True, allowed_macs=["aa:bb:cc:dd:ee:01"]))
    assert 'iifname "ap0" ether saddr != { aa:bb:cc:dd:ee:01 } counter drop' in script
    assert "lncc:allowlist" in script
    assert "accept" not in [line.strip().split()[-1] for line in script.splitlines()
                           if "lncc:allowlist" in line]


def test_blocked_device_is_dropped_in_both_directions():
    script = FirewallManager(FakeRunner()).build_script(
        base_sync(blocked_macs=["aa:bb:cc:dd:ee:ff"]))
    assert 'iifname "ap0" ether saddr aa:bb:cc:dd:ee:ff counter drop' in script
    assert 'oifname "ap0" ether daddr aa:bb:cc:dd:ee:ff counter drop' in script


def test_injection_is_rejected():
    manager = FirewallManager(FakeRunner())
    with pytest.raises(FirewallError):
        manager.build_script(base_sync(ap_iface='ap0" ; flush ruleset; #'))
    with pytest.raises((FirewallError, ValueError)):
        manager.build_script(base_sync(blocked_macs=["aa:bb:cc:dd:ee:ff; drop"]))
    with pytest.raises(FirewallError):
        manager.build_script(base_sync(accounting_ips=["8.8.8.8"]))
    with pytest.raises(FirewallError):
        manager.build_script(base_sync(upstream_iface="ap0"))


def test_too_many_blocked():
    with pytest.raises(FirewallError):
        FirewallManager(FakeRunner()).build_script(
            base_sync(blocked_macs=[f"02:00:00:00:00:{i:02x}" for i in range(200)]))


def test_parse_nft_json_counters():
    doc = {"nftables": [
        {"metainfo": {}},
        {"rule": {"comment": "lncc:up:10.42.0.100",
                  "expr": [{"counter": {"packets": 10, "bytes": 1234}}]}},
        {"rule": {"comment": "lncc:down:10.42.0.100",
                  "expr": [{"counter": {"packets": 5, "bytes": 500}}]}},
        {"rule": {"comment": "something-else",
                  "expr": [{"counter": {"packets": 1, "bytes": 99}}]}},
        {"rule": {"expr": [{"counter": {"packets": 1, "bytes": 7}}]}},
    ]}
    import json
    counters = parse_nft_json(json.dumps(doc))
    assert counters == {"lncc:up:10.42.0.100": 1234, "lncc:down:10.42.0.100": 500}


def test_apply_uses_nft_stdin_only():
    runner = FakeRunner()
    FirewallManager(runner).apply(base_sync())
    nft_calls = [c for c in runner.calls if c["argv"][:2] == ["nft", "-f"]]
    assert len(nft_calls) == 1
    assert nft_calls[0]["argv"] == ["nft", "-f", "-"]
    assert "table inet lncc" in nft_calls[0]["input"]
