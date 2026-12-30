# s33k3r

A bot that watches Kalshi's 15-minute Bitcoin up/down markets (`KXBTC15M`),
works out its own chance that each window settles YES, compares that to
Kalshi's prices after fees, and records everything so setups can be tested over time.

It runs on your computer and shows a dashboard at **http://localhost:8000**.
In a narrow window it's a single column that sits next to your charts; give it 900 px or more
and it switches to a big chart on the left with the signal and odds on the right.

> **Watch mode only (v0.1).** It shows ideas. It never places orders and needs no API keys.

## Run it (Ubuntu)

```bash
git clone https://github.com/Playerone05/s33k3r.git ~/s33k3r
cd ~/s33k3r
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m s33k3r
```

Open http://localhost:8000 and snap the browser window beside your charts.
Stop with `Ctrl+C`. Data is saved in `data/s33k3r.db` (never pushed to GitHub).

No network or markets closed? Try the fake-data mode to see the dashboard work:

```bash
S33K3R_SIM=1 S33K3R_DB=data/sim.db python -m s33k3r
```

## Share it with friends

The repo is public, so a friend can run their own copy in a couple of minutes. Each person uses
their **own** Kalshi key and sees their **own** account — nobody shares keys or logins, and the
signals are the same for everyone because they come from public market data.

```bash
git clone https://github.com/Playerone05/s33k3r.git ~/s33k3r
cd ~/s33k3r
./deploy/setup.sh
```

That installs everything, drops a Kalshi key template in `.env`, and turns on the 24/7 service
**plus hourly auto-update** — so whenever new changes are pushed to GitHub, their bot pulls them
and restarts on its own, usually within the hour. No manual `git pull` needed.

- Update right now instead of waiting: `systemctl --user start s33k3r-update.service`
- Auto-update only replaces code, and it uses `--ff-only`, so a friend's local edits are never clobbered (it just skips the update if they've changed files).

**Working signals out of the box (optional):** the live Early-blend signal needs a trained model
(`data/blend.json`). That one file is safe to share — it's model weights from public market data,
no account info — so if you commit yours, friends get signals immediately instead of each
downloading a year of history:

```bash
# on your machine, once:
git add -f data/blend.json && git commit -m "Share trained blend model" && git push
```

Friends who skip that can build their own: `python -m s33k3r.history --all` then `python -m s33k3r.blend`.

## Backtesting Lab

Open **Backtests → Backtesting Lab** on your private dashboard. Run
`python -m s33k3r.history --coin btc --days 28` in the project directory for
a seven-day BTC test with 21 earlier days for training and calibration. Use the coin and duration
shown under **Data and assumptions** for other tests. The lab reads local history
and never downloads data, writes models or edits strategy settings.

The end defaults to the newest stored settlement. Selecting a date uses the midnight
UTC boundary immediately after that date. The first eligible ask per strategy and round
is sampled every minute. Baseline rows use built-in presets, not your dashboard overrides.
The saved report and model gate below remain separate checkpoint-based tests.

Early Blend uses a rolling 14-day training window before each weekly test block,
with at least 500 usable earlier rounds. Minutes 14, 13 and 12 use the 14-minute
model to match the live nearest-checkpoint rule. Missing current closes are excluded.
The early-only variant tests minute 14 alone. The Momentum A-only variant requires
6¢ before entry, so it can enter later than the regular strategy and has its own
side-balance history. It differs from filtering an existing list of trades by grade.

Cost inputs affect simulated entries. Slippage is applied after selection and cannot
improve a fill. Market condition and grade filters tighten the presets. Model weight
100 uses the full forecast and 0 uses the quoted midpoint. Approximate intervals treat
calls as independent. Shared rounds, repeated parameter searches, missing observations
and unmodeled fill risk can make historical performance look better than it is.

### Probability calibration

Each replay compares the midpoint, original probability, selected manual weight and a learned
weight. For each preset, the previous seven days of eligible minute forecasts fit a model share
between zero and one by minimizing squared forecast error. A zero share uses only the midpoint.
The fit requires 500 distinct prior rounds and some difference from the market. For Early Blend,
the calibration forecasts come from a model trained before the calibration week. The base model
is refit before each test week, and the weight stays frozen for that week.

The comparison uses only weeks with usable calibration, so counts can differ from the main replay.
Brier scores and ten-band calibration gaps include every eligible minute before trade selection.
Minutes within a round share the result. Compare alternatives within a row. The two simulated
trade books apply identical settings but can choose different entries or skip entirely.
No learned weights are saved to the live bot.

## Shadow lab

Open **Live → Shadow lab** or expand **Results → Shadow lab** on your private dashboard.
The lab observes new strategy calls. It cannot place orders, generate trade alerts, update weights,
or override the original strategy. No older trades are reconstructed. The published grade stays
unchanged. The experimental score is a checklist, not a probability.

* Net edge earns 3 points per cent, rounded and capped at 30. The 1m and 5m trends earn 10 each.
  Momentum over three closes earns 15. Spread at most 2¢ and depth at least FEE_CONTRACTS earn
  10 each. Aligned trend earns 10, mixed conditions 5, and favorable VWAP position 5.
* S starts at 95, A+ at 90, A at 85, B+ at 80, B at 75, C at 65, and D below 65.
* A candidate needs 85 points, 6¢ estimated net edge, spread at most 3¢ and sufficient size.
  The first observation rejects unvalidated blends, sideways or opposing trends, failed breaks
  of the previous ten candles and two moves against the call. These are heuristics.
* A wait can qualify later only on the same strategy, rule version and side, with a cheaper
  ask and all checks passing while the strategy still signals. The first paper entry is final.
  Prices are simulated asks with the same per-contract fee convention as the existing call log.
  No queue position, latency or actual fills are modeled.
* The scanner reads fresh snapshots from the configured S33K3R_WATCH_COINS databases and the
  current coin. Each coin needs a running updated bot. Simulations use only their own database.
  The leaderboard and analysis cover the current coin's last 30 days. Baseline means every logged
  first call, including watch-only observations. Drawdown is the largest peak-to-trough decline
  in cumulative simulated net in call order. Different strategies can share a round.
* Rolling reviews use 30 settled calls per strategy version and regime, or at least 60 calls
  per version to screen score thresholds. The older two thirds select a threshold. The newer third
  must also improve versus all first calls, with at least ten kept and ten excluded in each split.
  Repeated reviews reuse observations. Test suggestions on new rounds before considering any change.

## Customize the dashboard

On Live, open **Customize**. Drag panels within each column or use the arrow buttons.
You can hide panels and switch between Royal violet, Midnight teal and Black & gold.
The call banner, market strip and chart stay pinned. Focus view temporarily hides secondary panels.
Your browser remembers the layout, theme and alert selections.

**Grade alerts** default to A with alerts off on a new browser. Enable alerts and select grades
to receive at most one alert per grade per round while the page is open. The model must pass
validation and Early Blend must actually emit a signal. Selecting more grades does not lower
the strategy's entry threshold. Desktop notifications require browser permission.

**Market conditions** describe completed one-minute candles. CHOP at or above 62 indicates
sideways action. At or below 38, EMA 9 versus EMA 21 gives the trend direction. Other readings
are mixed. This label never changes a signal. **Grade performance** uses settled Early Blend calls
opened in the last 7 or 30 days with order book quotes, including watch-only observations.
Average net is simulated after fees per contract. It is not your account return.

**Daily practice limits** apply only to simulated buys in the current coin database. Zero disables
each limit. The daily count and gross losses reset at midnight UTC. Open costs including fees
still count until sold or settled. Gains do not offset losses. Starting a new practice account
keeps the daily limits and usage. Limits never block selling or affect your Kalshi account.

## What the dashboard shows

| Part | Meaning |
|---|---|
| Header | Big BTC price (median of exchanges) and how far it is above/below the window's start line |
| Signal | `BUY YES` / `BUY NO` when a side passes your signal rules; otherwise `NO TRADE` (with the reason), `WAIT` or `STALE`. Countdown to close. |
| Chart | 1m / 5m / 15m candles with EMA 9/21, Bollinger (20, 2), window VWAP, the **START** line, a **68% / 95% cone** showing where BTC could reasonably be at the close, the current window shaded, volume bars, a **volume profile** on the right (orange = POC, the most-traded price; lines at the value-area high/low), Kalshi odds band, round results (▲ UP / ▼ DN) and the bot's calls (C). Lower pane: RSI, MACD or CHOP (choppiness: high = sideways, low = trending). Every layer has a toggle. |
| Fair probability | Our UP/DOWN chance as a big bar with Kalshi's price marked, plus YES/NO ask, bid and edge |
| Bot's calls | How the calls did, today and all time: how many were right, average price, and the result per contract after fees (as if you'd bought 1 contract at the price when the call came in) |
| Signal rules | Edit live: min edge, time window, sides, price range, max spread, trend filter, RSI filter. Saved to `data/rules.json`. |
| Bot's calls / Scoreboard / Recent windows | Call log (right or wrong); Brier score ours vs Kalshi; recent results |

**One set of rules everywhere:** the live signal, the call record and the report card all use the same
rules, so a rule you change on the dashboard is exactly what `python -m s33k3r.report` tests on history.
Calls are scored at the real ask plus Kalshi's fee and settle on Kalshi's result. The bot never places
orders and keeps no pretend balance: you trade on Kalshi yourself.

Indicators are **context only** unless you turn on a filter rule (trend / RSI). Every indicator value is
saved on each tick, so backtests can check whether a filter actually helps before you rely on it.

## History + report card

Recent windows download 50 at a time (Kalshi's batch candlestick endpoint); windows in Kalshi's
historical archive can only be fetched one at a time, so those stay slower. Downloads resume where
they stopped. With `compare --download`, BTC goes first.

Download past windows, then replay the model over them:

```bash
python -m s33k3r.history --days 30     # ~2,900 windows; re-run any time, it only fills gaps
python -m s33k3r.report                # prints the report card and saves data/report.json
```

Open **http://localhost:8000/report** (also linked at the bottom of the dashboard) for the visual version.

The report card answers, at 14, 10, 5, 2 and 1 minute left:

1. **Accuracy**: Brier score, ours vs Kalshi's own price vs a coin flip (0.25). Lower is better.
2. **Calibration**: when we say 70%, does YES happen about 70% of the time? Same check for Kalshi.
3. **Signals as trades**: buy at the ask + fee whenever edge ≥ `MIN_EDGE` (first signal per window),
   split by time left, side, and edge size, with a 95% range so luck isn't mistaken for an edge.
4. **Verdict**: plain-English summary.

Kalshi keeps older markets in an archive (`/historical/...`). The downloader checks the
cutoff and asks both places. Approximations: spot is Coinbase's 1-minute close (live mode uses a
4-exchange median) and Kalshi prices are 1-minute candle closes.

## Strategies side by side

Several strategies make calls at once on the same live data, each with its own call record
(`data/strategies.json`). Presets:

| Strategy | Idea | On by default |
|---|---|---|
| **Math edge** | our probability vs Kalshi's ask (your existing signal rules) | yes |
| **Strong Momentum** | buy the side BTC is already moving toward: 2–12 min left, 20–85¢, spread ≤ 5¢, moved ≥ 0.12% from the start, the move *and* the last 3 minutes agree, edge ≥ 3¢, skip a side that already has 8 of the last 10 signals | yes |
| **Blend** | the trained model; only trades if it passed its test | no |
| **Early blend** | the trained blend, 12–14 min left, edge 5¢+. Calls even though the blend hasn't passed its test, marked "not proven: watch only" (`watch_unproven`) | yes |
| **Buy the leader** | buy whichever side Kalshi prices above 50¢, 2–10 min left, 55–85¢ | no |
| **Late favorite** | buy the 90–99¢ favorite in the last 5 minutes | no |
| **Fade the leader** | buy the cheap side (15–45¢), betting the favorite is overpriced | no |
| **Streak** | repeat the last 2 results when they agree, in the first 5 minutes, 30–70¢ | no |

| **Joovier superscalp** | 1-minute Heikin Ashi + 100 EMA: last swing on the right side of the EMA, 2+ clean pullback candles, then a high-volume doji → that direction | no |
| **ICC (Trades by Sci)** | 5-minute bars: close breaks the last swing (indication), price comes back to that level (correction), closes back beyond it (continuation), with the 1-hour trend | no |

Joovier and ICC are our own exact-rule readings of public descriptions (`s33k3r/setups.py`, no code
copied); the originals leave room for judgement. A setup counts for 2 min (Joovier) or 5 min (ICC) after
it forms (`setup_fresh_secs`), and the report checks them every minute of each window.

The four before them are common public strategies, added so you can test them on your own history. A public study
of 6,298 BTC windows ([Bot for Kalshi](https://www.botforkalshi.com/blog/kalshi-15-minute-bitcoin-markets))
found all of them slightly negative after fees. They don't use our math model: rule key `entry` picks the side
(`edge` = our model, `leader`, `fade`, `streak`; `streak_n` sets how many results must agree). Existing setups
get them once, switched off; delete any you don't want.

The Strong Momentum idea comes from [preceptress/btc-15-minute-prediction-model](https://github.com/preceptress/btc-15-minute-prediction-model)
(rules re-implemented here, no code copied). Its author notes the original 90% result came from only 10 trades,
so test it before trusting it:

```bash
python -m s33k3r.report --strategy strong_momentum
```

The report grades one strategy in full and prints every strategy side by side on the same windows, plus
**when it works best**: results by hour of day, weekday and volatility (calm / normal / wild).

Every strategy, every scan, logs what it decided and why (`scans` table): "moved +0.09%, needs ≥ 0.12%",
"last 3 min went the other way", "start price is our estimate, needs +12¢". While Kalshi hasn't published a
window's start price and the bot is using its own estimate, every strategy needs at least +12¢ of edge.

API for the upcoming Strategies page: `GET/POST /api/strategies`, `POST/DELETE /api/strategies/<id>`,
`GET /api/scans`.

## Run it 24/7, retrain weekly

```bash
./deploy/install.sh                  # or: ./deploy/install.sh --coins btc,sol
```

Installs two systemd user services: the bot (starts with the computer, restarts if it crashes, keeps
recording the order book) and a weekly retrain every Sunday 4:13 AM (`python -m s33k3r.retrain`: fills in new
history, rebuilds the report card and the blend). After `git pull`, run `systemctl --user restart s33k3r`.
`./deploy/install.sh --remove` undoes it; your data stays.

## Other coins (ETH, SOL, XRP, DOGE)

Kalshi runs the same 15-minute up/down markets on other coins. Less crowded markets may be priced less
carefully, so the same tools can check each one:

```bash
python -m s33k3r.compare --download        # 30 days for BTC, ETH, SOL, XRP, DOGE, BNB, HYPE, then grade + rank
python -m s33k3r.compare                   # re-grade what's already downloaded
python -m s33k3r.compare --download --days 14 --coins sol,xrp
python -m s33k3r.history --all              # everything Kalshi has for BTC (run overnight)
```

It prints a ranked table (also on **/report**) of each coin's accuracy vs Kalshi and the blend's trades
after fees on unseen windows, and says if any coin passed the gate.

Every command takes `--coin` (default `btc`):

```bash
python -m s33k3r --coin sol                 # live dashboard on SOL
python -m s33k3r.history --coin sol --days 30
python -m s33k3r.report --coin sol
python -m s33k3r.blend --coin sol
```

BTC keeps using `data/`; other coins get their own folder (`data/sol/`, …) with their own database,
rules, calls and reports, so nothing mixes. To run two dashboards at once, give one another
port: `python -m s33k3r --coin sol --port 8001`. BNB and HYPE aren't on Coinbase, so their prices come from Binance.US (BNB) and
KuCoin / OKX / Hyperliquid (HYPE), whichever answers first. Those are USDT prices, which can sit a few
hundredths of a percent off the USD index Kalshi settles on, so treat their results as slightly rougher.

## Do limit orders make money?

`s33k limit` replays Kalshi's real trades on about 5,700 rounds from Sep 1 to Dec 28, 2026. It joins the best bid on both
sides at 14, 10, 7 and 4 minutes left, waits 5 seconds for the order to arrive, and counts a fill only when somebody trades
past its price. What counts as a pass is written at the top of `s33k3r/limit.py` and was fixed before any result. It needs no
key and places no orders.

## Older limit-order test (maker backtest)

Use `s33k limit` for a yes or no. This one can't answer it with its default settings: it charges a maker fee this market
doesn't seem to have, and with a 1¢ gap its 2¢ minimum edge places almost no orders.

Every other test buys at the ask and pays the taker fee. A limit order posts your own price and waits:
you skip most of the fee and earn the spread, but you tend to get filled when the price is moving against you.

```bash
python -m s33k3r.tape --days 30            # Kalshi's public trade tape for downloaded windows
python -m s33k3r.maker                     # replay resting orders against it
python -m s33k3r.maker --hold 60 --edge 0.03 --maker-fee 0
```

At each checkpoint it rests a buy at the bid (or 1¢ better) when a fair value (Kalshi's mid, our math, or
the blend on unseen windows) says it's worth it after the maker fee, for `--hold` seconds. Fills come from
real trades: **through** = someone traded past our price (honest), **touch** = traded at our price (only
if we were first in line, so optimistic). It reports fill rate, P&L with a 95% range, and **adverse
selection**: how often filled orders won vs what the fair value said. Check Kalshi's fee schedule for
whether a series charges maker fees (default assumes 0.0175).

## Order book recorder

The live bot saves Kalshi's order book (top 10 levels each side) every 5 seconds to the `orderbook` table,
and shows it as a ladder on the dashboard (red = offers to sell YES, green = bids). Kalshi's history doesn't
include the book, so this builds a dataset for later maker and order-flow research.

## Polymarket US beside Kalshi

Every 5 seconds the bot also saves Polymarket US's price for the same round (public, no key) to the `poly` table, next to
Kalshi's price at that moment. Both settle on the same index and the same 60-second averages. It's for research: no call,
grade or Proof number uses it. `s33k poly` shows the spreads and how often a price gap survived fees and was still there
5 seconds later. Wait for at least 14 days. Keep the recordings private: Polymarket's agreement doesn't allow passing its
data on. Turn it off with `USE_POLYMARKET=0` in `.env`.

## Other markets: the scout

`s33k scout` checks every Kalshi category (sports, weather, entertainment, politics…) for one thing: did resting limit
orders at 50 to 97¢ make money in the last 60 days, after fees? It places one pretend order per event at a random moment
and counts what it would have made. The rule and the pass lines are at the top of `s33k3r/scout.py`; the pass lines were
set before any result. Tables headed "Resting buys" came from a first version that counted wrong: ignore them. Public data, no key, no orders. A pass means "test it with pretend
orders", never "trade it".

## Get an alert when it stops recording

1. Make a free account at healthchecks.io and add a check: period 5 minutes, grace 5 minutes. Pick how it should reach you.
2. Copy its ping address into `.env` as `HEARTBEAT_URL=https://hc-ping.com/...` and restart the bot.

Use a different check for each computer, and for each extra coin (`HEARTBEAT_URL_ETH=...`). The bot checks in every minute
only while it's recording, so you also hear about a crash, a sleeping laptop or lost internet. Treat the address as a secret.

### Checking a lead on other coins

The full-year BTC test (Dec 2026) found the blend's only clearly positive results early in the round.
That was picked after looking, so check it on data it never saw, such as another coin:

```bash
python -m s33k3r.history --coin eth --all
python -m s33k3r.blend --coin eth --strategy early_blend
```

The last line prints how Early blend's rules did on ETH's unseen rounds.

## Strategies and the call grade

The roster was trimmed to what's worth keeping, plus new ideas to test:

- **Kept:** Strong Momentum (break-even in the backtest) and Early blend (the one positive lead). Math edge and
  Blend stay as the underlying model.
- **Retired** (tested, all lose after fees; code kept, off the roster): buy the leader, late favorite, fade,
  streak, Joovier, ICC.
- **Retired after testing** (all lost on BTC): S/R break, S/R bounce, Breakout, Mean reversion — the Trenches-style
  candle ideas. Code kept, off the roster.

**Call grades use estimated edge after fees.** A starts at 6¢ per contract, B at 4¢ and C at 2¢.
Lower estimates get D. Indicator agreement adds no bonus. The Early Blend headline also requires
a passed model check to flag a grade A signal. The decision log treats older calls without a recorded
validation result as watch only. These are simulated decisions, not orders.
The report card breaks results down **by grade**, so you can answer the question sites like Trenches can't: do the
A-grade calls actually clear break-even? Run `python -m s33k3r.report` and look at the "by grade" rows. On the raw Math edge model the grade does NOT
separate (A/B/C all lose ~equally) because the model is overconfident where it disagrees with Kalshi — the grade
only works once the probability is calibrated, which is what the blend does. Run `python -m s33k3r.blend --strategy
early_blend` to see the grade on the calibrated model.

Note: trade-flow imbalance (buyer- vs seller-initiated) needs tick-by-tick trade data we don't have in history,
so it can only be a live signal going forward, not a backtest.

## The dashboard

http://localhost:8000 has four pages (top menu):

- **Live**: this round's target price, where the price is now and how big the lead is compared with a normal
  move, a countdown ring, the bot's call in plain words, Kalshi's odds next to the bot's, a chart with
  15m / 1H / 4H views (each round's target as a dashed line, how each round ended, and whether the bot's call
  was right), what the bot sees (trend on 1/3/5/15-minute candles, RSI, MACD, VWAP, order book), every
  switched-on strategy's current call, and how the bot's calls did today.
- **Markets**: every coin's 15-minute Kalshi round at once: target, price, cost of each side, time left and the bot's call.
- **Charts**: 1, 2 or 4 candle charts from 1 second to 1 day, with drawing tools (saved in your browser). The Live page has the
  same candles under its Candles tab. Second-by-second trades are only read while a chart is open.
- **Practice**: buy UP or DOWN with pretend money at the live order-book price, fees included. Kept apart from the bot's calls,
  Proof and your Kalshi account; it can't place real orders.
- **Portfolio**: a month calendar of your real Kalshi results (read-only, needs your key in `.env`), with
  each day's profit or loss, week totals, the rounds on a day you pick, a running total and open positions.
- **Strategies**: switch strategies on and off, see each one's live call record and backtest verdict, and
  the "why no trade" log.
- **Backtests**: your latest report card and blend test.

The old one-page dashboard is still at http://localhost:8000/classic.

## Settlement index (needs your key)

Kalshi settles on the CF Benchmarks index (BRTI for Bitcoin), averaged over the last minute, and lets API
keys read it (`/cfbenchmarks/values`). With your key connected, the bot reads it every 3 s and prices off it
instead of its own 4-exchange median; the window's start price is the index's 60-second average before open,
not our estimate. The dashboard says "BRTI (what Kalshi settles on)" under the price when it's in use, or why
not ("needs your Kalshi key", or Kalshi refusing because the key lacks CF Benchmarks access). Each read costs
50 of the 200 read tokens per second on Kalshi's basic tier. Turn it off with `USE_CF_INDEX=0` in `.env`.
Every index value is also saved to the database (`index_values` table), so keep the bot running: this
is the only way to get a record of the exact numbers Kalshi settles on. The report card still uses
Coinbase 1-minute closes for history.

## Is Kalshi wrong in the last 30 seconds?

`s33k late` answers it on every round from Sep 1 to Dec 28, 2026. Rounds settle on a 60-second average, so with 30 seconds
left half of the answer is already known. The test feeds the bot's own formula with the real index, compares it with Kalshi's
price at that moment, and "buys" at the first real trade at least 3 seconds later. The rule, and what counts as a pass, are
written at the top of `s33k3r/late.py` and were fixed before any result. Run it on the computer that has your Kalshi key.
The first run downloads about 11,400 rounds and takes roughly an hour; you can stop it and run it again.

## Your Kalshi account (read-only)

Create an API key on Kalshi (Account → API keys) and save the private key file outside this repo:

```bash
mkdir -p ~/.kalshi && chmod 700 ~/.kalshi
mv ~/Downloads/your-key-file.txt ~/.kalshi/s33k3r.pem && chmod 600 ~/.kalshi/s33k3r.pem
```

Then add two lines to `.env` in the repo folder (`nano .env`) and restart the bot:

```
KALSHI_KEY_ID=your-key-id
KALSHI_PRIVATE_KEY_PATH=/home/you/.kalshi/s33k3r.pem
```

The dashboard then shows your real balance, open positions, recent fills and settled P&L (24 h and 7 days),
refreshed every 30 s. The bot only reads: it never places or cancels orders. The key also lets the order
book recorder work if Kalshi requires login for it. **Never commit `.env` or the key file** (both are ignored).

## Blended model

```bash
python -m s33k3r.blend      # after history is downloaded
```

Our first report card showed Kalshi's price is slightly *more* accurate than our math, and that our biggest
"edges" were where we were most wrong. So instead of trying to beat Kalshi's price, the blend **uses it as an input**:
for each checkpoint a small logistic regression combines Kalshi's mid, our math chance, BTC momentum (1m, 5m),
RSI, EMA trend, volatility and the spread.

It's tested **walk-forward**: train on every window before a date, predict the next week it has never seen,
roll forward. Only those unseen predictions are scored, against Kalshi's price, Kalshi's price re-calibrated
on its own ("K recal": if the blend can't beat that, the extra inputs add nothing), and the old math.

**Gate:** the blend can drive live signals only if, on unseen windows, it beats Kalshi's price at 3+ of 5
checkpoints **and** its simulated trades (your signal rules, ask + fee) have a 95% range above zero.
Choose *Model → Blend* in Signal rules; if the blend hasn't passed, the bot keeps using the math model and says so.
Re-run `python -m s33k3r.blend` (e.g. weekly, after `history`) to retrain; the live bot picks it up within a minute.

## How the model works

KXBTC15M settles YES if the CF Benchmarks BTC index, averaged over the window's
**last 60 seconds**, is at least its average over the 60 seconds **before the window opened**.

1. **Spot**: median of four exchanges (a stand-in for the CF index).
2. **Strike**: Kalshi's `floor_strike` when the market shows it; otherwise our own
   recorded average for the minute before open; otherwise a Coinbase 1-minute close (approx).
3. **Volatility**: from the last 60 Coinbase 1-minute candles, refreshed every minute.
4. **Chance of YES**: random-walk math that accounts for the final-minute averaging,
   and inside the last minute uses the part of the average already seen.
5. **Edge** = chance − ask − fee, with Kalshi's fee `round_up(0.07 × C × P × (1−P))`.

Indicators are **context only**. The BUY calls still come only from the price model.
Every indicator value is saved on each tick, so the backtest phase can check whether any of them add an edge before the bot uses them.

## Settings

Copy `.env.example` to `.env` and change values there. Never put API keys in any
file that isn't `.env`: this repo is public.

## Roadmap

1. **Watch** (this version): live pricing, signals, recorder, scoreboard
2. **Watch the calls**: record each call at real asks + fees, settle it, results per setup
3. **Backtest & train**: history + report card ✅ → calibration layer → trained model with weekly retrain, promoted only if it beats the current one on unseen windows after fees
4. **Live** (only if the calls hold up): tiny stakes, daily loss cap, kill switch

## Ground rules

No future data in inputs · must beat Kalshi's own price · too-good backtest = bug ·
watch the calls before money · "no trade" is a valid answer.

```bash
pip install pytest && python -m pytest -q   # offline tests
```

Chart library: [TradingView Lightweight Charts](https://github.com/tradingview/lightweight-charts) v4.2.3 (Apache 2.0), bundled in `s33k3r/static/vendor/`.

## Helpers (Claude Code)

A Watcher that checks the running bot and a Builder that opens pull requests: see [deploy/team.md](deploy/team.md).
Quick health check any time: `s33k doctor`.
