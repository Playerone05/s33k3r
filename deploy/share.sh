#!/usr/bin/env bash
# Share the server's nightly results through a PRIVATE GitHub repo, so helpers can read them without logging in here.
#   ./deploy/share.sh setup     make a key for that one repo and show what to do with it
#   ./deploy/share.sh on        check it, send the first report, then send one after every nightly run
#   ./deploy/share.sh now       send a report right now
#   ./deploy/share.sh off       stop sending
# What it sends: backtest summaries and the health check. Never keys, account data, calls or raw recordings.
set -euo pipefail
umask 077
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
REPO="${S33K3R_RESULTS:-Playerone05/s33k3r-results}"
OUT="$HOME/s33k3r-results"
KEY="$HOME/.ssh/s33k3r_results"
KNOWN="$HOME/.ssh/github_known_hosts"
DROP="$HOME/.config/systemd/user/s33k3r-nightly.service.d"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export GIT_SSH_COMMAND="ssh -i $KEY -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=15 -o UserKnownHostsFile=$KNOWN -o StrictHostKeyChecking=yes"
[[ "$REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || { echo "Repo looks like: name/repo"; exit 1; }

private() {  # a stranger must get "not found". Anything else: don't send.
  local code; code="$(curl -s -o /dev/null -m 15 -w '%{http_code}' "https://api.github.com/repos/$REPO" || true)"
  [[ "$code" == 404 ]] && return 0
  if [[ "$code" == 200 ]]; then echo "STOP: github.com/$REPO is PUBLIC. Make it private first (Settings, at the bottom)."
  else echo "Couldn't check that $REPO is private (answer: $code). Nothing was sent. Try again later."; fi
  return 1
}

send() {
  [[ -f "$KEY" ]] || { echo "Run ./deploy/share.sh setup first."; exit 1; }
  private || exit 1
  [[ -d "$OUT/.git" ]] || git init -q -b main "$OUT"
  git -C "$OUT" remote remove origin 2>/dev/null || true
  git -C "$OUT" remote add origin "git@github.com:$REPO.git"
  local heads; heads="$(git -C "$OUT" ls-remote --heads origin main)" || { echo "GitHub said no. Is the key added with 'Allow write access'?"; exit 1; }
  if [[ -n "$heads" ]]; then git -C "$OUT" fetch -q origin main && git -C "$OUT" reset -q --hard FETCH_HEAD; fi
  local coins; coins="$(cat "$ROOT/data/.watch_coins" 2>/dev/null || echo btc)"
  cd "$ROOT"
  {
    echo "# s33k3r server report, $(date -u '+%Y-%m-%d %H:%M') UTC"
    printf '\n## Nightly backtest\n```\n';   "$PY" -m s33k3r.nightly --show 2>&1 | tail -n 120 || true
    printf '```\n\n## Is Kalshi slow?\n```\n'; nice -n 15 "$PY" -m s33k3r.lag --coins "$coins" 2>&1 | tail -n 40 || true
    printf '```\n\n## Server health\n```\n';   { command -v s33k-check >/dev/null && s33k-check 2>&1 | tail -n 30; } || echo "no s33k-check here"
    printf '```\n'
  } > "$OUT/latest.md.tmp"
  mv "$OUT/latest.md.tmp" "$OUT/latest.md"
  mkdir -p "$OUT/history"; cp "$OUT/latest.md" "$OUT/history/$(date -u +%Y-%m-%d).md"
  git -C "$OUT" add latest.md history
  git -C "$OUT" -c user.name="s33k3r server" -c user.email="server@s33k3r.invalid" commit -q -m "Report $(date -u '+%Y-%m-%d %H:%M') UTC" || true
  git -C "$OUT" push -q origin HEAD:main
  echo "Sent to github.com/$REPO"
}

case "${1:-}" in
  setup)
    mkdir -p "$HOME/.ssh"
    [[ -f "$KEY" ]] || ssh-keygen -q -t ed25519 -N "" -C "s33k3r server results" -f "$KEY"
    # GitHub's own list of its server keys, over https: so we know we're really talking to GitHub
    curl -fsS -m 20 https://api.github.com/meta | "$PY" -c 'import json,sys; [print("github.com", k) for k in json.load(sys.stdin)["ssh_keys"]]' > "$KNOWN.tmp"
    [[ -s "$KNOWN.tmp" ]] || { echo "Couldn't reach GitHub. Try again."; exit 1; }
    mv "$KNOWN.tmp" "$KNOWN"
    echo "1. Make a PRIVATE, EMPTY repo named ${REPO#*/}:  https://github.com/new"
    echo "2. Open https://github.com/$REPO/settings/keys/new and paste this line as the key:"
    echo; cat "$KEY.pub"; echo
    echo "3. Tick 'Allow write access', then click Add key. This key only opens that one repo."
    echo "4. Come back and run:  ./deploy/share.sh on" ;;
  on)
    send
    mkdir -p "$DROP"
    printf '[Service]\nExecStopPost=-%s/deploy/share.sh now\n' "$ROOT" > "$DROP/share.conf"   # also runs when the night failed
    systemctl --user daemon-reload
    echo "On. A new report goes out after every nightly run." ;;
  now) send ;;
  off) rm -f "$DROP/share.conf"; systemctl --user daemon-reload; echo "Off. To cut access fully, delete the key on GitHub too." ;;
  *)   sed -n 2,7p "$0"; exit 1 ;;
esac
