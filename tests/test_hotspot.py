from __future__ import annotations

import stat

import pytest

from lncc.helper.hotspot import (
    HotspotError,
    HotspotManager,
    generate_password,
    qr_payload,
    validate_psk,
)
from lncc.helper.nftables import FirewallManager
from lncc.helper.runner import CommandResult, FakeRunner
from lncc.system.netinfo import ApCapability, Interface


def make_manager(config, *, interfaces=None, caps=None, which=None, runner=None):
    from pathlib import Path
    which_map = which or {}
    return HotspotManager(
        config, runner or FakeRunner(), FirewallManager(runner or FakeRunner()),
        state_dir=config.paths.state_path,
        runtime_dir=config.paths.state_path / "run",
        hotspot_dir=Path(config.paths.hotspot_dir),
        backup_dir=Path(config.paths.backup_dir),
        interfaces_fn=lambda: interfaces if interfaces is not None else [],
        ap_caps_fn=lambda: caps if caps is not None else [],
        which_fn=lambda name: which_map.get(name),
    )


WIFI = Interface(name="wlan0", kind="wifi", mac="02:00:00:00:00:01", operstate="up", mtu=1500, speed_mbps=None)


def test_generate_password_strength():
    for length in (8, 12, 20, 63):
        pwd = generate_password(length)
        assert len(pwd) == length
        assert any(c.islower() for c in pwd) and any(c.isupper() for c in pwd)
        assert any(c.isdigit() for c in pwd) and any(c in "!@#$%^&*()-_=+" for c in pwd)


def test_validate_psk():
    assert validate_psk("abcdefgh") == "abcdefgh"
    with pytest.raises(HotspotError):
        validate_psk("short")
    with pytest.raises(HotspotError):
        validate_psk("x" * 64)
    with pytest.raises(HotspotError):
        validate_psk("bad\u0000pass")


def test_qr_payload_escaping():
    payload = qr_payload("Cafe;Guest", "p:a;ss", "wpa2")
    assert payload == "WIFI:T:WPA;S:Cafe\\;Guest;P:p\\:a\\;ss;H:false;;"
    assert qr_payload("X", "password1", "wpa3").startswith("WIFI:T:SAE;")


def test_availability_without_wifi(config):
    manager = make_manager(config)
    status = manager.status()
    assert status["available"] is False
    assert status["availability_reason"] == "no_wireless_adapter"
    assert status["running"] is False
    with pytest.raises(HotspotError) as exc:
        manager.detect_ap_interface()
    assert exc.value.code == "no_wireless_adapter"


def test_availability_cannot_verify_without_iw(config):
    manager = make_manager(config, interfaces=[WIFI], caps=[])
    assert manager.availability()["reason"] == "cannot_verify_ap"


def test_availability_ap_not_supported_with_iw(config):
    manager = make_manager(config, interfaces=[WIFI], caps=[], which={"iw": "/usr/bin/iw"})
    result = manager.availability()
    assert result["reason"] == "ap_not_supported"
    assert result["wifi_interfaces"] == ["wlan0"]


def test_detect_ap_not_supported(config):
    manager = make_manager(config, interfaces=[WIFI],
                           caps=[ApCapability(phy="phy0", interface="wlan0", supports_ap=False,
                                              supports_ap_sta=False)],
                           which={"iw": "/usr/bin/iw"})
    with pytest.raises(HotspotError) as exc:
        manager.detect_ap_interface()
    assert exc.value.code == "ap_not_supported"


def test_detect_requires_iw_to_verify(config):
    manager = make_manager(config, interfaces=[WIFI], caps=[])
    with pytest.raises(HotspotError) as exc:
        manager.detect_ap_interface()
    assert exc.value.code == "cannot_verify_ap"


def test_detect_prefers_ap_capable(config):
    manager = make_manager(config, interfaces=[WIFI],
                           caps=[ApCapability(phy="phy0", interface="wlan0", supports_ap=True,
                                              supports_ap_sta=True)],
                           which={"iw": "/usr/bin/iw"})
    assert manager.detect_ap_interface() == "wlan0"


def test_single_adapter_ap_sta_is_refused(config):
    manager = make_manager(config, interfaces=[WIFI],
                           caps=[ApCapability(phy="phy0", interface="wlan0", supports_ap=True,
                                              supports_ap_sta=False)],
                           which={"iw": "/usr/bin/iw"})
    # Upstream is Wi-Fi on the same phy -> must refuse.
    import lncc.helper.hotspot as hotspot_module
    old = hotspot_module.netinfo.default_route_interfaces
    old_kind = hotspot_module.netinfo.iface_kind
    hotspot_module.netinfo.default_route_interfaces = lambda include_ipv6=False: ["wlan0"]
    hotspot_module.netinfo.iface_kind = lambda name: "wifi"
    try:
        with pytest.raises(HotspotError) as exc:
            manager._check_simultaneous("wlan0", "wlan0")
        assert exc.value.code == "single_adapter_no_ap_sta"
    finally:
        hotspot_module.netinfo.default_route_interfaces = old
        hotspot_module.netinfo.iface_kind = old_kind


def test_status_does_not_generate_password(config):
    manager = make_manager(config, interfaces=[WIFI],
                           caps=[ApCapability("phy0", "wlan0", True, True)],
                           which={"iw": "/usr/bin/iw"})
    status = manager.status()
    assert status["password_set"] is False
    assert not (manager.hotspot_dir / "psk").exists()


def test_set_password_persists_securely(config):
    manager = make_manager(config, interfaces=[WIFI],
                           caps=[ApCapability("phy0", "wlan0", True, True)],
                           which={"iw": "/usr/bin/iw"})
    result = manager.set_password(length=24)
    password = result["password"]
    assert len(password) == 24
    stored = (manager.hotspot_dir / "psk").read_text().strip()
    assert stored == password
    mode = stat.S_IMODE((manager.hotspot_dir / "psk").stat().st_mode)
    assert mode == 0o600
    assert manager.public_config()["password_set"] is True
    assert "password" not in manager.public_config()


def test_hostapd_config_wpa3(config):
    manager = make_manager(config)
    text = manager._hostapd_config("wlan0", {"ssid": "Test", "security": "wpa3",
                                            "channel": 36, "hidden": False}, "secretpass123")
    assert "hw_mode=a" in text
    assert "wpa_key_mgmt=SAE" in text
    assert "ieee80211w=2" in text
    assert "sae_password=secretpass123" in text


def test_dnsmasq_config_real_ranges(config):
    manager = make_manager(config)
    text = manager._dnsmasq_config("wlan0")
    assert "dhcp-range=10.42.0.100,10.42.0.200,255.255.255.0" in text
    assert "dhcp-option=3,10.42.0.1" in text
    assert "interface=wlan0" in text


def test_manual_hold_toggle(config, tmp_path):
    manager = make_manager(config)
    manager.manual_hold = tmp_path / "hold"
    assert manager._manual_hold(True) is True
    assert manager.manual_hold.exists()
    manager._manual_hold(False)
    assert not manager.manual_hold.exists()


def test_nm_set_password_updates_profile(config, monkeypatch, tmp_path):
    runner = FakeRunner()
    manager = make_manager(config, which={"nmcli": "/usr/bin/nmcli"}, runner=runner)
    manager.manual_hold = tmp_path / "hold"
    monkeypatch.setattr(manager, "_nm_ap_profile", lambda: "Hotspot")
    monkeypatch.setattr(manager, "detect_nm_wifi", lambda: {
        "mode": "AP", "connection": "Hotspot", "interface": "wlan0",
        "ssid": "Test", "security": "wpa2", "channel": 1,
    })
    monkeypatch.setattr(manager, "_nm_psk", lambda conn: "newpassword123")
    monkeypatch.setattr(manager, "_backup_nm_profile", lambda profile: None)
    result = manager.nm_set_password("newpassword123")
    assert result["password"] == "newpassword123"
    assert result["external"] is True
    argv = [c["argv"] for c in runner.calls]
    assert ["nmcli", "connection", "modify", "Hotspot",
            "802-11-wireless-security.psk", "newpassword123"] in argv
    assert ["nmcli", "connection", "down", "Hotspot"] in argv


def test_nm_stop_sets_manual_hold(config, monkeypatch, tmp_path):
    manager = make_manager(config, which={"nmcli": "/usr/bin/nmcli"})
    manager.manual_hold = tmp_path / "hold"
    monkeypatch.setattr(manager, "_nm_ap_profile", lambda: "Hotspot")
    monkeypatch.setattr(manager, "detect_nm_wifi", lambda: {
        "mode": "AP", "connection": "Hotspot", "interface": "wlan0",
        "ssid": "Test", "security": "wpa2", "channel": 1,
    })
    monkeypatch.setattr(manager, "_nm_psk", lambda conn: "x" * 12)
    manager.nm_stop()
    assert manager.manual_hold.exists()


def _cmd(argv, stdout=""):
    return CommandResult(list(argv), 0, stdout, "")


AP_INFO = "Interface wlp0s20u1\n\ttype AP\n\tssid Svdra-Hotspot\n\tchannel 1 (2412 MHz)\n"
CLIENT_INFO = "Interface wlp0s20u1\n\ttype managed\n\tssid Svdra\n\tchannel 1 (2412 MHz)\n"


def test_status_detects_external_nm_hotspot(config):
    runner = FakeRunner({
        ("nmcli", "-t", "-f", "DEVICE,TYPE,CONNECTION", "device", "status"):
            _cmd([], "wlp0s20u1:wifi:Svdra-Hotspot\n"),
        ("iw", "dev", "wlp0s20u1", "info"): _cmd([], AP_INFO),
        ("iw", "dev", "wlp0s20u1", "station", "dump"):
            _cmd([], "Station 02:00:00:00:00:11 (on wlp0s20u1)\nStation 02:00:00:00:00:12 (on wlp0s20u1)\n"),
        ("nmcli", "-g", "802-11-wireless-security.key-mgmt", "connection", "show", "Svdra-Hotspot"):
            _cmd([], "wpa-psk\n"),
        ("nmcli", "-g", "802-11-wireless.mode", "connection", "show", "Svdra-Hotspot"):
            _cmd([], "ap\n"),
        ("nmcli", "-s", "-g", "802-11-wireless-security.psk", "connection", "show", "Svdra-Hotspot"):
            _cmd([], "testpassword123\n"),
    })
    manager = make_manager(config, interfaces=[WIFI],
                           caps=[ApCapability("phy0", "wlan0", True, True)],
                           which={"iw": "/usr/bin/iw", "nmcli": "/usr/bin/nmcli"},
                           runner=runner)
    status = manager.status()
    assert status["external"] is True
    assert status["running"] is True
    assert status["managed_by"] == "NetworkManager"
    assert status["ssid"] == "Svdra-Hotspot"
    assert status["clients"] == 2
    assert status["security"] == "wpa2"
    assert status["nm_mode"] == "AP"
    assert status["password_set"] is None
    qr = manager.qr_payload()
    assert qr["external"] is True
    assert qr["ssid"] == "Svdra-Hotspot"
    assert qr["payload"] == "WIFI:T:WPA;S:Svdra-Hotspot;P:testpassword123;H:false;;"


def test_status_detects_nm_client_mode(config):
    runner = FakeRunner({
        ("nmcli", "-t", "-f", "DEVICE,TYPE,CONNECTION", "device", "status"):
            _cmd([], "wlp0s20u1:wifi:Svdra\n"),
        ("iw", "dev", "wlp0s20u1", "info"): _cmd([], CLIENT_INFO),
        ("nmcli", "-g", "802-11-wireless.mode", "connection", "show", "Svdra"):
            _cmd([], "infrastructure\n"),
    })
    manager = make_manager(config, interfaces=[WIFI],
                           caps=[ApCapability("phy0", "wlan0", True, True)],
                           which={"iw": "/usr/bin/iw", "nmcli": "/usr/bin/nmcli"},
                           runner=runner)
    status = manager.status()
    assert status["external"] is False
    assert status["running"] is False
    assert status["nm_mode"] == "client"
    assert status["nm_connection"] == "Svdra"


def test_pending_ap_is_not_reported_as_client(config):
    runner = FakeRunner({
        ("nmcli", "-t", "-f", "DEVICE,TYPE,CONNECTION", "device", "status"):
            _cmd([], "wlp0s20u1:wifi:NewHotspot\n"),
        ("iw", "dev", "wlp0s20u1", "info"): _cmd([], "Interface wlp0s20u1\n\ttype managed\n"),
        ("nmcli", "-g", "802-11-wireless.mode", "connection", "show", "NewHotspot"):
            _cmd([], "ap\n"),
    })
    manager = make_manager(config, interfaces=[WIFI],
                           caps=[ApCapability("phy0", "wlan0", True, True)],
                           which={"iw": "/usr/bin/iw", "nmcli": "/usr/bin/nmcli"},
                           runner=runner)
    status = manager.status()
    assert status["nm_mode"] == "AP"
    assert status["external"] is True


def test_start_refuses_when_nm_client_active(config):
    runner = FakeRunner({
        ("nmcli", "-t", "-f", "DEVICE,TYPE,CONNECTION", "device", "status"):
            _cmd([], "wlp0s20u1:wifi:Svdra\n"),
        ("iw", "dev", "wlp0s20u1", "info"): _cmd([], CLIENT_INFO),
    })
    manager = make_manager(config, interfaces=[WIFI],
                           caps=[ApCapability("phy0", "wlan0", True, True)],
                           which={"iw": "/usr/bin/iw", "nmcli": "/usr/bin/nmcli"},
                           runner=runner)
    with pytest.raises(HotspotError) as exc:
        manager.start()
    assert exc.value.code == "nm_client_active"


class PidWritingRunner(FakeRunner):
    """Pretends hostapd/dnsmasq started by writing live PID files."""

    def __init__(self):
        super().__init__()
        self.dnsmasq_pidfile = None

    def run(self, argv, **kwargs):
        result = super().run(argv, **kwargs)
        argv = list(argv)
        if argv and argv[0] == "hostapd":
            pidfile = argv[argv.index("-P") + 1]
            __import__("pathlib").Path(pidfile).write_text(str(__import__("os").getpid()))
        if argv and argv[0] == "dnsmasq" and self.dnsmasq_pidfile:
            __import__("pathlib").Path(self.dnsmasq_pidfile).write_text(str(__import__("os").getpid()))
        if argv[:2] == ["nmcli", "-t"]:
            from lncc.helper.runner import CommandResult
            return CommandResult(argv, 0, "wlan0:wifi:disconnected:\n", "")
        return result


def test_vpn_watchdog_falls_back_and_recovers(config, monkeypatch, tmp_path):
    manager = make_manager(config)
    manager.VPN_STATE_FILE = tmp_path / "vpn-watchdog.json"
    manager.ROUTE_MODE_FILE = tmp_path / "hotspot-route-mode"
    manager.ROUTE_MODE_FILE.write_text("vpn\n")
    monkeypatch.setattr(manager, "_proxy_mark", lambda: "0x2023")
    monkeypatch.setattr(manager, "detect_nm_wifi", lambda: {
        "mode": "AP", "connection": "Hotspot", "interface": "wlan0",
        "ssid": "Test", "security": "wpa2", "channel": 1,
    })

    # Two consecutive failures -> direct fallback.
    first = manager._vpn_watchdog(probe=False)
    assert first["action"] == "none"
    second = manager._vpn_watchdog(probe=False)
    assert second["action"] == "fallback_direct"
    assert manager.ROUTE_MODE_FILE.read_text().strip() == "direct"
    state = manager._read_json(manager.VPN_STATE_FILE)
    assert state["auto_fallback"] is True

    # Three healthy probes -> restore VPN.
    assert manager._vpn_watchdog(probe=True)["action"] == "none"
    assert manager._vpn_watchdog(probe=True)["action"] == "none"
    third = manager._vpn_watchdog(probe=True)
    assert third["action"] == "restored_vpn"
    assert manager.ROUTE_MODE_FILE.read_text().strip() == "vpn"
    assert manager._read_json(manager.VPN_STATE_FILE)["auto_fallback"] is False


def test_vpn_watchdog_never_overrides_manual_direct(config, monkeypatch, tmp_path):
    manager = make_manager(config)
    manager.VPN_STATE_FILE = tmp_path / "vpn-watchdog.json"
    manager.ROUTE_MODE_FILE = tmp_path / "hotspot-route-mode"
    manager.ROUTE_MODE_FILE.write_text("direct\n")
    monkeypatch.setattr(manager, "_proxy_mark", lambda: "0x2023")
    monkeypatch.setattr(manager, "detect_nm_wifi", lambda: {
        "mode": "AP", "connection": "Hotspot", "interface": "wlan0",
        "ssid": "Test", "security": "wpa2", "channel": 1,
    })
    for _ in range(5):
        manager._vpn_watchdog(probe=True)
    assert manager.ROUTE_MODE_FILE.read_text().strip() == "direct"


def test_vpn_probe_real_command_construction(config):
    from lncc.helper.runner import CommandResult
    runner = FakeRunner({
        ("ip", "rule"): CommandResult([], 0,
            "9000: from all fwmark 0x2024/0x2027 goto 9002\n"
            "9001: from all fwmark 0x2023/0x2027 lookup 2022\n", ""),
        ("ip", "route", "show", "table", "2022"): CommandResult([], 0,
            "default via 172.19.0.2 dev tun0\n", ""),
    })
    manager = make_manager(config, runner=runner)
    assert manager._proxy_mark() == "0x2023"


def test_hotspot_lifecycle_with_fakes(config):
    runner = PidWritingRunner()
    manager = HotspotManager(
        config, runner, FirewallManager(runner),
        state_dir=config.paths.state_path,
        runtime_dir=config.paths.state_path / "run",
        hotspot_dir=__import__("pathlib").Path(config.paths.hotspot_dir),
        backup_dir=__import__("pathlib").Path(config.paths.backup_dir),
        interfaces_fn=lambda: [WIFI],
        ap_caps_fn=lambda: [ApCapability("phy0", "wlan0", True, True)],
        which_fn=lambda name: f"/usr/bin/{name}" if name in ("hostapd", "dnsmasq", "iw", "nmcli", "rfkill") else None,
    )
    runner.dnsmasq_pidfile = manager.dnsmasq_pidfile
    result = manager.start()
    assert result["running"] is True
    assert result["interface"] == "wlan0"
    assert manager.hostapd_conf.exists()
    assert manager.dnsmasq_conf.exists()
    assert (manager.hostapd_conf.stat().st_mode & 0o777) == 0o600
    assert manager.load_state().running is True
    assert manager._settings()["desired_running"] is True
    nft_calls = [c for c in runner.calls if c["argv"][:2] == ["nft", "-f"]]
    assert nft_calls and "table inet lncc" in nft_calls[-1]["input"]
    stopped = manager.stop()
    assert stopped["running"] is False
    assert manager.load_state().running is False
    assert manager._settings()["desired_running"] is False
    commands = [c["argv"] for c in runner.calls]
    assert any(argv[:2] == ["nft", "delete"] for argv in commands)
    assert any(argv[:4] == ["nmcli", "device", "set", "wlan0"] and argv[-1] == "yes" for argv in commands)
