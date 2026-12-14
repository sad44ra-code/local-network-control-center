#!/usr/bin/env bash
# Source-tree launcher: starts the local LNCC dashboard if needed and opens it.
# Used by the desktop shortcut; no root privileges are required.
#
# Options: --no-open  --stop  --status
set -u

PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG="${LNCC_CONFIG:-$PROJECT_DIR/config/lncc.toml}"
URL="${LNCC_URL:-http://127.0.0.1:8787/}"
PY="$PROJECT_DIR/.venv/bin/python"
STATE_DIR="$PROJECT_DIR/var"
LOG="$STATE_DIR/launcher.log"
PIDFILE="$STATE_DIR/web.pid"
RUNTIME_DIR="${XDG_RUNTIME_DIR:-/tmp}/lncc-dev"
LOCK="$RUNTIME_DIR/launcher.lock"

OPEN=1
ACTION="open"
for arg in "$@"; do
  case "$arg" in
    --no-open) OPEN=0 ;;
    --stop) ACTION="stop" ;;
    --status) ACTION="status" ;;
    -h|--help) echo "usage: $0 [--no-open|--stop|--status]"; exit 0 ;;
  esac
done

notify() {
  local title="$1" message="$2" urgency="${3:-normal}"
  if command -v notify-send >/dev/null 2>&1; then
    notify-send -u "$urgency" -a LNCC "$title" "$message" >/dev/null 2>&1 || true
  elif command -v kdialog >/dev/null 2>&1; then
    kdialog --title "$title" --passivepopup "$message" 5 >/dev/null 2>&1 || true
  fi
}

fail() {
  notify "LNCC" "$1" critical
  printf 'LNCC: %s\n' "$1" >&2
  if command -v kdialog >/dev/null 2>&1; then
    kdialog --title "LNCC" --error "$1" >/dev/null 2>&1 || true
  fi
  exit 1
}

healthy() {
  command -v curl >/dev/null 2>&1 && curl -fsS --max-time 1 "${URL%/}/healthz" >/dev/null 2>&1
}

port_busy() {
  (exec 3<>/dev/tcp/127.0.0.1/8787) >/dev/null 2>&1
}

open_browser() {
  if command -v firefox >/dev/null 2>&1; then
    nohup firefox "$URL" 9>&- >/dev/null 2>&1 &
  elif command -v flatpak >/dev/null 2>&1 && flatpak info org.mozilla.firefox >/dev/null 2>&1; then
    nohup flatpak run org.mozilla.firefox "$URL" 9>&- >/dev/null 2>&1 &
  elif command -v chromium >/dev/null 2>&1; then
    nohup chromium "$URL" 9>&- >/dev/null 2>&1 &
  else
    nohup xdg-open "$URL" 9>&- >/dev/null 2>&1 &
  fi
}

mkdir -p "$STATE_DIR" "$RUNTIME_DIR"
exec 9>"$LOCK"
flock -w 30 9 2>/dev/null || true

case "$ACTION" in
  status)
    if healthy; then echo "running: $URL"; else echo "stopped"; fi
    exit 0
    ;;
  stop)
    if [[ -f "$PIDFILE" ]]; then
      pid="$(cat "$PIDFILE" 2>/dev/null || true)"
      if [[ -n "$pid" ]] && [[ -r "/proc/$pid/cmdline" ]] && tr '\0' ' ' <"/proc/$pid/cmdline" | grep -q 'lncc'; then
        kill "$pid" 2>/dev/null || true
        for _ in $(seq 1 20); do
          healthy || break
          sleep 0.25
        done
      fi
      rm -f "$PIDFILE"
      notify "LNCC" "Dashboard stopped."
    else
      notify "LNCC" "Dashboard was not started by this shortcut."
    fi
    exit 0
    ;;
esac

if ! healthy; then
  [[ -x "$PY" ]] || fail "Python environment not found at $PY. Run the project setup first."
  [[ -f "$CONFIG" ]] || fail "Configuration not found at $CONFIG."
  if port_busy; then
    fail "Port 8787 is already in use by something else (not the LNCC dashboard)."
  fi
  nohup "$PY" -m lncc.cli serve --config "$CONFIG" 9>&- >>"$LOG" 2>&1 &
  echo $! >"$PIDFILE"
  for _ in $(seq 1 50); do
    healthy && break
    sleep 0.5
  done
fi

healthy || fail "The dashboard did not start. See $LOG"

# Release the launcher lock before opening the browser (children must not
# inherit a held lock).
flock -u 9 2>/dev/null || true
if [[ "$OPEN" -eq 1 ]]; then
  open_browser
fi
