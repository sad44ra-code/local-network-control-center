#!/usr/bin/env bash
# LNCC installer for Arch Linux + KDE Plasma.
#
# Run as your desktop user (sudo will be used for system steps):
#   ./scripts/install.sh
#
# Options: --yes --no-start --dry-run --enable-linger
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname -- "$SCRIPT_DIR")"
ASSUME_YES=0
NO_START=0
DRY_RUN=0
ENABLE_LINGER=0

for arg in "$@"; do
  case "$arg" in
    --yes|-y) ASSUME_YES=1 ;;
    --no-start) NO_START=1 ;;
    --dry-run) DRY_RUN=1 ;;
    --enable-linger) ENABLE_LINGER=1 ;;
    -h|--help)
      sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'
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
  if [[ -n "${SUDO_USER:-}" ]]; then
    TARGET_USER="$SUDO_USER"
  elif [[ -n "${PKEXEC_UID:-}" ]]; then
    # Started from the AppImage through pkexec: PKEXEC_UID is the desktop user.
    TARGET_USER="$(getent passwd "$PKEXEC_UID" | cut -d: -f1 || true)"
    [[ -n "$TARGET_USER" ]] || die "cannot resolve PKEXEC_UID=$PKEXEC_UID to a user"
  else
    die "Run this installer as your desktop user (it will use sudo when needed), not as root."
  fi
else
  TARGET_USER="$USER"
fi
TARGET_UID="$(id -u "$TARGET_USER")"
TARGET_GROUP="$(id -gn "$TARGET_USER")"
TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
[[ -n "$TARGET_HOME" ]] || die "cannot determine home directory for $TARGET_USER"

if [[ $EUID -eq 0 ]]; then SUDO=(); else SUDO=(sudo); fi
run_root() { run "${SUDO[@]}" "$@"; }

confirm() {
  [[ $ASSUME_YES -eq 1 || $DRY_RUN -eq 1 ]] && return 0
  read -r -p "$1 [y/N] " reply
  [[ "$reply" =~ ^[Yy]$ ]]
}

as_user() {
  if [[ $EUID -eq $TARGET_UID ]]; then
    "$@"
  else
    runuser -u "$TARGET_USER" -- env XDG_RUNTIME_DIR="/run/user/$TARGET_UID" "$@"
  fi
}

say "LNCC installer · user=$TARGET_USER uid=$TARGET_UID group=$TARGET_GROUP${DRY_RUN:+ dry-run=$DRY_RUN}"
[[ $DRY_RUN -eq 1 ]] && warn "DRY RUN: no changes will be made."

if [[ -r /etc/os-release ]]; then . /etc/os-release; else ID=unknown; fi
if [[ "${ID:-}" != "arch" && "${ID_LIKE:-}" != *arch* ]]; then
  warn "Arch Linux is the primary target (detected: ${ID:-unknown}). Installing best-effort on this systemd Linux."
fi

# ---------------------------------------------------------------- dependencies
if command -v pacman >/dev/null 2>&1; then
  PKG_MGR=pacman
  REQUIRED_PKGS=(hostapd dnsmasq iw nftables iproute2 networkmanager hwdata xdg-utils libnotify)
  pkg_installed() { pacman -Q "$1" >/dev/null 2>&1; }
  install_pkgs() {
    if [[ $ASSUME_YES -eq 1 ]]; then run_root pacman -S --needed --noconfirm "$@"
    else run_root pacman -S --needed "$@"; fi
  }
elif command -v apt-get >/dev/null 2>&1; then
  PKG_MGR=apt
  REQUIRED_PKGS=(hostapd dnsmasq iw nftables iproute2 network-manager hwdata xdg-utils libnotify-bin)
  pkg_installed() { dpkg -s "$1" >/dev/null 2>&1; }
  install_pkgs() {
    run_root apt-get update
    run_root env DEBIAN_FRONTEND=noninteractive apt-get install -y "$@"
  }
elif command -v dnf >/dev/null 2>&1; then
  PKG_MGR=dnf
  REQUIRED_PKGS=(hostapd dnsmasq iw nftables iproute NetworkManager hwdata xdg-utils libnotify)
  pkg_installed() { rpm -q "$1" >/dev/null 2>&1; }
  install_pkgs() { run_root dnf install -y "$@"; }
else
  PKG_MGR=none
  warn "No supported package manager (pacman/apt/dnf). Install these yourself: hostapd dnsmasq iw nftables iproute2 NetworkManager hwdata xdg-utils libnotify"
fi
if [[ $PKG_MGR != none ]]; then
  MISSING=()
  for pkg in "${REQUIRED_PKGS[@]}"; do
    pkg_installed "$pkg" || MISSING+=("$pkg")
  done
  if ((${#MISSING[@]})); then
    say "Missing packages (${PKG_MGR}): ${MISSING[*]}"
    if confirm "Install them with ${PKG_MGR}?"; then
      install_pkgs "${MISSING[@]}"
    else
      warn "Continuing without them; hotspot/Hiddify features may be unavailable until installed."
    fi
  fi
fi
command -v python3 >/dev/null || die "python3 is required (install it with your package manager)"
command -v systemctl >/dev/null || die "systemd is required"

# --------------------------------------------------------------------- backup
STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP_DIR="/var/backups/lncc-$STAMP"
say "Backing up existing LNCC files to $BACKUP_DIR"
run_root install -d -m 0750 "$BACKUP_DIR"
for path in /etc/lncc/lncc.toml /etc/systemd/system/lncc-helper.service \
            /usr/share/applications/lncc.desktop /usr/share/icons/hicolor/scalable/apps/lncc.svg \
            /usr/local/bin/lncc-open /usr/local/bin/lncc-admin; do
  if [[ -e "$path" ]]; then
    run_root cp -a --parents "$path" "$BACKUP_DIR"
  fi
done
if [[ -d "$TARGET_HOME/.config/systemd/user" ]]; then
  run_root cp -a --parents "$TARGET_HOME/.config/systemd/user/lncc-web.service" "$BACKUP_DIR" 2>/dev/null || true
fi

# ------------------------------------------------------------- install files
say "Installing application into /opt/lncc"
run_root install -d -m 0755 /opt/lncc
if command -v rsync >/dev/null 2>&1; then
  run_root rsync -a --delete \
    --exclude '.git' --exclude '.venv' --exclude 'var' --exclude '__pycache__' \
    --exclude '*.pyc' --exclude '.pytest_cache' --exclude '*.zip' \
    "$PROJECT_DIR/" /opt/lncc/
else
  run_root find /opt/lncc -mindepth 1 -maxdepth 1 -exec rm -rf {} +
  run_root cp -a "$PROJECT_DIR/." /opt/lncc/
  run_root rm -rf /opt/lncc/.venv /opt/lncc/var /opt/lncc/.git
fi

say "Creating Python virtual environment"
if [[ ! -x /opt/lncc/venv/bin/python ]]; then
  run_root python3 -m venv /opt/lncc/venv
fi
run_root /opt/lncc/venv/bin/pip install --quiet --upgrade pip
run_root /opt/lncc/venv/bin/pip install --quiet /opt/lncc
run_root ln -sf /opt/lncc/venv/bin/lncc /usr/local/bin/lncc
run_root install -m 0755 "$PROJECT_DIR/bin/lncc-open" /usr/local/bin/lncc-open
run_root install -m 0755 "$PROJECT_DIR/bin/lncc-admin" /usr/local/bin/lncc-admin

# ------------------------------------------------------------------- config
say "Configuring /etc/lncc"
run_root install -d -m 0750 -o root -g "$TARGET_GROUP" /etc/lncc
if [[ -e /etc/lncc/lncc.toml ]]; then
  warn "Existing /etc/lncc/lncc.toml kept (backup above). Ensure helper.allowed_uids contains $TARGET_UID and helper.socket_group is $TARGET_GROUP."
else
  run_root install -m 0640 -o root -g "$TARGET_GROUP" "$PROJECT_DIR/config/lncc.example.toml" /etc/lncc/lncc.toml
  if [[ $DRY_RUN -eq 0 ]]; then
    sed -i "s/^allowed_uids = .*/allowed_uids = [$TARGET_UID]/" /etc/lncc/lncc.toml
    sed -i "s/^socket_group = .*/socket_group = \"$TARGET_GROUP\"/" /etc/lncc/lncc.toml
  fi
fi
run_root install -d -m 0750 -o "$TARGET_USER" -g "$TARGET_GROUP" /var/lib/lncc

# -------------------------------------------------------------------- units
say "Installing systemd units"
run_root install -m 0644 "$PROJECT_DIR/systemd/lncc-helper.service" /etc/systemd/system/lncc-helper.service
run_root systemctl daemon-reload
run_root systemctl enable lncc-helper.service
run_root install -d -m 0755 -o "$TARGET_USER" -g "$TARGET_GROUP" "$TARGET_HOME/.config/systemd/user"
run_root install -m 0644 -o "$TARGET_USER" -g "$TARGET_GROUP" \
  "$PROJECT_DIR/systemd/lncc-web.service" "$TARGET_HOME/.config/systemd/user/lncc-web.service"
if [[ $DRY_RUN -eq 0 ]]; then
  as_user systemctl --user daemon-reload
  as_user systemctl --user enable lncc-web.service
fi

# ------------------------------------------------------------- desktop entry
say "Installing desktop shortcut and icon"
run_root install -d -m 0755 /usr/share/applications /usr/share/icons/hicolor/scalable/apps
run_root install -m 0644 "$PROJECT_DIR/desktop/lncc.desktop" /usr/share/applications/lncc.desktop
run_root install -m 0644 "$PROJECT_DIR/assets/lncc.svg" /usr/share/icons/hicolor/scalable/apps/lncc.svg
command -v update-desktop-database >/dev/null && run_root update-desktop-database -q /usr/share/applications || true
command -v gtk-update-icon-cache >/dev/null && run_root gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true

# -------------------------------------------------------------------- start
if [[ $ENABLE_LINGER -eq 1 ]]; then
  say "Enabling lingering so the dashboard runs without an open session"
  run_root loginctl enable-linger "$TARGET_USER"
fi
if [[ $NO_START -eq 0 ]]; then
  say "Starting services"
  run_root systemctl restart lncc-helper.service
  if [[ $DRY_RUN -eq 0 ]]; then
    as_user systemctl --user restart lncc-web.service
    for _ in $(seq 1 30); do
      if curl -fsS --max-time 1 http://127.0.0.1:8787/healthz >/dev/null 2>&1; then break; fi
      sleep 0.5
    done
  fi
else
  say "Services installed but not started (--no-start)."
fi

cat <<EOF

$(say "Done.")
  Dashboard:   http://127.0.0.1:8787/
  Config:      /etc/lncc/lncc.toml
  Backups:     $BACKUP_DIR
  Helper:      systemctl status lncc-helper
  Web service: systemctl --user status lncc-web
  Launcher:    lncc-open (desktop shortcut "Local Network Control Center")

Next steps:
  * Set an admin password (recommended): sudo lncc set-password
  * If you want the dashboard to run headless: sudo loginctl enable-linger $TARGET_USER
  * Open the Hotspot page to check AP hardware availability.
EOF
