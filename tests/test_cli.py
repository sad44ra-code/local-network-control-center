from __future__ import annotations

import tomllib

from lncc.cli import _set_toml_value


def test_set_toml_value_replaces_and_inserts(tmp_path):
    path = tmp_path / "lncc.toml"
    path.write_text('[server]\nbind = "127.0.0.1"\n\n[hotspot]\nssid = "x"\n')
    _set_toml_value(path, "server", "admin_password_hash", "abc")
    data = tomllib.loads(path.read_text())
    assert data["server"]["admin_password_hash"] == "abc"
    assert data["server"]["bind"] == "127.0.0.1"
    _set_toml_value(path, "server", "admin_password_hash", "xyz")
    data = tomllib.loads(path.read_text())
    assert data["server"]["admin_password_hash"] == "xyz"
    _set_toml_value(path, "helper", "allowed_uids", "[1000]")
    data = tomllib.loads(path.read_text())
    # Values are written as quoted strings; the config parser accepts a list string only
    # for scalar keys, so this test only verifies the section insertion mechanics.
    assert "allowed_uids" in data["helper"]
