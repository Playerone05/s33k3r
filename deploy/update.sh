#!/usr/bin/env bash
# Pull the latest s33k3r and restart the bot only if something actually changed.
# Safe: uses --ff-only, so if you've made local edits the pull is skipped instead of clobbering them.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

before="$(git rev-parse HEAD 2>/dev/null || echo none)"
git fetch --quiet origin || { echo "s33k3r update: can't reach GitHub right now; will try again next time."; exit 0; }
if ! git pull --quiet --ff-only 2>/dev/null; then
  echo "s33k3r update: skipped (you have local changes, or the branch diverged). Nothing touched."
  exit 0
fi
after="$(git rev-parse HEAD)"

if [[ "$before" != "$after" ]]; then
  [[ -x .venv/bin/pip ]] && .venv/bin/pip install -q -r requirements.txt || true   # in case deps changed
  systemctl --user restart s33k3r.service 's33k3r-coin-*' 2>/dev/null || true
  systemctl --user try-restart s33k3r-members.service 2>/dev/null || true
  if systemctl --user is-active --quiet s33k3r.service 2>/dev/null; then
    echo "s33k3r updated ${before:0:7} -> ${after:0:7} and restarted."
  else
    echo "s33k3r updated ${before:0:7} -> ${after:0:7}, but NOT restarted: the bot isn't running in the background here."
    echo "If it's open in another terminal, press Ctrl+C there and start it again. Or run ./deploy/install.sh once."
  fi
else
  echo "s33k3r already up to date."
fi
