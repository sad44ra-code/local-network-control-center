"""Hiddify integration for Filtering Bypass Mode.

Only processes started by LNCC are ever stopped.  The user's own Hiddify
desktop app is detected but never touched.  If its ports conflict with a
second Hiddify instance, LNCC refuses to start and explains what to do.

The subscription URL and proxy configuration contents are secrets: they are
written with mode 0600 and never logged or returned over the API.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ..config import Config
from .runner import SubprocessRunner

MAX_SUBSCRIPTION_BYTES = 2 * 1024 * 1024
HEALTH_URL = "https://www.gstatic.com/generate_204"


class HiddifyError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class Candidate:
    index: int
    name: str
    path: str
    latency_ms: float | None = None
    ok: bool = False
    error: str | None = None


@dataclass
class BypassState:
    running: bool = False
    pid: int | None = None
    selected_config: str | None = None
    selected_path: str | None = None
    latency_ms: float | None = None
    started_at: int | None = None
    selected_at: int | None = None
    mixed_port: int | None = None
    last_error: str | None = None
    tested: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BypassState:
        fields = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in data.items() if k in fields})


def _port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def _cmdline(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        return ""


def _sanitize_name(raw: str, fallback: str) -> str:
    name = urllib.parse.unquote(raw.strip()) if raw else ""
    name = re.sub(r"[\x00-\x1f\x7f]", "", name)[:64]
    return name or fallback


def decode_subscription(text: str) -> list[str]:
    """Return share-link lines from a plain or base64 subscription payload."""
    text = text.strip()
    if not text:
        return []
    if "://" not in text:
        compact = re.sub(r"\s+", "", text)
        compact += "=" * (-len(compact) % 4)
        try:
            decoded = base64.b64decode(compact, validate=False).decode("utf-8", errors="strict")
            if "://" in decoded:
                text = decoded
        except (binascii.Error, UnicodeDecodeError, ValueError):
            pass
    links = []
    for line in text.splitlines():
        line = line.strip()
        if "://" in line and not line.startswith("#"):
            links.append(line)
    return links


def link_name(link: str, index: int) -> str:
    fragment = link.split("#", 1)[1] if "#" in link else ""
    return _sanitize_name(fragment, f"config-{index + 1}")


def link_endpoint(link: str) -> tuple[str, int] | None:
    """Best-effort host/port extraction for display and TCP pre-checks."""
    try:
        without_scheme = link.split("://", 1)[1]
        authority = without_scheme.split("#", 1)[0].split("?", 1)[0].rstrip("/")
        if "@" in authority:
            authority = authority.rsplit("@", 1)[1]
        if authority.startswith("["):
            host, _, rest = authority[1:].partition("]")
            port = int(rest.lstrip(":").split("/")[0] or 443)
        else:
            parts = authority.split(":")
            host = parts[0]
            port = int(parts[1].split("/")[0]) if len(parts) > 1 and parts[1] else 443
        return host, port
    except (ValueError, IndexError):
        return None


class HiddifyManager:
    def __init__(
        self,
        config: Config,
        runner: SubprocessRunner | None = None,
        *,
        state_dir: Path | None = None,
        runtime_dir: Path | None = None,
        work_dir: Path | None = None,
        which_fn: Callable[[str], str | None] = shutil.which,
        clock: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ):
        self.config = config
        self.runner = runner or SubprocessRunner()
        self.state_dir = Path(state_dir or config.paths.state_dir)
        self.runtime_dir = Path(runtime_dir or self.state_dir / "run")
        self.work_dir = Path(work_dir or config.hiddify.work_dir)
        self.candidates_dir = self.work_dir / "candidates"
        self.run_dir = self.work_dir / "run"
        self.subscription_file = self.work_dir / "subscription.txt"
        self.state_file = self.state_dir / "bypass.json"
        self.pid_file = self.runtime_dir / "hiddify.pid"
        self.log_file = self.runtime_dir / "hiddify.log"
        self.which = which_fn
        self.clock = clock
        self.sleep = sleep_fn
        self._detect_cache: tuple[float, dict[str, Any]] | None = None
        self._health_cache: tuple[float, bool] | None = None
        self._process: subprocess.Popen | None = None

    # ------------------------------------------------------------- utilities
    def _ensure_dirs(self) -> None:
        for path in (self.state_dir, self.runtime_dir, self.work_dir, self.candidates_dir, self.run_dir):
            path.mkdir(parents=True, exist_ok=True)
        for path in (self.work_dir, self.candidates_dir, self.run_dir):
            try:
                os.chmod(path, 0o700)
            except OSError:
                pass

    def _read_json(self, path: Path) -> dict[str, Any]:
        try:
            return json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            return {}

    def _write_json(self, path: Path, data: dict[str, Any], mode: int = 0o600) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        with os.fdopen(fd, "w") as fh:
            json.dump(data, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        os.chmod(path, mode)

    def _write_secret(self, path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
        os.chmod(path, 0o600)

    def load_state(self) -> BypassState:
        return BypassState.from_dict(self._read_json(self.state_file))

    def _save_state(self, state: BypassState) -> None:
        self._write_json(self.state_file, state.to_dict(), 0o600)

    def _env(self) -> dict[str, str]:
        env = dict(os.environ)
        env.update({
            "HOME": str(self.run_dir),
            "XDG_CONFIG_HOME": str(self.run_dir / "config"),
            "XDG_DATA_HOME": str(self.run_dir / "data"),
            "XDG_CACHE_HOME": str(self.run_dir / "cache"),
        })
        return env

    def cli_path(self) -> str | None:
        configured = self.config.hiddify.cli_path
        if configured and Path(configured).is_file() and os.access(configured, os.X_OK):
            return configured
        for name in ("HiddifyCli", "hiddify-cli", "hiddify-core"):
            found = self.which(name)
            if found:
                return found
        return None

    def _hiddify_processes(self) -> list[str]:
        names: list[str] = []
        try:
            entries = os.listdir("/proc")
        except OSError:
            return names
        for entry in entries:
            if not entry.isdigit():
                continue
            cmd = _cmdline(int(entry))
            if not cmd:
                continue
            low = cmd.lower()
            if "hiddify" in low and "lncc" not in low and str(self.work_dir) not in cmd:
                exe = cmd.split()[0].rsplit("/", 1)[-1]
                if exe in ("bash", "sh", "sudo", "env", "runuser"):
                    continue
                if exe not in names:
                    names.append(exe)
        return names

    def _desktop_tunnel_active(self) -> bool:
        """True when Hiddify's desktop app has an active TUN/VPN route."""
        res = self.runner.run(["ip", "route", "show", "default"], timeout=5)
        if res.ok and re.search(r"default .* dev tun\d+", res.stdout):
            return True
        res = self.runner.run(["ip", "route", "show", "table", "2022"], timeout=5)
        return bool(res.ok and re.search(r"^default .* dev tun\d+", res.stdout, re.MULTILINE))

    # -------------------------------------------------------------- detection
    def detect(self, use_cache: bool = True) -> dict[str, Any]:
        now = self.clock()
        if use_cache and self._detect_cache and now - self._detect_cache[0] < 5:
            return self._detect_cache[1]
        cli = self.cli_path()
        app_processes = self._hiddify_processes()
        conflict_ports = [p for p in (17078, 6756) if _port_open(p)]
        info = {
            "installed": bool(cli),
            "cli_path": cli,
            "desktop_app_running": bool(app_processes),
            "desktop_processes": app_processes,
            "desktop_tunnel_active": self._desktop_tunnel_active(),
            "core_service_port_18021": _port_open(18021),
            "port_conflict": bool(conflict_ports),
            "conflict_ports": conflict_ports,
            "mixed_port_free": not _port_open(self.config.hiddify.mixed_port),
            "web_port_free": not _port_open(self.config.hiddify.web_port),
            "subscription_configured": bool(self.config.hiddify.subscription_url),
            "config_path_configured": bool(self.config.hiddify.config_path),
        }
        self._detect_cache = (now, info)
        return info

    # ------------------------------------------------------------ subscription
    def refresh_subscription(self) -> dict[str, Any]:
        self._ensure_dirs()
        url = self.config.hiddify.subscription_url
        if not url:
            raise HiddifyError("no_subscription", "hiddify.subscription_url is not configured")
        req = urllib.request.Request(url, headers={"User-Agent": "LNCC/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=20) as response:
                raw = response.read(MAX_SUBSCRIPTION_BYTES + 1)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise HiddifyError("subscription_failed", f"could not download subscription: {exc}") from exc
        if len(raw) > MAX_SUBSCRIPTION_BYTES:
            raise HiddifyError("subscription_too_large", "subscription exceeds 2 MiB")
        text = raw.decode("utf-8", errors="replace")
        self._write_secret(self.subscription_file, text)
        links = decode_subscription(text)
        if not links:
            raise HiddifyError(
                "subscription_unusable",
                "Subscription contained no share links. Clash/sing-box YAML subscriptions "
                "are not selectable per config; point hiddify.config_path at an exported config instead.",
            )
        # Clear old candidates, write the new ones.
        for old in self.candidates_dir.glob("*.txt"):
            old.unlink(missing_ok=True)
        limit = self.config.hiddify.max_candidates
        written = []
        for idx, link in enumerate(links[:limit]):
            name = link_name(link, idx)
            path = self.candidates_dir / f"{idx:02d}.txt"
            self._write_secret(path, link + "\n")
            written.append({"index": idx, "name": name, "path": str(path)})
        return {"count": len(written), "candidates": written}

    def ensure_candidates(self) -> list[Candidate]:
        if self.config.hiddify.config_path:
            path = Path(self.config.hiddify.config_path)
            if not path.is_file():
                raise HiddifyError("config_missing", f"configured Hiddify config not found: {path}")
            return [Candidate(index=0, name=path.stem, path=str(path))]
        files = sorted(self.candidates_dir.glob("*.txt"))
        if not files:
            self.refresh_subscription()
            files = sorted(self.candidates_dir.glob("*.txt"))
        candidates = []
        for idx, path in enumerate(files):
            name = f"config-{idx + 1}"
            try:
                first = path.read_text().splitlines()[0]
                name = link_name(first, idx)
            except (OSError, IndexError):
                pass
            candidates.append(Candidate(index=idx, name=name, path=str(path)))
        return candidates

    # ---------------------------------------------------------------- testing
    def _wait_port(self, port: int, timeout: float) -> bool:
        deadline = self.clock() + timeout
        while self.clock() < deadline:
            if _port_open(port):
                return True
            self.sleep(0.25)
        return False

    def _spawn(self, argv: list[str]) -> subprocess.Popen:
        self._ensure_dirs()
        env = self._env()
        log = open(self.log_file, "ab", buffering=0)
        try:
            return subprocess.Popen(
                argv, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                start_new_session=True, env=env, cwd=str(self.run_dir),
            )
        finally:
            log.close()

    def _kill(self, proc: subprocess.Popen | None = None, pid: int | None = None) -> None:
        target_pid = proc.pid if proc is not None else pid
        if not target_pid or not _pid_alive(target_pid):
            return
        cmd = _cmdline(target_pid)
        if "hiddify" not in cmd.lower():
            return  # safeguard: never kill an unrelated process
        if proc is None and str(self.work_dir) not in cmd:
            return  # stale pid file pointing at another Hiddify instance
        try:
            pgid = os.getpgid(target_pid)
            if pgid == target_pid:
                os.killpg(pgid, signal.SIGTERM)
            else:
                os.kill(target_pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            return
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if not _pid_alive(target_pid):
                return
            time.sleep(0.2)
        try:
            pgid = os.getpgid(target_pid)
            if pgid == target_pid:
                os.killpg(pgid, signal.SIGKILL)
            else:
                os.kill(target_pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass

    def _health(self, timeout: int | None = None) -> tuple[bool, float | None]:
        cli = self.cli_path()
        if not cli:
            return False, None
        start = self.clock()
        result = self.runner.run(
            [cli, "-D", str(self.run_dir), "health", "--http",
             "--proxy", f"socks://127.0.0.1:{self.config.hiddify.mixed_port}",
             HEALTH_URL, "--timeout", f"{timeout or 8}s"],
            timeout=(timeout or 8) + 3,
        )
        elapsed = round((self.clock() - start) * 1000, 1)
        return result.ok, elapsed if result.ok else None

    def test_candidates(self, candidates: list[Candidate] | None = None) -> list[Candidate]:
        candidates = candidates or self.ensure_candidates()
        cli = self.cli_path()
        if not cli:
            raise HiddifyError("hiddify_cli_missing",
                               "HiddifyCli was not found. Install Hiddify or set hiddify.cli_path.")
        info = self.detect(use_cache=False)
        if info["port_conflict"]:
            ports = ", ".join(str(p) for p in info["conflict_ports"])
            raise HiddifyError(
                "hiddify_port_conflict",
                f"Port(s) {ports} are already in use (the Hiddify desktop app is running). "
                "LNCC will not stop it. Close Hiddify manually, or install a hiddify-core "
                "CLI build that allows custom ports, then retry.",
            )
        results: list[Candidate] = []
        for candidate in candidates[: self.config.hiddify.max_candidates]:
            proc: subprocess.Popen | None = None
            try:
                proc = self._spawn([
                    cli, "-D", str(self.run_dir), "run", "-c", candidate.path,
                    "--in-proxy-port", str(self.config.hiddify.mixed_port),
                    "--web-port", str(self.config.hiddify.web_port), "--disable-color",
                ])
                if not self._wait_port(self.config.hiddify.mixed_port, 10):
                    candidate.error = "proxy port did not open"
                    results.append(candidate)
                    continue
                ok, latency = self._health(timeout=8)
                candidate.ok = ok
                candidate.latency_ms = latency
                if not ok:
                    candidate.error = "connectivity test failed"
                results.append(candidate)
            except OSError as exc:
                candidate.error = str(exc)[:200]
                results.append(candidate)
            finally:
                self._kill(proc)
                # Let the port be released before the next candidate.
                for _ in range(20):
                    if not _port_open(self.config.hiddify.mixed_port):
                        break
                    self.sleep(0.25)
        return results

    def select_best(self, refresh: bool = False) -> dict[str, Any]:
        if refresh:
            self.refresh_subscription()
        candidates = self.ensure_candidates()
        results = self.test_candidates(candidates)
        working = [c for c in results if c.ok and c.latency_ms is not None]
        state = self.load_state()
        state.tested = [
            {"name": c.name, "latency_ms": c.latency_ms, "ok": c.ok, "error": c.error}
            for c in results
        ]
        if not working:
            state.last_error = "no working Hiddify config found"
            self._save_state(state)
            raise HiddifyError("no_working_config",
                               "Every tested Hiddify config failed the connectivity test.")
        best = min(working, key=lambda c: c.latency_ms or 1e18)
        state.selected_config = best.name
        state.selected_path = best.path
        state.latency_ms = best.latency_ms
        state.selected_at = int(time.time())
        state.last_error = None
        self._save_state(state)
        return {"selected": best.name, "latency_ms": best.latency_ms,
                "tested": state.tested}

    # ----------------------------------------------------------------- start
    def start(self, refresh: bool = False) -> dict[str, Any]:
        state = self.load_state()
        if state.running and _pid_alive(state.pid):
            return self.status()
        cli = self.cli_path()
        if not cli:
            raise HiddifyError("hiddify_cli_missing",
                               "HiddifyCli was not found. Install Hiddify or set hiddify.cli_path.")
        info = self.detect(use_cache=False)
        if info["port_conflict"]:
            ports = ", ".join(str(p) for p in info["conflict_ports"])
            raise HiddifyError(
                "hiddify_port_conflict",
                f"Port(s) {ports} are in use by the running Hiddify app. LNCC never stops it "
                "automatically. Close Hiddify and retry, or use a CLI build with custom ports.",
            )
        if refresh or not state.selected_path or not Path(state.selected_path).is_file() \
                or not state.selected_at or time.time() - state.selected_at > 6 * 3600:
            do_refresh = (refresh or not state.selected_at
                          or time.time() - state.selected_at > 6 * 3600) \
                and bool(self.config.hiddify.subscription_url)
            self.select_best(refresh=do_refresh)
            state = self.load_state()
        if not state.selected_path:
            raise HiddifyError("no_config_selected", "No Hiddify config has been selected")
        argv = [
            cli, "-D", str(self.run_dir), "run", "-c", state.selected_path,
            "--in-proxy-port", str(self.config.hiddify.mixed_port),
            "--web-port", str(self.config.hiddify.web_port), "--disable-color",
        ]
        if self.config.hiddify.router_mode:
            argv.append("--router")
        try:
            proc = self._spawn(argv)
        except OSError as exc:
            raise HiddifyError("start_failed", f"could not start Hiddify: {exc}") from exc
        self._process = proc
        self.pid_file.parent.mkdir(parents=True, exist_ok=True)
        self.pid_file.write_text(str(proc.pid))
        if not self._wait_port(self.config.hiddify.mixed_port, 12):
            self._kill(proc)
            state.last_error = "Hiddify proxy port did not open"
            self._save_state(state)
            raise HiddifyError("start_failed", "Hiddify did not open its proxy port. Check the log.")
        ok, _ = self._health(timeout=8)
        if not ok:
            self._kill(proc)
            state.last_error = "Hiddify started but the connectivity test failed"
            self._save_state(state)
            raise HiddifyError("health_failed", "Hiddify started but traffic did not pass the connectivity test.")
        state.running = True
        state.pid = proc.pid
        state.started_at = int(time.time())
        state.mixed_port = self.config.hiddify.mixed_port
        state.last_error = None
        self._save_state(state)
        self._health_cache = None
        return self.status()

    def stop(self) -> dict[str, Any]:
        state = self.load_state()
        pid = state.pid
        if pid:
            self._kill(pid=pid)
        self.pid_file.unlink(missing_ok=True)
        state.running = False
        state.pid = None
        state.started_at = None
        self._save_state(state)
        self._health_cache = None
        return self.status()

    # ---------------------------------------------------------------- status
    def status(self) -> dict[str, Any]:
        state = self.load_state()
        info = self.detect()
        alive = bool(state.pid and _pid_alive(state.pid))
        connected = False
        latency = state.latency_ms
        now = self.clock()
        if alive and (self._health_cache is None or now - self._health_cache[0] > 5):
            ok, health_latency = self._health(timeout=4)
            self._health_cache = (now, ok)
            if ok and health_latency is not None:
                latency = health_latency
        if alive and self._health_cache is not None:
            connected = self._health_cache[1]
        return {
            "running": alive,
            "connected": connected,
            "selected_config": state.selected_config,
            "latency_ms": latency,
            "started_at": state.started_at,
            "uptime_seconds": int(time.time()) - state.started_at if alive and state.started_at else None,
            "tested": state.tested,
            "last_error": state.last_error,
            "mixed_port": self.config.hiddify.mixed_port,
            "web_port": self.config.hiddify.web_port,
            **info,
        }
