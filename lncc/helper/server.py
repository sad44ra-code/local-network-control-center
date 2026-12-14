"""Privileged helper daemon.

Runs as root under systemd (lncc-helper.service) and listens on a Unix socket.
The web application runs unprivileged and can only invoke the operations in
ops.py.  Peer credentials (SO_PEERCRED) are checked on every connection.
"""

from __future__ import annotations

import grp
import os
import signal
import socket
import stat
import struct
import sys
import threading
from pathlib import Path
from typing import Any

from ..config import Config
from .ops import Operations, OpError
from .protocol import MAX_MESSAGE_BYTES, ProtocolError, decode_line, encode, error, ok

MAX_CONNECTIONS = 8
# Read-only operations polled by the dashboard; logging each one would flood
# the journal. Errors are still logged, as are all mutating operations.
QUIET_OPS = {
    "ping", "system.info", "hotspot.status", "hotspot.config", "bypass.status",
    "nft.snapshot", "wifi.stations", "dhcp.leases",
}


def _peer_credentials(conn: socket.socket) -> tuple[int, int, int]:
    raw = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    pid, uid, gid = struct.unpack("3i", raw)
    return pid, uid, gid


class HelperServer:
    def __init__(self, config: Config, operations: Operations | None = None,
                 socket_path: str | Path | None = None):
        self.config = config
        self.operations = operations or Operations(config)
        self.socket_path = Path(socket_path or config.paths.helper_socket)
        self._stop = threading.Event()
        self._server: socket.socket | None = None
        self._slots = threading.Semaphore(MAX_CONNECTIONS)

    # ------------------------------------------------------------- lifecycle
    def _prepare_socket_path(self) -> None:
        parent = self.socket_path.parent
        parent.mkdir(parents=True, exist_ok=True)
        group_gid: int | None = None
        if self.config.helper.socket_group:
            import grp as _grp
            try:
                group_gid = _grp.getgrnam(self.config.helper.socket_group).gr_gid
            except KeyError:
                group_gid = None
        try:
            if str(parent).startswith("/run/"):
                # Dedicated system runtime directory: restrict to the socket group.
                if group_gid is not None:
                    os.chown(parent, 0, group_gid)
                    os.chmod(parent, 0o750)
                else:
                    os.chmod(parent, 0o755)
            # Never chown/chmod an arbitrary shared directory (e.g. a dev /tmp path).
        except OSError:
            pass
        if self.socket_path.exists() or self.socket_path.is_symlink():
            st = self.socket_path.lstat()
            if not stat.S_ISSOCK(st.st_mode):
                raise RuntimeError(f"refusing to replace non-socket path: {self.socket_path}")
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                probe.settimeout(0.3)
                probe.connect(str(self.socket_path))
            except OSError:
                self.socket_path.unlink()
            else:
                raise RuntimeError(f"another LNCC helper is already listening on {self.socket_path}")
            finally:
                probe.close()

    def _bind(self) -> None:
        self._prepare_socket_path()
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        old_umask = os.umask(0o077)
        try:
            server.bind(str(self.socket_path))
        finally:
            os.umask(old_umask)
        os.chmod(self.socket_path, self.config.helper.socket_mode)
        if self.config.helper.socket_group:
            try:
                gid = grp.getgrnam(self.config.helper.socket_group).gr_gid
                os.chown(self.socket_path, 0, gid)
            except KeyError:
                print(f"warning: socket group {self.config.helper.socket_group!r} does not exist",
                      file=sys.stderr)
        server.listen(16)
        server.settimeout(1.0)
        self._server = server

    def stop(self, *_args: Any) -> None:
        self._stop.set()
        if self._server is not None:
            try:
                self._server.close()
            except OSError:
                pass

    def serve_forever(self) -> None:
        self._bind()
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        print(f"lncc-helper listening on {self.socket_path} (uid={os.geteuid()})", file=sys.stderr)
        assert self._server is not None
        while not self._stop.is_set():
            try:
                conn, _ = self._server.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            if not self._slots.acquire(blocking=False):
                try:
                    conn.sendall(encode(error("busy", "helper is busy")))
                except OSError:
                    pass
                conn.close()
                continue
            thread = threading.Thread(target=self._handle_connection, args=(conn,), daemon=True)
            thread.start()
        self._cleanup()

    def _cleanup(self) -> None:
        try:
            if self.socket_path.exists() and stat.S_ISSOCK(self.socket_path.lstat().st_mode):
                self.socket_path.unlink()
        except OSError:
            pass

    # -------------------------------------------------------------- requests
    def _authorized(self, uid: int) -> bool:
        if uid == 0:
            return True
        return uid in self.config.helper.allowed_uids

    def _handle_connection(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(10.0)
            pid, uid, _gid = _peer_credentials(conn)
            if not self._authorized(uid):
                conn.sendall(encode(error("unauthorized", "peer uid is not allowed")))
                print(f"lncc-helper: rejected uid {uid} pid {pid}", file=sys.stderr)
                return
            buffer = bytearray()
            while b"\n" not in buffer and len(buffer) <= MAX_MESSAGE_BYTES:
                chunk = conn.recv(8192)
                if not chunk:
                    break
                buffer.extend(chunk)
            if b"\n" not in buffer:
                conn.sendall(encode(error("protocol_error", "incomplete request")))
                return
            try:
                message = decode_line(bytes(buffer).split(b"\n", 1)[0])
            except ProtocolError as exc:
                conn.sendall(encode(error("protocol_error", str(exc))))
                return
            op = message.get("op")
            params = message.get("params", {})
            if not isinstance(op, str):
                conn.sendall(encode(error("protocol_error", "op must be a string")))
                return
            # Operations may legitimately take minutes (Hiddify config tests).
            conn.settimeout(None)
            try:
                data = self.operations.dispatch(op, params)
            except OpError as exc:
                conn.sendall(encode(error(exc.code, exc.message)))
                print(f"lncc-helper: op={op} uid={uid} error={exc.code}", file=sys.stderr)
                return
            except Exception as exc:  # never leak a traceback to the client
                conn.sendall(encode(error("internal_error", "internal helper error")))
                print(f"lncc-helper: op={op} uid={uid} internal error: {type(exc).__name__}: {exc}",
                      file=sys.stderr)
                return
            conn.sendall(encode(ok(data)))
            if op not in QUIET_OPS:
                print(f"lncc-helper: op={op} uid={uid} ok", file=sys.stderr)
        except (TimeoutError, OSError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass
            self._slots.release()


def main() -> int:
    try:
        config = Config.load()
    except Exception as exc:
        print(f"lncc-helper: configuration error: {exc}", file=sys.stderr)
        return 2
    if os.geteuid() != 0:
        print("lncc-helper: must run as root", file=sys.stderr)
        return 1
    server = HelperServer(config)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
