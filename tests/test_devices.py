from __future__ import annotations

from lncc.services import devices as devices_module
from lncc.services.devices import collect_live, dhcp_leases, parse_station_dump
from lncc.services.oui import OuiDatabase


def test_oui_database(oui_file):
    oui = OuiDatabase(oui_file)
    assert oui.describe("60:e3:27:00:00:01").startswith("TP-LINK")
    assert oui.describe("02:11:22:33:44:55") == "Randomized MAC"
    assert oui.describe("aa:bb:cc:dd:ee:ff") == "Randomized MAC"
    assert oui.describe("01:00:5e:00:00:01") == "Multicast"
    assert oui.describe("ac:bb:cc:dd:ee:ff") == "Unknown"
    assert oui.describe("garbage") == "Unknown"


def test_dhcp_leases_parse(tmp_path):
    lease = tmp_path / "dnsmasq.leases"
    lease.write_text(
        "9999999999 aa:bb:cc:dd:ee:01 10.42.0.101 phone *\n"
        "0 aa:bb:cc:dd:ee:02 10.42.0.102 laptop 01:aa\n"
        "bad-line\n"
    )
    rows = dhcp_leases([str(lease)])
    assert len(rows) == 2
    assert rows[0]["hostname"] == "phone"
    assert rows[1]["active"] is True       # expiry 0 means infinite
    assert rows[0]["mac"] == "aa:bb:cc:dd:ee:01"


def test_parse_station_dump():
    text = """Station 02:00:00:00:00:11 (on wlan0)
\tinactive time:\t120 ms
\tsignal:\t\t-54 [-54, -58] dBm
\trx bytes:\t1200
\ttx bytes:\t3400
\tconnected time:\t3600 seconds
\ttx bitrate:\t300.0 MBit/s
Station 02:00:00:00:00:12 (on wlan0)
\tsignal:\t-70 dBm
\trx bytes:\t10
\ttx bytes:\t20
"""
    stations = parse_station_dump(text)
    assert set(stations) == {"02:00:00:00:00:11", "02:00:00:00:00:12"}
    first = stations["02:00:00:00:00:11"]
    assert first["signal_dbm"] == -54
    assert first["connected_seconds"] == 3600
    assert first["rx_bytes"] == 1200
    assert first["link_speed"].startswith("300")


def test_collect_live_merges_sources(config, db, oui_file, monkeypatch):
    oui = OuiDatabase(oui_file)
    monkeypatch.setattr(devices_module, "neighbor_table", lambda: [{
        "mac": "60:e3:27:00:00:01", "ip": "192.168.1.1", "iface": "enp3s0",
        "state": "REACHABLE", "states": ["REACHABLE"], "family": "ipv4",
    }, {
        "mac": "de:ad:be:ef:00:01", "ip": "172.18.0.2", "iface": "br-test",
        "state": "STALE", "states": ["STALE"], "family": "ipv4",
    }])
    monkeypatch.setattr(devices_module, "iface_kind",
                        lambda name: "bridge" if name.startswith("br-") else "ethernet")
    db.upsert_device("60:e3:27:00:00:01", ip="192.168.1.1")
    db.update_device("60:e3:27:00:00:01", trusted=True, label="router")
    result = collect_live(db, oui, resolve_names=False, leases=[])
    assert len(result) == 1
    device = result[0]
    assert device["mac"] == "60:e3:27:00:00:01"
    assert device["vendor"].startswith("TP-LINK")
    assert device["trusted"] is True
    assert device["label"] == "router"
    assert device["online"] is True
    assert device["connection_type"] == "ethernet"
