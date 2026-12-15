#!/usr/bin/env bash
# Run s33k3r 24/7 on this computer, plus a weekly retrain.
#
#   ./deploy/install.sh              install / update (BTC)
#   ./deploy/install.sh --coins btc,sol
#   ./deploy/install.sh --remove     stop and remove both
#
# Uses systemd "user" services: no root needed for the services themselves.
# The bot only listens on this computer (127.0.0.1:8000) and never places real orders.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
UNITS="$HOME/.config/systemd/user"
COINS="btc"

if [[ "${1:-}" == "--remove" ]]; then
  systemctl --user disable --now s33k3r.service s33k3r-retrain.timer s33k3r-update.timer 2>/dev/null || true
  rm -f "$UNITS/s33k3r.service" "$UNITS/s33k3r-retrain.service" "$UNITS/s33k3r-retrain.timer" \
        "$UNITS/s33k3r-update.service" "$UNITS/s33k3r-update.timer"
  systemctl --user daemon-reload
  echo "Removed. Your data in $ROOT/data is untouched."
  exit 0
fi
if [[ "${1:-}" == "--coins" && -n "${2:-}" ]]; then COINS="$2"; fi

if [[ ! -x "$PY" ]]; then
  echo "No virtual environment at $ROOT/.venv. First run:"
  echo "  cd $ROOT && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt"
  exit 1
fi

mkdir -p "$UNITS"

cat > "$UNITS/s33k3r.service" <<EOF
[Unit]
Description=s33k3r Kalshi 15-minute bot (watch + paper, read-only)
After=network-online.target
Wants=network-online.target

[Service]
WorkingDirectory=$ROOT
ExecStart=$PY -m s33k3r
Restart=always
RestartSec=10
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=default.target
EOF

cat > "$UNITS/s33k3r-retrain.service" <<EOF
[Unit]
Description=s33k3r weekly retrain (history + report + blend)
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
WorkingDirectory=$ROOT
ExecStart=$PY -m s33k3r.retrain --coins $COINS
Nice=10
EOF

cat > "$UNITS/s33k3r-retrain.timer" <<EOF
[Unit]
Description=Run the s33k3r retrain every Sunday morning

[Timer]
OnCalendar=Sun *-*-* 04:13:00
Persistent=true
RandomizedDelaySec=10min

[Install]
WantedBy=timers.target
EOF

cat > "$UNITS/s33k3r-update.service" <<EOF
[Unit]
Description=s33k3r auto-update (git pull + restart if changed)
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
WorkingDirectory=$ROOT
ExecStart=$ROOT/deploy/update.sh
Nice=10
EOF

cat > "$UNITS/s33k3r-update.timer" <<EOF
[Unit]
Description=Check for s33k3r updates regularly

[Timer]
OnBootSec=3min
OnUnitActiveSec=1h
RandomizedDelaySec=5min
Persistent=true

[Install]
WantedBy=timers.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now s33k3r.service
systemctl --user enable --now s33k3r-retrain.timer
systemctl --user enable --now s33k3r-update.timer

# Keep the services running when you're logged out (asks for your password once if needed).
if ! loginctl show-user "$USER" -p Linger 2>/dev/null | grep -q "yes"; then
  echo "Allowing s33k3r to keep running when you're logged out…"
  loginctl enable-linger "$USER" || echo "  (skipped: run 'sudo loginctl enable-linger $USER' yourself to allow it)"
fi

echo
echo "Done. s33k3r now starts with the computer, restarts if it crashes, and auto-updates hourly."
echo "  Dashboard:      http://localhost:8000"
echo "  Status:         systemctl --user status s33k3r"
echo "  Live log:       journalctl --user -u s33k3r -f"
echo "  Next retrain:   systemctl --user list-timers s33k3r-retrain.timer"
echo "  Retrain now:    systemctl --user start s33k3r-retrain.service"
echo "  Update now:     systemctl --user start s33k3r-update.service"
echo "  Remove:         ./deploy/install.sh --remove"
echo
echo "Tip: stop any copy you started by hand (Ctrl+C) so two bots don't fight over port 8000."
