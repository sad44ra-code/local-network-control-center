#!/usr/bin/env bash
# Build a clean source archive for GitHub (excludes secrets, venv, DB, logs).
set -euo pipefail
cd "$(dirname -- "$0")/.."
NAME="local-network-control-center"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' lncc/__init__.py)"
OUT="${1:-$PWD/dist/$NAME-$VERSION.zip}"
mkdir -p "$(dirname "$OUT")"
rm -f "$OUT"
python3 - "$OUT" <<'PY'
import fnmatch
import sys
import zipfile
from pathlib import Path

out = Path(sys.argv[1])
root = Path.cwd()
exclude_dirs = {".venv", "venv", "var", "dist", "build", ".git", "__pycache__",
                ".pytest_cache", ".ruff_cache", "node_modules"}
exclude_names = {"lncc.toml", "session-secret", "psk"}
exclude_patterns = ["*.zip", "*.pyc", "*.db", "*.db-wal", "*.db-shm", "*.sqlite",
                    "*.log", "*.egg-info", "*.egg-info/*"]

def excluded(rel: Path) -> bool:
    if any(part in exclude_dirs for part in rel.parts):
        return True
    if rel.name in exclude_names:
        return True
    return any(fnmatch.fnmatch(str(rel), pattern) or fnmatch.fnmatch(rel.name, pattern)
               for pattern in exclude_patterns)

count = 0
with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if path.is_dir() or excluded(rel):
            continue
        zf.write(path, rel)
        count += 1
print(f"{out} ({count} files)")
PY
