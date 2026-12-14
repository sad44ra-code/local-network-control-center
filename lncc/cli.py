"""LNCC command line entry point: serve, helper, password and diagnostics."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import shutil
import sys
from pathlib import Path

from . import __version__
from .config import PROJECT_ROOT, Config, ConfigError
from .security import hash_password


def _config_path(args: argparse.Namespace) -> Path:
    if getattr(args, "config", None):
        return Path(args.config)
    return Path(os.environ.get("LNCC_CONFIG", "/etc/lncc/lncc.toml"))


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .main import create_app

    config = Config.load(_config_path(args))
    app = create_app(config)
    uvicorn.run(app, host=config.server.bind, port=config.server.port,
                proxy_headers=False, server_header=False, log_level=args.log_level)
    return 0


def cmd_helper(args: argparse.Namespace) -> int:
    from .helper.server import main as helper_main
    if getattr(args, "config", None):
        os.environ["LNCC_CONFIG"] = str(Path(args.config))
    return helper_main()


def _set_toml_value(path: Path, section: str, key: str, value: str) -> None:
    text = path.read_text()
    lines = text.splitlines()
    in_section = False
    section_found = False
    replaced = False
    insert_at: int | None = None
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if in_section and insert_at is None and not replaced:
                insert_at = idx
            in_section = stripped == f"[{section}]"
            if in_section:
                section_found = True
                insert_at = idx + 1
            continue
        if in_section and re.match(rf"^{re.escape(key)}\s*=", stripped):
            indent = line[: len(line) - len(line.lstrip())]
            lines[idx] = f'{indent}{key} = "{value}"'
            replaced = True
            break
    if not replaced:
        new_line = f'{key} = "{value}"'
        if section_found and insert_at is not None:
            lines.insert(insert_at, new_line)
        else:
            if lines and lines[-1].strip():
                lines.append("")
            lines.extend([f"[{section}]", new_line])
    path.write_text("\n".join(lines) + "\n")


def cmd_set_password(args: argparse.Namespace) -> int:
    path = _config_path(args)
    if not path.is_file():
        print(f"Configuration file not found: {path}", file=sys.stderr)
        print("Run 'sudo lncc init-config' first.", file=sys.stderr)
        return 2
    first = getpass.getpass("New admin password: ")
    second = getpass.getpass("Repeat password: ")
    if first != second:
        print("Passwords do not match.", file=sys.stderr)
        return 1
    if len(first) < 8:
        print("Password must be at least 8 characters.", file=sys.stderr)
        return 1
    encoded = hash_password(first)
    backup = path.with_suffix(path.suffix + ".bak")
    shutil.copy2(path, backup)
    try:
        _set_toml_value(path, "server", "admin_password_hash", encoded)
    except PermissionError:
        print(f"Cannot write {path}. Run with sudo.", file=sys.stderr)
        return 1
    print(f"Admin password updated in {path} (backup: {backup}).")
    print("Restart the dashboard service to apply it.")
    return 0


def cmd_init_config(args: argparse.Namespace) -> int:
    target = _config_path(args)
    if target.exists() and not args.force:
        print(f"{target} already exists. Use --force to overwrite (a backup is kept).", file=sys.stderr)
        return 1
    example = PROJECT_ROOT / "config" / "lncc.example.toml"
    if not example.is_file():
        print(f"Example config not found: {example}", file=sys.stderr)
        return 2
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        shutil.copy2(target, target.with_suffix(target.suffix + ".bak"))
    shutil.copy2(example, target)
    os.chmod(target, 0o640)
    print(f"Configuration written to {target}")
    print("Edit it, then run: sudo lncc set-password")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    from .helper.client import HelperClient, HelperError

    config = Config.load(_config_path(args))
    client = HelperClient(config.paths.helper_socket, timeout=3)
    print(f"LNCC {__version__} · config {config.path}")
    print(f"helper socket: {config.paths.helper_socket}")
    if not client.available():
        print("helper: not running")
        return 1
    try:
        data = client.call("system.info")
    except HelperError as exc:
        print(f"helper: error - {exc}")
        return 1
    print(f"helper: running (uid {data.get('euid')})")
    tools = data.get("tools", {})
    print("tools: " + ", ".join(f"{k}={'ok' if v else 'missing'}" for k, v in tools.items()))
    caps = data.get("ap_capabilities", [])
    print(f"AP-capable interfaces: {', '.join(c['interface'] for c in caps if c.get('supports_ap')) or 'none'}")
    h = data.get("hiddify", {})
    print(f"Hiddify: installed={h.get('installed')} desktop_running={h.get('desktop_app_running')} port_conflict={h.get('port_conflict')}")
    return 0


def cmd_version(args: argparse.Namespace) -> int:
    print(f"lncc {__version__}")
    return 0


def _helper_for(config_path: str | None):
    from .helper.client import HelperClient
    config = Config.load(_config_path(argparse.Namespace(config=config_path)))
    return HelperClient(config.paths.helper_socket, timeout=300)


def _print_json(data) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def cmd_hotspot(args: argparse.Namespace) -> int:
    client = _helper_for(args.config)
    if args.action == "status":
        _print_json(client.call("hotspot.status"))
    elif args.action == "start":
        _print_json(client.call("hotspot.start", timeout=180))
    elif args.action == "stop":
        _print_json(client.call("hotspot.stop", timeout=180))
    elif args.action == "qr":
        data = client.call("hotspot.qr")
        print(data["payload"])
    return 0


def cmd_bypass(args: argparse.Namespace) -> int:
    client = _helper_for(args.config)
    if args.action == "status":
        _print_json(client.call("bypass.status"))
    elif args.action == "start":
        _print_json(client.call("bypass.start", timeout=600, refresh=args.refresh))
    elif args.action == "stop":
        _print_json(client.call("bypass.stop", timeout=120))
    elif args.action == "refresh":
        _print_json(client.call("bypass.refresh", timeout=600))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lncc", description="Local Network Control Center")
    parser.add_argument("--version", action="version", version=f"lncc {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the local web dashboard")
    serve.add_argument("--config")
    serve.add_argument("--log-level", default="info")
    serve.set_defaults(func=cmd_serve)

    helper = sub.add_parser("helper", help="run the privileged helper (root)")
    helper.add_argument("--config")
    helper.set_defaults(func=cmd_helper)

    pwd = sub.add_parser("set-password", help="set or change the dashboard admin password")
    pwd.add_argument("--config")
    pwd.set_defaults(func=cmd_set_password)

    init = sub.add_parser("init-config", help="install an example configuration")
    init.add_argument("--config")
    init.add_argument("--force", action="store_true")
    init.set_defaults(func=cmd_init_config)

    status = sub.add_parser("status", help="show helper and hardware status")
    status.add_argument("--config")
    status.set_defaults(func=cmd_status)

    hotspot = sub.add_parser("hotspot", help="control the Wi-Fi hotspot via the helper")
    hotspot.add_argument("action", choices=["status", "start", "stop", "qr"])
    hotspot.add_argument("--config")
    hotspot.set_defaults(func=cmd_hotspot)

    bypass = sub.add_parser("bypass", help="control Filtering Bypass Mode")
    bypass.add_argument("action", choices=["status", "start", "stop", "refresh"])
    bypass.add_argument("--refresh", action="store_true", help="refresh subscription before start")
    bypass.add_argument("--config")
    bypass.set_defaults(func=cmd_bypass)

    version = sub.add_parser("version", help="print version")
    version.set_defaults(func=cmd_version)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
