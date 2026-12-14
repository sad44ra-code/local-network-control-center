from __future__ import annotations

import json

import pytest

from lncc.config import Config, ConfigError, is_valid_mac, normalize_mac


def test_defaults_and_mac_validation(config: Config):
    assert config.server.bind == "127.0.0.1"
    assert config.hotspot.subnet == "10.42.0.0/24"
    assert is_valid_mac("AA:bb:01:02:03:04")
    assert not is_valid_mac("aa:bb:01:02:03")
    assert normalize_mac("AA-BB-01-02-03-04") == "aa:bb:01:02:03:04"
    with pytest.raises(ValueError):
        normalize_mac("not-a-mac")


def test_non_loopback_requires_password(make_config):
    with pytest.raises(ConfigError, match="admin_password_hash"):
        make_config(server={"bind": "0.0.0.0"})


def test_non_loopback_with_password_is_allowed(make_config):
    cfg = make_config(server={"bind": "0.0.0.0", "admin_password_hash": "scrypt$x"})
    assert cfg.server.bind == "0.0.0.0"
    assert not cfg.server.loopback_only


def test_invalid_hotspot_subnet(make_config):
    with pytest.raises(ConfigError):
        make_config(hotspot={"subnet": "10.42.0.0/24", "gateway": "192.168.1.1"})


def test_gateway_not_in_dhcp_range(make_config):
    with pytest.raises(ConfigError, match="DHCP range"):
        make_config(hotspot={"dhcp_start": "10.42.0.1", "dhcp_end": "10.42.0.50"})


def test_redacted_hides_secrets(make_config):
    cfg = make_config(hotspot={"password": "SuperSecret123!"},
                      hiddify={"subscription_url": "https://secret.example/sub"})
    data = json.dumps(cfg.redacted())
    assert "SuperSecret123!" not in data
    assert "secret.example" not in data
    assert cfg.redacted()["hiddify"]["subscription_configured"] is True


def test_missing_config_file_raises(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        Config.load(tmp_path / "missing.toml")
