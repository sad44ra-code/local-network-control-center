#!/usr/bin/env bash
# LNCC uninstaller. Keeps configuration and history unless --purge is given.
# Options: --purge --yes --dry-run
set -euo pipefail

PURGE=0
ASSUME_YES=0
DRY_RUN=0
for arg in "$@"; do
  case "$arg" in
    --purge) PURGE=1 ;;
    --yes|-y) ASSUME_YES=1 ;;
    --dry-run) DRY_RUN=1 ;;
    -h|--help)
      sed -n '2,3p' "$0" | sed 's/^# \{0,1\}//'
      exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

say()  { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31m[x]\033[0m %s\n' "$*" >&2; exit 1; }

run() {
  echo "    + $*"
  if [[ $DRY_RUN -eq 0 ]]; then "$@"; fi
}

if [[ $EUID -eq 0 ]]; then
  [[ -n "${SUDO_USER:-}" ]] || die "Run as your desktop user, not root."
  TARGET_USER="$SUDO_USER"
else
  TARGET_USER="$USER"
fi
TARGET_UID="$(id -u "$TARGET_USER")"
TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
if [[ $EUID -eq 0 ]]; then SUDO=(); else SUDO=(sudo); fi
run_root() { run "${SUDO[@]}" "$@"; }
as_user() {
  if [[ $EUID -eq $TARGET_UID ]]; then "$@"; else
    runuser -u "$TARGET_USER" -- env XDG_RUNTIME_DIR="/run/user/$TARGET_UID" "$@"
  fi
}
confirm() {
  [[ $ASSUME_YES -eq 1 || $DRY_RUN -eq 1 ]] && return 0
  read -r -p "$1 [y/N] " reply
  [[ "$reply" =~ ^[Yy]$ ]]
}

if [[ $PURGE -eq 1 && $ASSUME_YES -eq 0 && $DRY_RUN -eq 0 ]]; then
  warn "This removes /etc/lncc AND the database in /var/lib/lncc."
  read -r -p "Really purge configuration and history? [y/N] " reply
  [[ "$reply" =~ ^[Yy]$ ]] || { echo "aborted"; exit 1; }
fi

say "Stopping hotspot/bypass cleanly (best effort)"
if command -v lncc >/dev/null 2>&1; then
  run lncc hotspot stop || warn "hotspot stop failed (it may not be running)"
fi

say "Stopping and removing services"
if [[ $DRY_RUN -eq 0 ]] && systemctl --user is-enabled lncc-web.service >/dev/null 2>&1; then
  as_user systemctl --user disable --now lncc-web.service || warn "could not stop user service"
else
  run systemctl --user disable --now lncc-web.service || true
fi
run_root systemctl disable --now lncc-helper.service || warn "helper was not running"
run_root rm -f /etc/systemd/system/lncc-helper.service
run_root rm -f "$TARGET_HOME/.config/systemd/user/lncc-web.service"
run_root systemctl daemon-reload
if [[ $DRY_RUN -eq 0 ]]; then as_user systemctl --user daemon-reload || true; fi

say "Removing application files"
run_root rm -rf /opt/lncc
run_root rm -f /usr/local/bin/lncc /usr/local/bin/lncc-open /usr/local/bin/lncc-admin
run_root rm -f /usr/share/applications/lncc.desktop
run_root rm -f /usr/share/icons/hicolor/scalable/apps/lncc.svg
command -v update-desktop-database >/dev/null && run_root update-desktop-database -q /usr/share/applications || true

if [[ $PURGE -eq 1 ]]; then
  say "Purging configuration and data"
  run_root rm -rf /etc/lncc /var/lib/lncc
else
  say "Kept /etc/lncc and /var/lib/lncc (use --purge to remove them)."
fi

say "Uninstall complete. NetworkManager and all other networking services were left untouched."
