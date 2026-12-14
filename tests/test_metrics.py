from __future__ import annotations

from lncc.system.metrics import (
    RateTracker,
    SpeedHistory,
    format_bytes,
    format_duration,
    format_rate,
)


def test_rate_tracker():
    tracker = RateTracker()
    first = tracker.update({"eth0": (1000, 2000)}, ts=100.0)
    assert first["eth0"] == {"rx_bps": 0.0, "tx_bps": 0.0}
    second = tracker.update({"eth0": (3000, 6000)}, ts=102.0)
    assert second["eth0"]["rx_bps"] == 1000.0
    assert second["eth0"]["tx_bps"] == 2000.0


def test_rate_tracker_counter_reset():
    tracker = RateTracker()
    tracker.update({"eth0": (5000, 5000)}, ts=10.0)
    after_reset = tracker.update({"eth0": (100, 100)}, ts=12.0)
    assert after_reset["eth0"] == {"rx_bps": 0.0, "tx_bps": 0.0}


def test_formatting():
    assert format_bytes(0) == "0.0 B"
    assert format_bytes(1500) == "1.5 KB"
    assert format_rate(1500) == "1.5 KB/s"
    assert format_bytes(None) == "unavailable"
    assert format_duration(3661) == "1h 1m"
    assert format_duration(90061) == "1d 1h"
    assert format_duration(None) == "unavailable"


def test_speed_history_bounded():
    history = SpeedHistory(max_points=3)
    for i in range(5):
        history.add(i, i, i)
    assert len(history.series()) == 3
    history.clear()
    assert history.series() == []
