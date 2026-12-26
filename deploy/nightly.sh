#!/usr/bin/env bash
# Nightly backtest + safe Sunday retrain, on the always-on server.
#   ./deploy/nightly.sh on [btc,eth]   every night at 09:20 UTC (3:20 or 4:20 am Central); retrain check on Sundays
#   ./deploy/nightly.sh now            run it right now
#   ./deploy/nightly.sh show           the last results
#   ./deploy/nightly.sh off            stop it (your data stays)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
UNITS="$HOME/.config/systemd/user"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
cd "$ROOT"
case "${1:-show}" in
  on)
    COINS="$(echo "${2:-btc}" | tr 'A-Z' 'a-z' | tr -d ' ')"
    [[ "$COINS" =~ ^[a-z,]+$ ]] || { echo "Coins look like: btc,eth"; exit 1; }
    mkdir -p "$UNITS"
    cat > "$UNITS/s33k3r-nightly.service" <<EOF
[Unit]
Description=s33k3r nightly backtest (and a checked retrain on Sundays)

[Service]
Type=oneshot
WorkingDirectory=$ROOT
ExecStart=$PY -m s33k3r.nightly --coins $COINS --retrain-on-sunday
Nice=15
IOSchedulingClass=idle
MemoryMax=1400M
TimeoutStartSec=3h
EOF
    cat > "$UNITS/s33k3r-nightly.timer" <<EOF
[Unit]
Description=Run the s33k3r backtest every night

[Timer]
OnCalendar=*-*-* 09:20:00 UTC
Persistent=true

[Install]
WantedBy=timers.target
EOF
    systemctl --user daemon-reload
    systemctl --user enable --now s33k3r-nightly.timer
    echo "On. Coins: $COINS. Try it now with: ./deploy/nightly.sh now" ;;
  now)  echo "Running. This takes a few minutes…"
        systemctl --user start s33k3r-nightly.service || { echo "It failed. Last lines:"; journalctl --user -u s33k3r-nightly -n 15 --no-pager; exit 1; }
        "$PY" -m s33k3r.nightly --show ;;
  show) "$PY" -m s33k3r.nightly --show ;;
  off)  systemctl --user disable --now s33k3r-nightly.timer; echo "Off." ;;
  *)    sed -n 2,7p "$0"; exit 1 ;;
esac
