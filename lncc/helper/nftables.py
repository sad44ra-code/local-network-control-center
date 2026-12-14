"""Isolated nftables management for LNCC.

All rules live in the dedicated table ``inet lncc`` (plus, when Docker is
present, two narrowly scoped accept rules in ``DOCKER-USER`` so hotspot
forwarding is not dropped by Docker's FORWARD policy).  No other table is ever
flushed or modified.
"""

from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import dataclass, field
from typing import Any

from ..config import normalize_mac
from .runner import CommandResult, SubprocessRunner

IFACE_RE = re.compile(r"^[a-zA-Z0-9_.:@-]{1,15}$")
TABLE = "inet lncc"
NFT_COMMENT_PREFIX = "lncc:"
MAX_BLOCKED = 128


class FirewallError(RuntimeError):
    pass


def valid_iface(name: str) -> str:
    if not IFACE_RE.fullmatch(name or "") or name in (".", ".."):
        raise FirewallError(f"invalid interface name: {name!r}")
    return name


def parse_nft_json(text: str) -> dict[str, int]:
    """Extract per-object byte counters from `nft -j list table inet lncc`."""
    counters: dict[str, int] = {}
    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        return counters
    for item in doc.get("nftables", []):
        rule = item.get("rule")
        if not rule:
            continue
        comment = rule.get("comment")
        if not comment or not comment.startswith(NFT_COMMENT_PREFIX):
            continue
        total = 0
        for expr in rule.get("expr", []):
            if isinstance(expr, dict) and "counter" in expr:
                total += int(expr["counter"].get("bytes", 0))
        counters[comment] = counters.get(comment, 0) + total
    return counters


@dataclass
class FirewallSync:
    ap_iface: str
    upstream_iface: str
    subnet: str
    gateway: str
    blocked_macs: list[str] = field(default_factory=list)
    allowed_macs: list[str] = field(default_factory=list)
    allowlist_enabled: bool = False
    accounting_ips: list[str] = field(default_factory=list)
    bypass_active: bool = False
    allow_dashboard_from_hotspot: bool = False
    dashboard_port: int = 8787


class FirewallManager:
    def __init__(self, runner: SubprocessRunner | None = None):
        self.runner = runner or SubprocessRunner()

    # ------------------------------------------------------------- validation
    @staticmethod
    def _validate(sync: FirewallSync) -> dict[str, Any]:
        ap = valid_iface(sync.ap_iface)
        up = valid_iface(sync.upstream_iface)
        if ap == up:
            raise FirewallError("hotspot and upstream interface must differ")
        net = ipaddress.ip_network(sync.subnet, strict=False)
        if net.version != 4 or net.prefixlen > 30:
            raise FirewallError("hotspot subnet must be IPv4 with prefix <= 30")
        gw = ipaddress.ip_address(sync.gateway)
        if gw not in net:
            raise FirewallError("gateway must be inside hotspot subnet")
        blocked = []
        for mac in sync.blocked_macs:
            blocked.append(normalize_mac(mac))
        allowed = []
        for mac in sync.allowed_macs:
            allowed.append(normalize_mac(mac))
        if len(blocked) > MAX_BLOCKED:
            raise FirewallError(f"too many blocked MACs (max {MAX_BLOCKED})")
        ips = []
        for raw in sync.accounting_ips:
            ip = ipaddress.ip_address(raw)
            if ip not in net:
                raise FirewallError(f"accounting IP {ip} outside hotspot subnet")
            ips.append(str(ip))
        if not 1 <= sync.dashboard_port <= 65535:
            raise FirewallError("invalid dashboard port")
        return {"ap": ap, "up": up, "net": net, "gw": gw, "blocked": blocked,
                "allowed": allowed, "ips": sorted(set(ips), key=lambda s: int(ipaddress.ip_address(s)))}

    # ----------------------------------------------------------------- script
    def build_script(self, sync: FirewallSync) -> str:
        v = self._validate(sync)
        ap, up, net = v["ap"], v["up"], v["net"]
        lines: list[str] = [
            "add table inet lncc",
            "delete table inet lncc",
            "table inet lncc {",
            "  chain forward {",
            "    type filter hook forward priority -10; policy accept;",
            f'    iifname "{ap}" jump accounting_up',
            f'    oifname "{ap}" jump accounting_down',
        ]
        for mac in v["blocked"]:
            lines.append(
                f'    iifname "{ap}" ether saddr {mac} counter drop '
                f'comment "lncc:blocked:{mac}"'
            )
            lines.append(
                f'    oifname "{ap}" ether daddr {mac} counter drop '
                f'comment "lncc:blocked:{mac}"'
            )
        if sync.allowlist_enabled:
            # Drop non-allowlisted *client-originated* traffic only. Return
            # traffic to allowed clients is handled by the established rule.
            if v["allowed"]:
                members = ", ".join(v["allowed"])
                lines.append(
                    f'    iifname "{ap}" ether saddr != {{ {members} }} counter drop '
                    f'comment "lncc:allowlist"'
                )
            else:
                lines.append(
                    f'    iifname "{ap}" counter drop comment "lncc:allowlist"'
                )
        # Return traffic must always reach clients.
        lines.append(f'    oifname "{ap}" ct state established,related accept')
        if not sync.bypass_active:
            # Normal routing: accept hotspot uploads here, then NAT below.
            lines.append(f'    iifname "{ap}" accept')
        lines += [
            "  }",
            "  chain accounting_up {",
        ]
        for ip in v["ips"]:
            lines.append(f'    ip saddr {ip} counter comment "lncc:up:{ip}"')
        lines += ["  }", "  chain accounting_down {"]
        for ip in v["ips"]:
            lines.append(f'    ip daddr {ip} counter comment "lncc:down:{ip}"')
        lines += [
            "  }",
            "  chain input {",
            "    type filter hook input priority -10; policy accept;",
            f'    iifname "{ap}" udp dport 67 accept',
            f'    iifname "{ap}" udp dport 53 accept',
            f'    iifname "{ap}" tcp dport 53 accept',
        ]
        if sync.allow_dashboard_from_hotspot:
            lines.append(
                f'    iifname "{ap}" ip saddr {net} tcp dport {sync.dashboard_port} accept'
            )
        lines += ["  }"]
        if not sync.bypass_active:
            lines += [
                "  chain postrouting {",
                "    type nat hook postrouting priority srcnat; policy accept;",
                f'    ip saddr {net} oifname "{up}" masquerade',
                "  }",
            ]
        lines += ["}", ""]
        return "\n".join(lines)

    # ------------------------------------------------------------------ apply
    def apply(self, sync: FirewallSync) -> dict[str, Any]:
        script = self.build_script(sync)
        result = self.runner.run(["nft", "-f", "-"], input=script, timeout=15)
        if not result.ok:
            raise FirewallError(f"nft apply failed: {result.stderr.strip()}")
        self._sync_docker_accept(sync)
        return {"applied": True, "bypass_active": sync.bypass_active}

    def remove(self) -> None:
        check = self.runner.run(["nft", "list", "table", "inet", "lncc"], timeout=5)
        if check.ok:
            result = self.runner.run(["nft", "delete", "table", "inet", "lncc"], timeout=10)
            if not result.ok:
                raise FirewallError(f"could not delete LNCC table: {result.stderr.strip()}")
        self._remove_docker_accept()

    # --------------------------------------------------------- docker bridge
    def _iptables(self, args: list[str]) -> CommandResult:
        return self.runner.run(["iptables", *args], timeout=10)

    def _chain_with_docker_user(self) -> str | None:
        result = self._iptables(["-n", "-L", "DOCKER-USER"])
        return "DOCKER-USER" if result.ok else None

    def _sync_docker_accept(self, sync: FirewallSync) -> None:
        """Ensure hotspot forwarding is not dropped by Docker's FORWARD policy.

        In bypass mode Hiddify owns forwarding, so the broad accept is omitted.
        Only rules tagged with our comment are ever added or removed.
        """
        chain = self._chain_with_docker_user()
        if chain is None:
            return
        ap = valid_iface(sync.ap_iface)
        desired = []
        if not sync.bypass_active:
            desired = [
                ["-i", ap],
                ["-o", ap, "-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED"],
            ]
        else:
            desired = [["-o", ap, "-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED"]]
        for spec in desired:
            check = self._iptables(["-C", chain, *spec, "-m", "comment", "--comment", "lncc:hotspot", "-j", "ACCEPT"])
            if not check.ok:
                self._iptables(["-I", chain, "1", *spec, "-m", "comment", "--comment", "lncc:hotspot", "-j", "ACCEPT"])
        if sync.bypass_active:
            self._iptables(["-D", chain, "-i", ap, "-m", "comment", "--comment", "lncc:hotspot", "-j", "ACCEPT"])

    def _remove_docker_accept(self) -> None:
        chain = self._chain_with_docker_user()
        if chain is None:
            return
        listing = self._iptables(["-S", chain])
        if not listing.ok:
            return
        for line in listing.stdout.splitlines():
            if "lncc:hotspot" not in line:
                continue
            spec = line.split()
            if not spec or spec[0] != "-A":
                continue
            self._iptables(["-D", *spec[1:]])

    # ------------------------------------------------------------- snapshots
    def snapshot(self) -> dict[str, int]:
        result = self.runner.run(["nft", "-j", "list", "table", "inet", "lncc"], timeout=10)
        if not result.ok:
            return {}
        return parse_nft_json(result.stdout)

    def table_exists(self) -> bool:
        return self.runner.run(["nft", "list", "table", "inet", "lncc"], timeout=5).ok
