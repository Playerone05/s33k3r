#!/bin/bash
# Turns a fresh Ubuntu 24.04 server into a s33k3r recorder: BTC, ETH and SOL, around the clock.
# Runs once as root, as the server's startup script (see deploy/cloud-setup.md). Safe to run again.
#
# No Kalshi key ever goes on this server: everything it records is public market data.
# It does NOT retrain the model: a server with only recent data would replace the full-year one.
set -euo pipefail
exec > >(tee -a /var/log/s33k3r-setup.log) 2>&1
trap 'echo "SETUP FAILED on line $LINENO. See /var/log/s33k3r-setup.log"; echo failed > /var/lib/s33k3r-setup' ERR
[[ $EUID -eq 0 ]] || { echo "Run this as root."; exit 1; }

REPO="${S33K3R_REPO:-https://github.com/Playerone05/s33k3r.git}"
COINS="${S33K3R_COINS:-btc,eth,sol}"
BOT=s33k; HOME_DIR=/home/$BOT; ROOT=$HOME_DIR/s33k3r
echo running > /var/lib/s33k3r-setup
echo "== s33k3r server setup, $(date -u) =="

echo "1/6 Installing packages"
export DEBIAN_FRONTEND=noninteractive
APT="apt-get -o DPkg::Lock::Timeout=600 -q"
$APT update
$APT install -y git python3-venv ufw curl sqlite3 unattended-upgrades

echo "2/6 Memory safety net and log limit"
if [[ ! -f /swapfile ]] && ! swapon --show | grep -q .; then
  if fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile; then
    grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  else rm -f /swapfile; echo "   (no swap: carrying on without it)"; fi
fi
mkdir -p /etc/systemd/journald.conf.d
printf '[Journal]\nSystemMaxUse=200M\n' > /etc/systemd/journald.conf.d/s33k3r.conf
systemctl restart systemd-journald || true

echo "3/6 A separate user for the bot"
id $BOT >/dev/null 2>&1 || useradd -m -s /bin/bash $BOT
# some providers put a "don't log in as root" command in front of the key: keep only the keys
KEYS="$(grep -ohE '(ssh-(ed25519|rsa)|ecdsa-sha2-[a-z0-9-]+|sk-[a-z0-9@.-]+) [A-Za-z0-9+/=]{40,}.*$' /root/.ssh/authorized_keys 2>/dev/null || true)"
if [[ -n "$KEYS" ]]; then
  install -d -m 700 -o $BOT -g $BOT $HOME_DIR/.ssh
  echo "$KEYS" > $HOME_DIR/.ssh/authorized_keys
  chown $BOT:$BOT $HOME_DIR/.ssh/authorized_keys; chmod 600 $HOME_DIR/.ssh/authorized_keys
  # keys only, but never lock the owner out: this happens only when a key is really there
  printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\nPermitRootLogin prohibit-password\n' > /etc/ssh/sshd_config.d/00-s33k3r.conf
  systemctl reload ssh 2>/dev/null || systemctl try-reload-or-restart ssh || true
else
  echo "   WARNING: no SSH key was added to this server, so password login stays on."
fi

echo "4/6 Firewall: only SSH can come in"
ufw allow OpenSSH >/dev/null || ufw allow 22/tcp >/dev/null
ufw --force enable || echo "   WARNING: the firewall didn't start"

echo "5/6 Installing the bot"
as_bot() { runuser -u $BOT -- env HOME=$HOME_DIR USER=$BOT LOGNAME=$BOT XDG_RUNTIME_DIR=/run/user/$(id -u $BOT) \
             DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$(id -u $BOT)/bus bash -c "cd $HOME_DIR && $1"; }
loginctl enable-linger $BOT                      # keeps the bot running with nobody logged in, and starts it at boot
for _ in $(seq 30); do [[ -S /run/user/$(id -u $BOT)/bus ]] && break; sleep 1; done
if [[ -d $ROOT/.git ]]; then as_bot "cd $ROOT && git pull -q --ff-only"; else as_bot "git clone -q -b main $REPO $ROOT"; fi
as_bot "cd $ROOT && { [[ -x .venv/bin/pip ]] || python3 -m venv .venv; } && .venv/bin/pip install -q --upgrade pip && .venv/bin/pip install -q -r requirements.txt"
as_bot "[[ -f $ROOT/.env ]] || echo '# Recorder server: leave the Kalshi key off this machine.' > $ROOT/.env"
# the weekly retrain is skipped here, even if install.sh runs again later
as_bot "mkdir -p ~/.config/systemd/user/s33k3r-retrain.service.d && printf '[Unit]\nConditionPathExists=$HOME_DIR/allow-retrain\n' > ~/.config/systemd/user/s33k3r-retrain.service.d/server.conf"
as_bot "$ROOT/deploy/install.sh --coins $COINS"

echo "6/6 Adding s33k-check and s33k-snapshot"
cat > /usr/local/bin/s33k-check <<'CHECK'
#!/bin/bash
# Is the recorder healthy? Prints no keys and no market data: safe to paste into a chat.
[[ $(id -un) == s33k ]] || { [[ $EUID -eq 0 ]] && exec runuser -u s33k -- "$0" "$@"; echo "Run this as root or s33k."; exit 1; }
cd /home/s33k/s33k3r || exit 1
export XDG_RUNTIME_DIR=/run/user/$(id -u)
echo "s33k3r server check, $(date -u '+%Y-%m-%d %H:%M') UTC"
echo "Setup: $(cat /var/lib/s33k3r-setup 2>/dev/null || echo unknown)   Code: $(git rev-parse --short HEAD)   Up: $(uptime -p)"
echo "Kalshi from this server: HTTP $(curl -s -m 10 -o /dev/null -w '%{http_code}' 'https://api.elections.kalshi.com/trade-api/v2/markets?limit=1&series_ticker=KXBTC15M') (200 is good)"
.venv/bin/python - <<'PY'
import json, pathlib, sqlite3, time, urllib.request
root, now, bad = pathlib.Path("data"), time.time(), 0
coins = (root / ".watch_coins").read_text().strip().split(",")
for i, c in enumerate(["btc"] + [x for x in coins if x != "btc"]):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{8000 + i}/api/state", timeout=5) as r:
            s = json.load(r)
        live, errs = "running", list(s.get("errors") or {})
    except (OSError, ValueError):
        live, errs = "NOT ANSWERING", []
    parts = []
    path = (root if c == "btc" else root / c) / "s33k3r.db"
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        for t, name, limit in (("ticks", "prices", 120), ("flow", "trades", 900), ("orderbook", "books", 900)):
            n, last = db.execute(f"SELECT MAX(rowid), MAX(ts) FROM {t}").fetchone()
            old = now - last if last else None
            ok = old is not None and old <= limit
            bad += not ok
            parts.append(f"{name} {n or 0:,}" + ("" if ok else f" (LOOK: {'none yet' if old is None else f'{old / 60:.0f} min old'})"))
    except sqlite3.Error as e:
        bad += 1; parts.append(f"database: {e}")
    bad += live != "running"
    size = path.stat().st_size / 1e6 if path.exists() else 0
    print(f"{c.upper():<5}{live} | {', '.join(parts)} | {size:,.0f} MB" + (f" | errors: {', '.join(errs)}" if errs else ""))
print("Result:", "all good" if not bad else f"{bad} thing(s) to look at. In the first 15 minutes, wait and run it again.")
PY
df -h / | awk 'NR==2 {print "Disk: " $3 " used, " $4 " free"}'
free -m | awk '/Mem/ {print "Memory: " $7 " MB available of " $2}'
CHECK
cat > /usr/local/bin/s33k-snapshot <<'SNAP'
#!/bin/bash
# Makes one compressed, consistent copy of the recordings while the bot keeps running.
set -euo pipefail
[[ $(id -un) == s33k ]] || { [[ $EUID -eq 0 ]] && exec runuser -u s33k -- "$0" "$@"; echo "Run this as root or s33k."; exit 1; }
cd /home/s33k/s33k3r/data
need=$(find . -name 's33k3r.db*' -printf '%s\n' | awk '{s+=$1} END {print int(s/1024)}'); free=$(df -k --output=avail . | tail -1)
(( free > need * 13 / 10 )) || { echo "Not enough free disk for a copy (need about $((need / 1024)) MB)."; exit 1; }
tmp=$(mktemp -d /home/s33k/.snap.XXXX); trap 'rm -rf "$tmp"' EXIT
find . -name s33k3r.db | while read -r f; do
  d="$tmp/$(dirname "$f")"; mkdir -p "$d"; sqlite3 "$f" ".timeout 20000" ".backup '$d/s33k3r.db'"; gzip -1 "$d/s33k3r.db"
done
out=/home/s33k/s33k3r-snapshot.tar; tar -cf "$out.part" -C "$tmp" .; mv "$out.part" "$out"
echo "Saved $out ($(du -h "$out" | cut -f1)). From your laptop:  scp s33k@THIS_SERVER:s33k3r-snapshot.tar ."
SNAP
chmod 755 /usr/local/bin/s33k-check /usr/local/bin/s33k-snapshot
echo done > /var/lib/s33k3r-setup
echo "== Finished, $(date -u). Check it with: s33k-check =="
