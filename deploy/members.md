# Members' site (paid access through Whop)

A view-only copy of the dashboard for buyers, on your own address. It runs on the server beside the bot.
Your bot and your own dashboard don't change.

**Before you sell:** have Kalshi's approval in writing, covering showing its data to paying customers and naming
it in marketing. Run this on the server, which has no Kalshi key and so no CF Benchmarks index. Check too that
you may show the exchange prices it uses (Coinbase and others) to paying customers. No edge has been proven:
don't promise profit. Whop doesn't allow "lifetime" plans.

## 1. Domain
In IONOS: **Domains & SSL** → gear next to findandyouwillseek.net → **DNS** → **Add record** → **A**.
Host name `app`, value = your server's IP (in the IONOS Cloud Panel). Leave your other records alone.

## 2. Whop
1. Create your product and its weekly, monthly or 1-year plans. Copy the product ID (`prod_...`).
2. In the developer dashboard, create an app. Add this redirect address exactly:
   `https://app.findandyouwillseek.net/auth/callback`
3. Copy the app's client ID (`app_...`), client secret and an API key.

## 3. Server settings
On the server, add to `~/s33k3r/.env` (type them there; never put them in chat or GitHub):

```
WHOP_CLIENT_ID=app_...
WHOP_CLIENT_SECRET=...
WHOP_API_KEY=...
WHOP_PRODUCT_ID=prod_...
MEMBERS_URL=https://app.findandyouwillseek.net
SESSION_SECRET=paste the output of: openssl rand -hex 32
```

## 4. Start it
As the `s33k` user:

```
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/s33k3r-members.service <<END
[Unit]
Description=s33k3r members' site
After=network-online.target

[Service]
WorkingDirectory=$HOME/s33k3r
ExecStart=$HOME/s33k3r/.venv/bin/python -m s33k3r.members
Restart=always
RestartSec=10

[Install]
WantedBy=default.target
END
systemctl --user daemon-reload
systemctl --user enable --now s33k3r-members
curl -s http://127.0.0.1:8080/healthz      # {"ok":true}
```

## 5. HTTPS
As root:

```
apt install -y caddy
printf 'app.findandyouwillseek.net {\n    reverse_proxy 127.0.0.1:8080\n}\n' > /etc/caddy/Caddyfile
ufw allow 80,443/tcp
systemctl reload caddy
```

Also open ports 80 and 443 in the IONOS Cloud Panel firewall.

**Only ever point Caddy at port 8080.** Port 8000 is your own dashboard: it has no login.

## 6. Test before selling
* In a private window, the site asks you to sign in.
* A Whop account without a plan is refused.
* A test purchase gets in. Cancel it: access ends within 5 minutes.
* There is no Portfolio or Practice page, and no strategy switches.

## Limits
* It shows the BTC bot (port 8000).
* Cancelled members lose access within 5 minutes; if Whop is down, a member it already approved keeps access up to 30 minutes.
* Still to do: terms, refund and privacy pages.
