"""Configuration loading and validation for LNCC.

Configuration lives in a single TOML file.  The file may contain secrets
(hotspot PSK, Hiddify subscription URL, admin password hash), therefore it is
installed with mode 0640 and is listed in .gitignore.  Secret values are never
logged and are redacted by :meth:`Config.redacted`.
"""

from __future__ import annotations

import ipaddress
import os
import re
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG_CANDIDATES = (
    Path("/etc/lncc/lncc.toml"),
    PROJECT_ROOT / "config" / "lncc.toml",
)

_LANG_RE = re.compile(r"^(en|fa)$")
_SSID_MAX = 32
_MAC_RE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")


class ConfigError(ValueError):
    """Raised when the configuration is invalid."""


def _as_str(value: Any, name: str, default: str = "") -> str:
    if value is None:
        return default
    if not isinstance(value, str):
        raise ConfigError(f"{name} must be a string")
    return value.strip()


def _as_int(value: Any, name: str, default: int, minimum: int | None = None,
            maximum: int | None = None) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{name} must be an integer")
    if minimum is not None and value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise ConfigError(f"{name} must be <= {maximum}")
    return value


def _as_float(value: Any, name: str, default: float, minimum: float | None = None) -> float:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{name} must be a number")
    value = float(value)
    if minimum is not None and value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}")
    return value


def _as_bool(value: Any, name: str, default: bool) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ConfigError(f"{name} must be a boolean")
    return value


def _as_str_list(value: Any, name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
        raise ConfigError(f"{name} must be a list of strings")
    return tuple(v.strip() for v in value if v.strip())


def _as_int_list(value: Any, name: str) -> tuple[int, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or any(isinstance(v, bool) or not isinstance(v, int) for v in value):
        raise ConfigError(f"{name} must be a list of integers")
    return tuple(value)


@dataclass(frozen=True)
class ServerConfig:
    bind: str = "127.0.0.1"
    port: int = 8787
    default_language: str = "en"
    admin_password_hash: str = ""
    allowed_management_cidrs: tuple[str, ...] = ()
    session_hours: int = 12
    login_max_attempts: int = 8
    login_window_seconds: int = 300

    def validate(self) -> None:
        try:
            ip = ipaddress.ip_address(self.bind)
        except ValueError as exc:
            raise ConfigError(f"server.bind is not an IP address: {self.bind}") from exc
        if not 1 <= self.port <= 65535:
            raise ConfigError("server.port must be between 1 and 65535")
        if self.default_language not in ("en", "fa"):
            raise ConfigError("server.default_language must be 'en' or 'fa'")
        for cidr in self.allowed_management_cidrs:
            try:
                ipaddress.ip_network(cidr, strict=False)
            except ValueError as exc:
                raise ConfigError(f"invalid management CIDR: {cidr}") from exc
        if not ip.is_loopback and not self.admin_password_hash:
            raise ConfigError(
                "Refusing to listen on a non-loopback address without "
                "server.admin_password_hash. Run 'lncc-admin set-password' first."
            )

    @property
    def loopback_only(self) -> bool:
        return ipaddress.ip_address(self.bind).is_loopback


@dataclass(frozen=True)
class PathsConfig:
    db_path: str = "/var/lib/lncc/lncc.db"
    helper_socket: str = "/run/lncc/helper.sock"
    state_dir: str = "/var/lib/lncc"
    hotspot_dir: str = "/etc/lncc/hotspot"
    backup_dir: str = "/etc/lncc/backups"
    oui_file: str = "/usr/share/hwdata/oui.txt"
    template_dir: str = ""
    static_dir: str = ""

    @property
    def helper_socket_path(self) -> Path:
        return Path(self.helper_socket)

    @property
    def db_file(self) -> Path:
        return Path(self.db_path)

    @property
    def state_path(self) -> Path:
        return Path(self.state_dir)


@dataclass(frozen=True)
class HotspotConfig:
    interface: str = "auto"
    upstream_interface: str = "auto"
    ssid: str = "LNCC-Hotspot"
    password: str = ""
    security: str = "wpa2"          # wpa2 | wpa3 | wpa2-wpa3
    channel: int = 0               # 0 = automatic
    country_code: str = "IR"
    subnet: str = "10.42.0.0/24"
    gateway: str = "10.42.0.1"
    dhcp_start: str = "10.42.0.100"
    dhcp_end: str = "10.42.0.200"
    lease_time: str = "12h"
    password_length: int = 20
    enabled_on_boot: bool = False
    hidden: bool = False

    def validate(self) -> None:
        if not self.ssid or len(self.ssid) > _SSID_MAX:
            raise ConfigError("hotspot.ssid must be 1..32 characters")
        if self.password and not 8 <= len(self.password) <= 63:
            raise ConfigError("hotspot.password must be 8..63 characters (or empty)")
        if self.security not in ("wpa2", "wpa3", "wpa2-wpa3"):
            raise ConfigError("hotspot.security must be wpa2, wpa3 or wpa2-wpa3")
        if not 0 <= self.channel <= 196:
            raise ConfigError("hotspot.channel out of range")
        if not re.fullmatch(r"[A-Z]{2}", self.country_code.upper()):
            raise ConfigError("hotspot.country_code must be a two-letter code")
        net = ipaddress.ip_network(self.subnet, strict=False)
        if net.version != 4 or net.prefixlen > 30:
            raise ConfigError("hotspot.subnet must be an IPv4 network (/30 or larger)")
        gw = ipaddress.ip_address(self.gateway)
        start = ipaddress.ip_address(self.dhcp_start)
        end = ipaddress.ip_address(self.dhcp_end)
        if gw not in net or start not in net or end not in net:
            raise ConfigError("hotspot gateway/DHCP range must be inside hotspot.subnet")
        if not (int(start) <= int(end)):
            raise ConfigError("hotspot.dhcp_start must be <= dhcp_end")
        if int(gw) in range(int(start), int(end) + 1):
            raise ConfigError("hotspot.gateway must not be inside the DHCP range")
        if not 8 <= self.password_length <= 63:
            raise ConfigError("hotspot.password_length must be 8..63")


@dataclass(frozen=True)
class HiddifyConfig:
    cli_path: str = ""
    subscription_url: str = ""
    config_path: str = ""
    work_dir: str = "/etc/lncc/hiddify"
    mixed_port: int = 12345
    web_port: int = 16756
    test_timeout_seconds: int = 20
    max_candidates: int = 10
    router_mode: bool = True

    def validate(self) -> None:
        if self.mixed_port == self.web_port:
            raise ConfigError("hiddify.mixed_port and hiddify.web_port must differ")
        if not 1024 <= self.mixed_port <= 65535 or not 1024 <= self.web_port <= 65535:
            raise ConfigError("hiddify ports must be >= 1024")
        if self.subscription_url and not self.subscription_url.startswith(("http://", "https://")):
            raise ConfigError("hiddify.subscription_url must be http(s)")
        if self.cli_path and not Path(self.cli_path).is_absolute():
            raise ConfigError("hiddify.cli_path must be an absolute path")


@dataclass(frozen=True)
class MonitoringConfig:
    sample_interval_seconds: float = 2.0
    persist_interval_seconds: int = 10
    raw_retention_days: int = 30
    daily_retention_days: int = 365
    download_alert_mbps: float = 100.0
    upload_alert_mbps: float = 20.0
    device_daily_limit_gb: float = 50.0
    new_device_alerts: bool = True
    config_change_alerts: bool = True
    speed_history_points: int = 120

    def validate(self) -> None:
        if self.sample_interval_seconds < 0.5:
            raise ConfigError("monitoring.sample_interval_seconds must be >= 0.5")
        if self.persist_interval_seconds < 2:
            raise ConfigError("monitoring.persist_interval_seconds must be >= 2")


@dataclass(frozen=True)
class HelperConfig:
    allowed_uids: tuple[int, ...] = ()
    socket_group: str = ""
    socket_mode: int = 0o660
    command_timeout_seconds: int = 30


@dataclass(frozen=True)
class Config:
    path: Path
    server: ServerConfig = field(default_factory=ServerConfig)
    paths: PathsConfig = field(default_factory=PathsConfig)
    hotspot: HotspotConfig = field(default_factory=HotspotConfig)
    hiddify: HiddifyConfig = field(default_factory=HiddifyConfig)
    monitoring: MonitoringConfig = field(default_factory=MonitoringConfig)
    helper: HelperConfig = field(default_factory=HelperConfig)

    # ------------------------------------------------------------------ load
    @classmethod
    def load(cls, path: str | os.PathLike[str] | None = None) -> Config:
        cfg_path: Path | None = None
        if path:
            cfg_path = Path(path)
        elif os.environ.get("LNCC_CONFIG"):
            cfg_path = Path(os.environ["LNCC_CONFIG"])
        else:
            for candidate in DEFAULT_CONFIG_CANDIDATES:
                if candidate.is_file():
                    cfg_path = candidate
                    break

        raw: dict[str, Any] = {}
        if cfg_path is not None:
            if not cfg_path.is_file():
                raise ConfigError(f"configuration file not found: {cfg_path}")
            with open(cfg_path, "rb") as fh:
                try:
                    raw = tomllib.load(fh)
                except tomllib.TOMLDecodeError as exc:
                    raise ConfigError(f"invalid TOML in {cfg_path}: {exc}") from exc
        else:
            cfg_path = Path("<defaults>")

        def section(name: str) -> dict[str, Any]:
            value = raw.get(name, {})
            if not isinstance(value, dict):
                raise ConfigError(f"[{name}] must be a table")
            return value

        s, p, h, hi, mo, he = (
            section("server"), section("paths"), section("hotspot"),
            section("hiddify"), section("monitoring"), section("helper"),
        )

        server = ServerConfig(
            bind=_as_str(s.get("bind"), "server.bind", "127.0.0.1"),
            port=_as_int(s.get("port"), "server.port", 8787, 1, 65535),
            default_language=_as_str(s.get("default_language"), "server.default_language", "en"),
            admin_password_hash=_as_str(s.get("admin_password_hash"), "server.admin_password_hash"),
            allowed_management_cidrs=_as_str_list(s.get("allowed_management_cidrs"), "server.allowed_management_cidrs"),
            session_hours=_as_int(s.get("session_hours"), "server.session_hours", 12, 1, 720),
            login_max_attempts=_as_int(s.get("login_max_attempts"), "server.login_max_attempts", 8, 1, 1000),
            login_window_seconds=_as_int(s.get("login_window_seconds"), "server.login_window_seconds", 300, 10, 86400),
        )
        paths = PathsConfig(
            db_path=_as_str(p.get("db_path"), "paths.db_path", PathsConfig.db_path),
            helper_socket=_as_str(p.get("helper_socket"), "paths.helper_socket", PathsConfig.helper_socket),
            state_dir=_as_str(p.get("state_dir"), "paths.state_dir", PathsConfig.state_dir),
            hotspot_dir=_as_str(p.get("hotspot_dir"), "paths.hotspot_dir", PathsConfig.hotspot_dir),
            backup_dir=_as_str(p.get("backup_dir"), "paths.backup_dir", PathsConfig.backup_dir),
            oui_file=_as_str(p.get("oui_file"), "paths.oui_file", PathsConfig.oui_file),
            template_dir=_as_str(p.get("template_dir"), "paths.template_dir"),
            static_dir=_as_str(p.get("static_dir"), "paths.static_dir"),
        )
        hotspot = HotspotConfig(
            interface=_as_str(h.get("interface"), "hotspot.interface", "auto"),
            upstream_interface=_as_str(h.get("upstream_interface"), "hotspot.upstream_interface", "auto"),
            ssid=_as_str(h.get("ssid"), "hotspot.ssid", "LNCC-Hotspot"),
            password=_as_str(h.get("password"), "hotspot.password"),
            security=_as_str(h.get("security"), "hotspot.security", "wpa2").lower(),
            channel=_as_int(h.get("channel"), "hotspot.channel", 0, 0, 196),
            country_code=_as_str(h.get("country_code"), "hotspot.country_code", "IR").upper(),
            subnet=_as_str(h.get("subnet"), "hotspot.subnet", "10.42.0.0/24"),
            gateway=_as_str(h.get("gateway"), "hotspot.gateway", "10.42.0.1"),
            dhcp_start=_as_str(h.get("dhcp_start"), "hotspot.dhcp_start", "10.42.0.100"),
            dhcp_end=_as_str(h.get("dhcp_end"), "hotspot.dhcp_end", "10.42.0.200"),
            lease_time=_as_str(h.get("lease_time"), "hotspot.lease_time", "12h"),
            password_length=_as_int(h.get("password_length"), "hotspot.password_length", 20, 8, 63),
            enabled_on_boot=_as_bool(h.get("enabled_on_boot"), "hotspot.enabled_on_boot", False),
            hidden=_as_bool(h.get("hidden"), "hotspot.hidden", False),
        )
        hiddify = HiddifyConfig(
            cli_path=_as_str(hi.get("cli_path"), "hiddify.cli_path"),
            subscription_url=_as_str(hi.get("subscription_url"), "hiddify.subscription_url"),
            config_path=_as_str(hi.get("config_path"), "hiddify.config_path"),
            work_dir=_as_str(hi.get("work_dir"), "hiddify.work_dir", HiddifyConfig.work_dir),
            mixed_port=_as_int(hi.get("mixed_port"), "hiddify.mixed_port", 12345, 1024, 65535),
            web_port=_as_int(hi.get("web_port"), "hiddify.web_port", 16756, 1024, 65535),
            test_timeout_seconds=_as_int(hi.get("test_timeout_seconds"), "hiddify.test_timeout_seconds", 20, 3, 300),
            max_candidates=_as_int(hi.get("max_candidates"), "hiddify.max_candidates", 10, 1, 100),
            router_mode=_as_bool(hi.get("router_mode"), "hiddify.router_mode", True),
        )
        monitoring = MonitoringConfig(
            sample_interval_seconds=_as_float(mo.get("sample_interval_seconds"), "monitoring.sample_interval_seconds", 2.0, 0.5),
            persist_interval_seconds=_as_int(mo.get("persist_interval_seconds"), "monitoring.persist_interval_seconds", 10, 2, 3600),
            raw_retention_days=_as_int(mo.get("raw_retention_days"), "monitoring.raw_retention_days", 30, 1, 3650),
            daily_retention_days=_as_int(mo.get("daily_retention_days"), "monitoring.daily_retention_days", 365, 1, 3650),
            download_alert_mbps=_as_float(mo.get("download_alert_mbps"), "monitoring.download_alert_mbps", 100.0, 0.1),
            upload_alert_mbps=_as_float(mo.get("upload_alert_mbps"), "monitoring.upload_alert_mbps", 20.0, 0.1),
            device_daily_limit_gb=_as_float(mo.get("device_daily_limit_gb"), "monitoring.device_daily_limit_gb", 50.0, 0.1),
            new_device_alerts=_as_bool(mo.get("new_device_alerts"), "monitoring.new_device_alerts", True),
            config_change_alerts=_as_bool(mo.get("config_change_alerts"), "monitoring.config_change_alerts", True),
            speed_history_points=_as_int(mo.get("speed_history_points"), "monitoring.speed_history_points", 120, 10, 3600),
        )
        helper = HelperConfig(
            allowed_uids=_as_int_list(he.get("allowed_uids"), "helper.allowed_uids"),
            socket_group=_as_str(he.get("socket_group"), "helper.socket_group"),
            socket_mode=_as_int(he.get("socket_mode"), "helper.socket_mode", 0o660, 0o600, 0o666),
            command_timeout_seconds=_as_int(he.get("command_timeout_seconds"), "helper.command_timeout_seconds", 30, 5, 300),
        )

        # Environment overrides are intended for development and tests only.
        if os.environ.get("LNCC_DB"):
            paths = replace(paths, db_path=os.environ["LNCC_DB"])
        if os.environ.get("LNCC_HELPER_SOCKET"):
            paths = replace(paths, helper_socket=os.environ["LNCC_HELPER_SOCKET"])

        config = cls(path=Path(cfg_path), server=server, paths=paths, hotspot=hotspot,
                     hiddify=hiddify, monitoring=monitoring, helper=helper)
        config.validate()
        return config

    def validate(self) -> None:
        self.server.validate()
        self.hotspot.validate()
        self.hiddify.validate()
        self.monitoring.validate()

    # --------------------------------------------------------------- secrets
    def redacted(self) -> dict[str, Any]:
        """Return a JSON-safe representation with secrets removed."""
        return {
            "path": str(self.path),
            "server": {
                "bind": self.server.bind,
                "port": self.server.port,
                "default_language": self.server.default_language,
                "admin_password_configured": bool(self.server.admin_password_hash),
                "allowed_management_cidrs": list(self.server.allowed_management_cidrs),
            },
            "hotspot": {
                "interface": self.hotspot.interface,
                "ssid": self.hotspot.ssid,
                "security": self.hotspot.security,
                "channel": self.hotspot.channel,
                "subnet": self.hotspot.subnet,
                "gateway": self.hotspot.gateway,
                "dhcp_start": self.hotspot.dhcp_start,
                "dhcp_end": self.hotspot.dhcp_end,
                "lease_time": self.hotspot.lease_time,
                "country_code": self.hotspot.country_code,
                "password_configured": bool(self.hotspot.password),
            },
            "hiddify": {
                "cli_path": self.hiddify.cli_path,
                "subscription_configured": bool(self.hiddify.subscription_url),
                "config_path": self.hiddify.config_path,
            },
            "monitoring": {
                "sample_interval_seconds": self.monitoring.sample_interval_seconds,
            },
        }


def is_valid_mac(value: str) -> bool:
    return bool(_MAC_RE.fullmatch(value.strip().lower()))


def normalize_mac(value: str) -> str:
    mac = value.strip().lower().replace("-", ":")
    if not is_valid_mac(mac):
        raise ValueError(f"invalid MAC address: {value!r}")
    return mac
