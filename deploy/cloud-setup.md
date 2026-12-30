# Record around the clock on a small cloud server

The server watches BTC, ETH and SOL and saves prices, Kalshi quotes, trades and order books, even when your
laptop is off. **Your Kalshi key never goes on it.** Your laptop stays the place for training, backtests, your
account and the official Proof record.

## 1. Your SSH key (on the laptop)

This is what lets only you log in.

```bash
[ -f ~/.ssh/id_ed25519.pub ] || ssh-keygen -t ed25519
cat ~/.ssh/id_ed25519.pub
```

Copy the line it prints. It ends in `.pub`: that one is safe to share. Never share the file without `.pub`.

## 2. Create the server (DigitalOcean)

Create → Droplets, then:

| Setting | Pick |
|---|---|
| Region | New York |
| Image | Ubuntu 24.04 (LTS) x64 |
| Size | Basic, Regular, 1 GB / 1 CPU / 25 GB, about $6 a month |
| Authentication | SSH Key → add the line from step 1 |
| Additional options | Turn on **Startup scripts** and paste the lines below |
| Backups | Off |

```bash
#!/bin/bash
curl -fsSL https://raw.githubusercontent.com/Playerone05/s33k3r/main/deploy/server-setup.sh -o /root/setup.sh && bash /root/setup.sh
```

Any Ubuntu 24.04 server from another company works the same way.

## 3. Check it (wait about 5 minutes)

```bash
ssh s33k@SERVER_IP s33k-check
```

`Setup: done`, `Kalshi ... HTTP 200` and `Result: all good` mean it's recording. If `s33k` can't log in yet, setup
is still running. To see why it's stuck: `ssh root@SERVER_IP tail -30 /var/log/s33k3r-setup.log`

## 4. Give it your trained model

```bash
scp ~/s33k3r/data/blend.json s33k@SERVER_IP:s33k3r/data/
```

Do this again after a retrain you want it to use. The server never retrains by itself, because a server with only
recent data would make a worse model. Without your key it has no official index, so its calls can differ a little.

## Day to day

- **See its dashboard:** `ssh -L 9000:localhost:8000 s33k@SERVER_IP`, leave it open, go to http://localhost:9000
- **Bring the recordings home:** `ssh s33k@SERVER_IP s33k-snapshot`, then `scp s33k@SERVER_IP:s33k3r-snapshot.tar .`
  Do it about once a month. The disk should last a few months; `s33k-check` shows what's left.
- **Updates:** it takes whatever is merged to main within the hour, and restarts itself.
- **Stop paying:** a switched-off server still costs money. Copy the recordings home, then **Destroy** it.
