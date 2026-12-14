"""Shared pytest fixtures. Every test runs against temporary directories."""

from __future__ import annotations

from pathlib import Path

import pytest

from lncc.config import Config
from lncc.db import Database


@pytest.fixture
def oui_file(tmp_path: Path) -> Path:
    path = tmp_path / "oui.txt"
    path.write_text(
        "OUI/MA-L Organization\n\n"
        "28-6F-B9   (hex)\t\tNokia Shanghai Bell Co., Ltd.\n"
        "286FB9     (base 16)\t\tNokia Shanghai Bell Co., Ltd.\n\n"
        "60-E3-27   (hex)\t\tTP-LINK TECHNOLOGIES CO.,LTD.\n"
        "60E327     (base 16)\t\tTP-LINK TECHNOLOGIES CO.,LTD.\n"
    )
    return path


@pytest.fixture
def make_config(tmp_path: Path, oui_file: Path):
    def _make(**overrides) -> Config:
        server = {"bind": "127.0.0.1", "port": 8787}
        server.update(overrides.pop("server", {}))
        paths = {
            "db_path": str(tmp_path / "lncc.db"),
            "helper_socket": str(tmp_path / "run" / "helper.sock"),
            "state_dir": str(tmp_path / "state"),
            "hotspot_dir": str(tmp_path / "hotspot"),
            "backup_dir": str(tmp_path / "backups"),
            "oui_file": str(oui_file),
        }
        paths.update(overrides.pop("paths", {}))
        hotspot = {
            "interface": "auto", "ssid": "Test-Hotspot", "security": "wpa2",
            "subnet": "10.42.0.0/24", "gateway": "10.42.0.1",
            "dhcp_start": "10.42.0.100", "dhcp_end": "10.42.0.200",
        }
        hotspot.update(overrides.pop("hotspot", {}))
        helper = {"allowed_uids": [1000]}
        helper.update(overrides.pop("helper", {}))

        def table(name: str, values: dict) -> str:
            lines = [f"[{name}]"]
            for key, value in values.items():
                if isinstance(value, bool):
                    rendered = "true" if value else "false"
                elif isinstance(value, (int, float)):
                    rendered = str(value)
                elif isinstance(value, list):
                    rendered = "[" + ", ".join(str(v) for v in value) + "]"
                else:
                    rendered = '"' + str(value).replace('"', '\\"') + '"'
                lines.append(f"{key} = {rendered}")
            return "\n".join(lines) + "\n"

        text = table("server", server) + table("paths", paths) + table("hotspot", hotspot) \
            + table("helper", helper) + table("monitoring", {"sample_interval_seconds": 0.5})
        if "hiddify" in overrides:
            text += table("hiddify", overrides.pop("hiddify"))
        path = tmp_path / "lncc.toml"
        path.write_text(text)
        return Config.load(path)
    return _make


@pytest.fixture
def config(make_config) -> Config:
    return make_config()


@pytest.fixture
def db(config: Config) -> Database:
    return Database(config.paths.db_path)
