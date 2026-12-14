"""MAC OUI vendor lookup using the system IEEE database (hwdata).

No vendor is guessed: if the prefix is unknown, or the address is a randomized
locally-administered MAC, that is reported explicitly.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

_OUI_RE = re.compile(r"^([0-9A-F]{6})\s+\(base 16\)\s+(.+)$")


class OuiDatabase:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._vendors: dict[str, str] = {}
        self._loaded = False
        self._lock = threading.Lock()

    def _load(self) -> None:
        with self._lock:
            if self._loaded:
                return
            self._loaded = True
            try:
                text = self.path.read_text(errors="replace")
            except OSError:
                return
            for line in text.splitlines():
                m = _OUI_RE.match(line.strip())
                if m:
                    self._vendors[m.group(1)] = m.group(2).strip()

    def lookup(self, mac: str) -> str | None:
        self._load()
        if not mac or len(mac.replace(":", "").replace("-", "")) < 6:
            return None
        prefix = mac.replace(":", "").replace("-", "").upper()[:6]
        try:
            first_octet = int(prefix[:2], 16)
        except ValueError:
            return None
        if first_octet & 0x02:
            return None  # locally administered / randomized MAC: no vendor claim
        return self._vendors.get(prefix)

    def describe(self, mac: str) -> str:
        self._load()
        try:
            first_octet = int(mac.replace(":", "")[:2], 16)
        except (ValueError, IndexError):
            return "Unknown"
        if first_octet & 0x01:
            return "Multicast"
        if first_octet & 0x02:
            return "Randomized MAC"
        vendor = self.lookup(mac)
        return vendor if vendor else "Unknown"
