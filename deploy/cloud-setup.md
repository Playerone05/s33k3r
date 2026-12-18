# Run s33k3r on a cloud server (data + backtests, 24/7)

This puts the heavy, always-on parts of s33k3r — collecting trade flow around the clock,
downloading price/trade history, and running backtests — on a cheap cloud box, so your
laptop is free and nothing pauses when it's off.

**Safety first:** this box needs **no Kalshi key**. Candles, trades and market quotes are all
public, and so are the backtests. Your key and your real Kalshi account stay only on your
laptop — nothing about your account ever lives on the server.

## 1. Get a server (~$5/month)

Any Ubuntu 24.04 VPS works. Best value right now (confirm the live price in the console):

- **Hetzner Cloud — CX22**, roughly **€4.50/mo**: 2 vCPU, 4 GB RAM, ~40 GB disk. The sweet spot
  for this. If the maker backtest over a big trade tape runs low on memory, resize up to an
  8 GB plan (a few clicks, a few € more).
- DigitalOcean works too, but costs more for the same specs (2 vCPU / 4 GB is about $24/mo).

A ~€4.50 box is about **being always-on and freeing your laptop**, not raw speed — it won't
out-run your laptop on cores. If you want backtests to actually run *faster* than the laptop,
size up to more vCPUs (more money). The maker backtest's real need is RAM, not cores.

When creating the server: pick **Ubuntu 24.04**, and add your SSH key so you log in without a password.

## 2. Set it up

SSH in (`ssh root@YOUR_SERVER_IP`), then:

```bash
apt update && apt install -y git python3-venv tmux
git clone https://github.com/Playerone05/s33k3r.git ~/s33k3r
cd ~/s33k3r && ./deploy/setup.sh
```

Leave the Kalshi key blank in `.env` — this box is data-only. The bot starts, collects trade
flow 24/7, and auto-updates hourly just like your laptop.

## 3. Download history + run the big backtests

Heavy jobs should survive you closing the laptop, so run them inside `tmux`:

```bash
tmux new -s work          # a workspace that keeps running. Detach: Ctrl-b then d.  Reattach: tmux attach -t work
cd ~/s33k3r && source .venv/bin/activate
python -m s33k3r.history --all        # full price history
python -m s33k3r.tape --days 90       # trade tape for the maker backtest (slow; tmux keeps it alive)
python -m s33k3r.maker                # the maker backtest
python -m s33k3r.blend                # retrain / validate the model
```

Results land in `data/*.json` on the server.

## 4. See the dashboard from your laptop (safe, nothing public)

The bot only listens on the server's own localhost, so don't open any ports. Tunnel over SSH instead:

```bash
ssh -L 8000:localhost:8000 root@YOUR_SERVER_IP
```

Leave that open, then browse to **http://localhost:8000** on your laptop — you're viewing the
server's dashboard through the encrypted tunnel. To copy a report back:

```bash
scp root@YOUR_SERVER_IP:~/s33k3r/data/grading_report.json .
```

## Notes

- **Lock it down:** only SSH (port 22) needs to be open. The bot binds to localhost, so there's
  nothing public to attack. Use SSH keys, not passwords.
- **Two roles:** the server collects data + runs research 24/7 (no key); your laptop runs the
  live dashboard with your Kalshi account (your key). Copy the server's `data/s33k3r.db` to your
  laptop if you want its richer flow history for local backtests.
- **Cost control:** a *stopped* VPS still bills. To actually stop paying you **destroy** it
  (take a snapshot first if you want to keep the disk).
