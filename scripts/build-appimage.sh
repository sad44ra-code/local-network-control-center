#!/usr/bin/env bash
# Build the LNCC AppImage (installer + launcher).
#
# Requires: rsvg-convert (librsvg), appimagetool, curl/network only if you let
# it download appimagetool.
#
#   ./scripts/build-appimage.sh
#   APPIMAGETOOL=/path/to/appimagetool ./scripts/build-appimage.sh
#
# The resulting file is dist/LNCC-<version>-x86_64.AppImage
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname -- "$SCRIPT_DIR")"
cd "$PROJECT_DIR"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' lncc/__init__.py)"
ARCH="${ARCH:-x86_64}"
OUT="$PROJECT_DIR/dist/LNCC-$VERSION-$ARCH.AppImage"
WORK="$(mktemp -d /tmp/lncc-appimage.XXXXXX)"
APPDIR="$WORK/LNCC.AppDir"
trap 'rm -rf "$WORK"' EXIT

say() { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m[x]\033[0m %s\n' "$*" >&2; exit 1; }

command -v rsvg-convert >/dev/null || die "rsvg-convert not found (pacman -S librsvg)"
TOOL="${APPIMAGETOOL:-$(command -v appimagetool || true)}"
if [[ -z "$TOOL" || ! -x "$TOOL" ]]; then
  die "appimagetool not found. Download it from https://github.com/AppImage/appimagetool/releases (continuous) and set APPIMAGETOOL=/path/to/appimagetool"
fi

say "Building AppDir for LNCC $VERSION"
mkdir -p "$APPDIR/usr/share/lncc" "$PROJECT_DIR/dist"
tar -cf - \
  --exclude=.git --exclude=.venv --exclude=var --exclude=dist \
  --exclude=__pycache__ --exclude=.pytest_cache --exclude=.ruff_cache \
  --exclude='*.pyc' --exclude='*.zip' --exclude=config/lncc.toml \
  . | tar -C "$APPDIR/usr/share/lncc" -xf -

sed "s/^VERSION=.*/VERSION=\"$VERSION\"/" packaging/appimage/AppRun > "$APPDIR/AppRun"
chmod 755 "$APPDIR/AppRun"
cp packaging/appimage/lncc.desktop "$APPDIR/lncc.desktop"
rsvg-convert -w 256 -h 256 assets/lncc.svg -o "$APPDIR/lncc.png"
cp assets/lncc.svg "$APPDIR/lncc.svg"
cp "$APPDIR/lncc.png" "$APPDIR/.DirIcon"

say "Running appimagetool"
rm -f "$OUT"
ARCH="$ARCH" "$TOOL" --appimage-extract-and-run "$APPDIR" "$OUT" 2>&1 | tail -5
chmod 755 "$OUT"
say "Built: $OUT"
sha256sum "$OUT"
