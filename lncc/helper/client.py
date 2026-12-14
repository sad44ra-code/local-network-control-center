"""Client used by the unprivileged web application to talk to the helper."""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Any

from .protocol import ProtocolError, decode_line, encode, request


class HelperError(RuntimeError):
    pass


class HelperUnavailable(HelperError):
    """The helper socket is missing or not reachable."""


class HelperOperationError(HelperError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class HelperClient:
    def __init__(self, socket_path: str | Path, timeout: float = 30.0):
        self.socket_path = str(socket_path)
        self.timeout = timeout

    def available(self) -> bool:
        return Path(self.socket_path).exists()

    def call(self, op: str, /, timeout: float | None = None, **params: Any) -> Any:
        if not self.available():
            raise HelperUnavailable(
                "LNCC privileged helper is not running (socket missing). "
                "Start lncc-helper.service."
            )
        payload = encode(request(op, params))
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(timeout if timeout is not None else self.timeout)
                sock.connect(self.socket_path)
                sock.sendall(payload)
                buffer = bytearray()
                while b"\n" not in buffer:
                    chunk = sock.recv(8192)
                    if not chunk:
                        break
                    buffer.extend(chunk)
        except (OSError, TimeoutError) as exc:
            raise HelperUnavailable(f"cannot reach LNCC helper: {exc}") from exc
        if not buffer:
            raise HelperUnavailable("LNCC helper closed the connection without a response")
        try:
            message = decode_line(bytes(buffer).split(b"\n", 1)[0])
        except ProtocolError as exc:
            raise HelperError(f"invalid helper response: {exc}") from exc
        if not message.get("ok"):
            err = message.get("error") or {}
            raise HelperOperationError(str(err.get("code", "unknown")),
                                       str(err.get("message", "helper operation failed")))
        return message.get("data")
