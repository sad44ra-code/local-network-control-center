"""SQLite persistence for LNCC.

All historical data (devices, minute traffic aggregates, alerts, audit events)
lives here.  The database never stores packet payloads, credentials, cookies or
other intercepted content - only counters and metadata.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    mac             TEXT PRIMARY KEY,
    ip              TEXT,
    hostname        TEXT,
    vendor          TEXT,
    connection_type TEXT,
    label           TEXT NOT NULL DEFAULT '',
    notes           TEXT NOT NULL DEFAULT '',
    trusted         INTEGER NOT NULL DEFAULT 0,
    blocked         INTEGER NOT NULL DEFAULT 0,
    allowed         INTEGER NOT NULL DEFAULT 0,
    first_seen      INTEGER NOT NULL,
    last_seen       INTEGER NOT NULL,
    last_signal     INTEGER,
    last_link_speed INTEGER,
    updated_at      INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_devices_last_seen ON devices(last_seen);

CREATE TABLE IF NOT EXISTS device_sessions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    mac             TEXT NOT NULL,
    ip              TEXT,
    started_at      INTEGER NOT NULL,
    ended_at        INTEGER,
    rx_bytes        INTEGER NOT NULL DEFAULT 0,
    tx_bytes        INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sessions_mac ON device_sessions(mac, started_at);

CREATE TABLE IF NOT EXISTS traffic_minute (
    bucket          INTEGER NOT NULL,
    scope           TEXT NOT NULL,       -- 'iface' | 'device'
    key             TEXT NOT NULL,       -- interface name or MAC address
    rx_bytes        INTEGER NOT NULL DEFAULT 0,
    tx_bytes        INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (bucket, scope, key)
);
CREATE INDEX IF NOT EXISTS idx_traffic_scope ON traffic_minute(scope, key, bucket);

CREATE TABLE IF NOT EXISTS traffic_daily (
    day             TEXT NOT NULL,       -- YYYY-MM-DD (UTC)
    scope           TEXT NOT NULL,
    key             TEXT NOT NULL,
    rx_bytes        INTEGER NOT NULL DEFAULT 0,
    tx_bytes        INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, scope, key)
);

CREATE TABLE IF NOT EXISTS alerts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              INTEGER NOT NULL,
    kind            TEXT NOT NULL,
    severity        TEXT NOT NULL,       -- info | warning | critical
    mac             TEXT,
    title           TEXT NOT NULL,
    detail          TEXT NOT NULL,
    metric          TEXT,
    value           REAL,
    threshold       REAL,
    dedupe_key      TEXT,
    acknowledged    INTEGER NOT NULL DEFAULT 0,
    acknowledged_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_alerts_ts ON alerts(ts);
CREATE INDEX IF NOT EXISTS idx_alerts_dedupe ON alerts(dedupe_key, ts);

CREATE TABLE IF NOT EXISTS events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              INTEGER NOT NULL,
    kind            TEXT NOT NULL,
    actor           TEXT,
    detail          TEXT NOT NULL,
    meta_json       TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);

CREATE TABLE IF NOT EXISTS counter_state (
    key             TEXT PRIMARY KEY,
    value_json      TEXT NOT NULL,
    updated_at      INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key             TEXT PRIMARY KEY,
    value           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS network_events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              INTEGER NOT NULL,
    kind            TEXT NOT NULL,
    detail          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_network_events_ts ON network_events(ts);
"""


def utc_now() -> int:
    return int(time.time())


def iso(ts: int | None = None) -> str:
    return datetime.fromtimestamp(ts if ts is not None else time.time(), tz=UTC).isoformat()


def utc_day(ts: int | None = None) -> str:
    return datetime.fromtimestamp(ts if ts is not None else time.time(), tz=UTC).strftime("%Y-%m-%d")


def local_day_start(ts: int | None = None) -> int:
    """Start of the current local day (the user's clock, not UTC)."""
    dt = datetime.fromtimestamp(ts if ts is not None else time.time()).astimezone()
    return int(dt.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


class Database:
    """Small thread-local SQLite wrapper (WAL mode)."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._local = threading.local()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    def connection(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._connect()
            self._local.conn = conn
        return conn

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        conn = self.connection()
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except Exception:
            conn.execute("ROLLBACK")
            raise
        else:
            conn.execute("COMMIT")

    def init_schema(self) -> None:
        conn = self.connection()
        conn.executescript(_SCHEMA)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version < SCHEMA_VERSION:
            conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    # -------------------------------------------------------------- devices
    def upsert_device(self, mac: str, *, ip: str | None = None, hostname: str | None = None,
                      vendor: str | None = None, connection_type: str | None = None,
                      signal: int | None = None, link_speed: int | None = None) -> bool:
        """Insert or refresh a device. Returns True if it was newly discovered."""
        now = utc_now()
        with self.tx() as conn:
            row = conn.execute("SELECT mac FROM devices WHERE mac=?", (mac,)).fetchone()
            if row is None:
                conn.execute(
                    """INSERT INTO devices (mac, ip, hostname, vendor, connection_type,
                                            first_seen, last_seen, last_signal, last_link_speed, updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (mac, ip, hostname, vendor, connection_type, now, now, signal, link_speed, now),
                )
                return True
            conn.execute(
                """UPDATE devices SET ip=COALESCE(?, ip),
                       hostname=COALESCE(?, hostname),
                       vendor=CASE WHEN ? IS NOT NULL AND ? != '' THEN ? ELSE vendor END,
                       connection_type=COALESCE(?, connection_type),
                       last_seen=?, last_signal=COALESCE(?, last_signal),
                       last_link_speed=COALESCE(?, last_link_speed), updated_at=?
                   WHERE mac=?""",
                (ip, hostname, vendor, vendor, vendor, connection_type, now,
                 signal, link_speed, now, mac),
            )
            return False

    def get_device(self, mac: str) -> dict[str, Any] | None:
        row = self.connection().execute("SELECT * FROM devices WHERE mac=?", (mac,)).fetchone()
        return dict(row) if row else None

    def list_devices(self) -> list[dict[str, Any]]:
        rows = self.connection().execute("SELECT * FROM devices ORDER BY last_seen DESC").fetchall()
        return [dict(r) for r in rows]

    def update_device(self, mac: str, **fields: Any) -> bool:
        allowed = {"label", "notes", "trusted", "blocked", "allowed", "hostname"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return False
        for key in ("trusted", "blocked", "allowed"):
            if key in updates:
                updates[key] = 1 if updates[key] else 0
        updates["updated_at"] = utc_now()
        assignments = ", ".join(f"{k}=?" for k in updates)
        values = list(updates.values()) + [mac]
        with self.tx() as conn:
            cur = conn.execute(f"UPDATE devices SET {assignments} WHERE mac=?", values)
            return cur.rowcount > 0

    def delete_device(self, mac: str) -> bool:
        with self.tx() as conn:
            cur = conn.execute("DELETE FROM devices WHERE mac=?", (mac,))
            conn.execute("DELETE FROM device_sessions WHERE mac=?", (mac,))
            return cur.rowcount > 0

    # -------------------------------------------------------------- traffic
    def add_traffic_minute(self, scope: str, key: str, rx: int, tx: int,
                           bucket: int | None = None) -> None:
        if rx <= 0 and tx <= 0:
            return
        b = bucket if bucket is not None else utc_now() // 60 * 60
        with self.tx() as conn:
            conn.execute(
                """INSERT INTO traffic_minute (bucket, scope, key, rx_bytes, tx_bytes)
                   VALUES (?,?,?,?,?)
                   ON CONFLICT(bucket, scope, key) DO UPDATE SET
                       rx_bytes = rx_bytes + excluded.rx_bytes,
                       tx_bytes = tx_bytes + excluded.tx_bytes""",
                (b, scope, key, int(rx), int(tx)),
            )

    def usage_since(self, since_ts: int, scope: str | None = None) -> dict[str, int]:
        sql = "SELECT COALESCE(SUM(rx_bytes),0) rx, COALESCE(SUM(tx_bytes),0) tx FROM traffic_minute WHERE bucket >= ?"
        params: list[Any] = [since_ts]
        if scope:
            sql += " AND scope=?"
            params.append(scope)
        rx, tx = self.connection().execute(sql, params).fetchone()
        # Include rolled-up daily data older than raw retention.
        sql2 = "SELECT COALESCE(SUM(rx_bytes),0), COALESCE(SUM(tx_bytes),0) FROM traffic_daily WHERE day >= date(?, 'unixepoch')"
        params2: list[Any] = [since_ts]
        if scope:
            sql2 += " AND scope=?"
            params2.append(scope)
        drx, dtx = self.connection().execute(sql2, params2).fetchone()
        return {"rx_bytes": int(rx) + int(drx), "tx_bytes": int(tx) + int(dtx)}

    def top_consumers(self, since_ts: int, limit: int = 10) -> list[dict[str, Any]]:
        rows = self.connection().execute(
            """SELECT key AS mac, SUM(rx_bytes) rx_bytes, SUM(tx_bytes) tx_bytes,
                      SUM(rx_bytes + tx_bytes) total
               FROM traffic_minute WHERE scope='device' AND bucket >= ?
               GROUP BY key ORDER BY total DESC LIMIT ?""",
            (since_ts, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def timeseries(self, scope: str, key: str | None, since_ts: int,
                   bucket_seconds: int = 3600) -> list[dict[str, Any]]:
        bucket_seconds = max(60, int(bucket_seconds))
        params: list[Any] = [bucket_seconds, since_ts]
        key_clause = ""
        if key:
            key_clause = " AND key=?"
            params.append(key)
        rows = self.connection().execute(
            f"""SELECT (bucket / ?) * ? AS bucket,
                       SUM(rx_bytes) rx_bytes, SUM(tx_bytes) tx_bytes
                FROM traffic_minute
                WHERE scope=? AND bucket >= ?{key_clause}
                GROUP BY bucket ORDER BY bucket""",
            [bucket_seconds, bucket_seconds, scope, *params[1:]],
        ).fetchall()
        return [dict(r) for r in rows]

    def rollup_daily(self, before_ts: int) -> None:
        day_rows = self.connection().execute(
            """SELECT date(bucket, 'unixepoch') day, scope, key,
                      SUM(rx_bytes) rx, SUM(tx_bytes) tx
               FROM traffic_minute WHERE bucket < ?
               GROUP BY day, scope, key""",
            (before_ts,),
        ).fetchall()
        if not day_rows:
            return
        with self.tx() as conn:
            for r in day_rows:
                conn.execute(
                    """INSERT INTO traffic_daily (day, scope, key, rx_bytes, tx_bytes)
                       VALUES (?,?,?,?,?)
                       ON CONFLICT(day, scope, key) DO UPDATE SET
                         rx_bytes=excluded.rx_bytes, tx_bytes=excluded.tx_bytes""",
                    (r["day"], r["scope"], r["key"], r["rx"], r["tx"]),
                )

    def prune(self, raw_cutoff_ts: int, daily_cutoff_day: str) -> None:
        with self.tx() as conn:
            conn.execute("DELETE FROM traffic_minute WHERE bucket < ?", (raw_cutoff_ts,))
            conn.execute("DELETE FROM traffic_daily WHERE day < ?", (daily_cutoff_day,))
            conn.execute("DELETE FROM alerts WHERE ts < ? AND acknowledged=1",
                         (raw_cutoff_ts,))
            conn.execute("DELETE FROM events WHERE ts < ?", (raw_cutoff_ts,))

    # --------------------------------------------------------------- alerts
    def add_alert(self, *, kind: str, severity: str, title: str, detail: str,
                  mac: str | None = None, metric: str | None = None,
                  value: float | None = None, threshold: float | None = None,
                  dedupe_key: str | None = None) -> int:
        with self.tx() as conn:
            cur = conn.execute(
                """INSERT INTO alerts (ts, kind, severity, mac, title, detail, metric,
                                       value, threshold, dedupe_key)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (utc_now(), kind, severity, mac, title, detail, metric, value, threshold, dedupe_key),
            )
            return int(cur.lastrowid)

    def recent_alerts(self, limit: int = 50, include_acknowledged: bool = True) -> list[dict[str, Any]]:
        sql = "SELECT * FROM alerts"
        if not include_acknowledged:
            sql += " WHERE acknowledged=0"
        sql += " ORDER BY ts DESC LIMIT ?"
        return [dict(r) for r in self.connection().execute(sql, (limit,)).fetchall()]

    def has_recent_alert(self, dedupe_key: str, within_seconds: int) -> bool:
        row = self.connection().execute(
            "SELECT 1 FROM alerts WHERE dedupe_key=? AND ts >= ? LIMIT 1",
            (dedupe_key, utc_now() - within_seconds),
        ).fetchone()
        return row is not None

    def acknowledge_alert(self, alert_id: int) -> bool:
        with self.tx() as conn:
            cur = conn.execute("UPDATE alerts SET acknowledged=1, acknowledged_at=? WHERE id=?",
                               (utc_now(), alert_id))
            return cur.rowcount > 0

    # --------------------------------------------------------------- events
    def add_event(self, kind: str, detail: str, actor: str | None = None,
                  meta: dict[str, Any] | None = None) -> None:
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO events (ts, kind, actor, detail, meta_json) VALUES (?,?,?,?,?)",
                (utc_now(), kind, actor, detail, json.dumps(meta, ensure_ascii=False) if meta else None),
            )

    def recent_events(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.connection().execute(
            "SELECT * FROM events ORDER BY ts DESC LIMIT ?", (limit,)
        ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            if item.get("meta_json"):
                try:
                    item["meta"] = json.loads(item.pop("meta_json"))
                except json.JSONDecodeError:
                    item["meta"] = None
            out.append(item)
        return out

    def add_network_event(self, kind: str, detail: str) -> None:
        with self.tx() as conn:
            conn.execute("INSERT INTO network_events (ts, kind, detail) VALUES (?,?,?)",
                         (utc_now(), kind, detail))

    def recent_network_events(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self.connection().execute(
            "SELECT * FROM network_events ORDER BY ts DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

    # -------------------------------------------------------- counter state
    def get_counter_state(self, key: str) -> dict[str, Any] | None:
        row = self.connection().execute(
            "SELECT value_json FROM counter_state WHERE key=?", (key,)
        ).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row["value_json"])
        except json.JSONDecodeError:
            return None

    def set_counter_state(self, key: str, value: dict[str, Any]) -> None:
        with self.tx() as conn:
            conn.execute(
                """INSERT INTO counter_state (key, value_json, updated_at) VALUES (?,?,?)
                   ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,
                                                 updated_at=excluded.updated_at""",
                (key, json.dumps(value), utc_now()),
            )

    # ------------------------------------------------------------- settings
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self.connection().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    def stats(self) -> dict[str, Any]:
        conn = self.connection()
        return {
            "devices": conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0],
            "alerts": conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0],
            "size_bytes": self.path.stat().st_size if self.path.exists() else 0,
        }
