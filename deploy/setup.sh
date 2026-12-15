#!/usr/bin/env bash
# First-time setup for a friend on a fresh machine (Linux).
#   git clone https://github.com/Playerone05/s33k3r.git
#   cd s33k3r && ./deploy/setup.sh
#
# Makes a virtual environment, installs everything, drops a Kalshi key template,
# and turns on the 24/7 service + hourly auto-update. The bot is read-only: it
# shows calls, it never places orders. You trade on Kalshi yourself.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

command -v python3 >/dev/null || { echo "Please install Python 3 first, then re-run."; exit 1; }
command -v git >/dev/null     || { echo "Please install git first, then re-run."; exit 1; }

echo "Setting up s33k3r in $ROOT …"
[[ -d .venv ]] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
echo "  ✓ dependencies installed"

if [[ ! -f .env ]]; then
  cat > .env <<'EOF'
# ── Your OWN Kalshi API key. This file is private and never committed. ──
# 1) At kalshi.com: Settings → API → create a key. Download the private key file.
# 2) Put that file somewhere like ~/.kalshi/mykey.pem   (then: chmod 600 ~/.kalshi/mykey.pem)
# 3) Fill in both lines below, then run:  systemctl --user restart s33k3r
# Without a key the bot still runs and shows signals — you just won't see your own Kalshi account.
KALSHI_KEY_ID=
KALSHI_PRIVATE_KEY_PATH=
EOF
  echo "  ✓ made a .env template — add your own Kalshi key in it (see the notes inside)"
else
  echo "  ✓ .env already exists (left it alone)"
fi

./deploy/install.sh

echo
echo "All set. The bot is running and will auto-update whenever new changes are pushed."
echo "  • Open the dashboard:  http://localhost:8000"
echo "  • Add your Kalshi key:  edit .env, then  systemctl --user restart s33k3r"
echo "  • Optional, for the backtest pages — download price history (takes a while):"
echo "        .venv/bin/python -m s33k3r.history --all"
