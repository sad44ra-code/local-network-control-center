from __future__ import annotations

import time

from lncc.db import Database


def test_device_upsert_and_metadata(db: Database):
    mac = "aa:bb:cc:dd:ee:01"
    assert db.upsert_device(mac, ip="192.168.1.5", hostname="phone", vendor="Acme") is True
    assert db.upsert_device(mac, ip="192.168.1.6") is False
    row = db.get_device(mac)
    assert row["ip"] == "192.168.1.6"
    assert row["hostname"] == "phone"
    assert db.update_device(mac, trusted=True, notes="mine") is True
    row = db.get_device(mac)
    assert row["trusted"] == 1
    assert row["notes"] == "mine"
    assert db.list_devices()[0]["mac"] == mac


def test_traffic_aggregation(db: Database):
    now = int(time.time())
    bucket = now // 60 * 60
    db.add_traffic_minute("iface", "enp3s0", 100, 50, bucket=bucket)
    db.add_traffic_minute("iface", "enp3s0", 200, 25, bucket=bucket)
    db.add_traffic_minute("device", "aa:bb:cc:dd:ee:01", 500, 100, bucket=bucket)
    usage = db.usage_since(now - 3600, scope="iface")
    assert usage == {"rx_bytes": 300, "tx_bytes": 75}
    top = db.top_consumers(now - 3600)
    assert top[0]["mac"] == "aa:bb:cc:dd:ee:01"
    assert top[0]["total"] == 600
    series = db.timeseries("iface", "enp3s0", now - 3600, bucket_seconds=3600)
    assert series and series[0]["rx_bytes"] == 300


def test_rollup_and_prune(db: Database):
    old = int(time.time()) - 40 * 86400
    db.add_traffic_minute("iface", "enp3s0", 10, 20, bucket=old)
    cutoff = int(time.time()) - 30 * 86400
    db.rollup_daily(cutoff)
    db.prune(cutoff, "2000-01-01")
    conn = db.connection()
    assert conn.execute("SELECT COUNT(*) FROM traffic_minute WHERE bucket < ?", (cutoff,)).fetchone()[0] == 0
    assert conn.execute("SELECT SUM(rx_bytes) FROM traffic_daily").fetchone()[0] == 10


def test_alerts_and_dedupe(db: Database):
    alert_id = db.add_alert(kind="new_device", severity="warning", title="New", detail="d",
                            dedupe_key="new-device:aa")
    assert db.has_recent_alert("new-device:aa", 60)
    assert not db.has_recent_alert("other", 60)
    assert db.acknowledge_alert(alert_id)
    assert db.recent_alerts()[0]["acknowledged"] == 1
    assert not db.acknowledge_alert(99999)


def test_counter_state(db: Database):
    assert db.get_counter_state("x") is None
    db.set_counter_state("x", {"a": 1})
    assert db.get_counter_state("x") == {"a": 1}


def test_settings(db: Database):
    assert db.get_setting("k", "default") == "default"
    db.set_setting("k", "v")
    assert db.get_setting("k") == "v"
