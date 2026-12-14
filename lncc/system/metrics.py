"""Rate computation and display helpers."""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from typing import Any


def format_bytes(value: float | None) -> str:
    if value is None:
        return "unavailable"
    value = float(value)
    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    idx = 0
    while value >= 1000 and idx < len(units) - 1:
        value /= 1000.0
        idx += 1
    return f"{value:.1f} {units[idx]}"


def format_rate(bytes_per_second: float | None) -> str:
    if bytes_per_second is None:
        return "unavailable"
    return format_bytes(bytes_per_second) + "/s"


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return "unavailable"
    seconds = max(0, int(seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


@dataclass
class _Sample:
    ts: float
    rx: int
    tx: int


class RateTracker:
    """Computes real byte/second rates from monotonic interface counters.

    Counters that decrease (interface reset or wrap) are treated as a reset and
    the first sample after the reset produces no rate instead of a bogus spike.
    """

    def __init__(self) -> None:
        self._last: dict[str, _Sample] = {}
        self.rates: dict[str, dict[str, float]] = {}

    def update(self, counters: dict[str, tuple[int, int]], ts: float | None = None) -> dict[str, dict[str, float]]:
        ts = ts if ts is not None else time.monotonic()
        out: dict[str, dict[str, float]] = {}
        for key, (rx, tx) in counters.items():
            prev = self._last.get(key)
            if prev is not None and ts > prev.ts:
                dt = ts - prev.ts
                drx = rx - prev.rx
                dtx = tx - prev.tx
                if drx >= 0 and dtx >= 0:
                    out[key] = {"rx_bps": drx / dt, "tx_bps": dtx / dt}
                else:
                    out[key] = {"rx_bps": 0.0, "tx_bps": 0.0}
            else:
                out[key] = {"rx_bps": 0.0, "tx_bps": 0.0}
            self._last[key] = _Sample(ts=ts, rx=rx, tx=tx)
        self.rates = out
        return out


class SpeedHistory:
    """Fixed-size ring buffer of live speed samples for charts."""

    def __init__(self, max_points: int = 120):
        self.max_points = max_points
        self._points: deque[dict[str, Any]] = deque(maxlen=max_points)

    def add(self, ts: float, rx_bps: float, tx_bps: float) -> None:
        self._points.append({"ts": ts, "rx_bps": rx_bps, "tx_bps": tx_bps})

    def series(self) -> list[dict[str, Any]]:
        return list(self._points)

    def clear(self) -> None:
        self._points.clear()
