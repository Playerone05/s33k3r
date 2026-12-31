#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
root="$PWD"
[[ "$root" == "$HOME/.local/share/s33k3r-btc15" && ! -e .env ]]
export PATH="$HOME/.local/bin:$PATH"
for tool in gh claude systemctl; do command -v "$tool"; done
gh auth status --hostname github.com
claude auth status | python3 -c 'import json,sys; sys.exit(0 if json.load(sys.stdin).get("authMethod")=="claude.ai" else "Run claude auth login with your subscription")'
python="$HOME/s33k3r/.venv/bin/python"
"$python" -c 'import s33k3r.history'
units="$HOME/.config/systemd/user"
mkdir -p "$units"
cat > "$units/s33k3r-lab.service" <<EOF
[Unit]
Description=S33K3R public history simulation
[Service]
Type=oneshot
WorkingDirectory=%h/.local/share/s33k3r-btc15
ExecStart=%h/s33k3r/.venv/bin/python research/lab.py
Environment="PATH=$PATH" GH_PROMPT_DISABLED=1
UnsetEnvironment=ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN CLAUDE_CODE_OAUTH_TOKEN GH_TOKEN GITHUB_TOKEN PYTHONPATH
TimeoutStartSec=55min
Nice=10
UMask=0077
NoNewPrivileges=true
EOF
cat > "$units/s33k3r-lab.timer" <<'EOF'
[Unit]
Description=Daily BTC research
[Timer]
OnCalendar=*-*-* 04:15:00 America/Chicago
Persistent=true
[Install]
WantedBy=timers.target
EOF
systemctl --user daemon-reload
systemctl --user enable --now s33k3r-lab.timer
systemctl --user list-timers s33k3r-lab.timer
systemctl --user start s33k3r-lab.service || {
    journalctl --user -u s33k3r-lab.service -n 20 --no-pager
    exit 1
}
journalctl --user -u s33k3r-lab.service -n 3 --no-pager
