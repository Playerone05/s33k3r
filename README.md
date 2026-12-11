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

## What the dashboard shows

| Panel | Meaning |
|---|---|
| Signal | `BUY YES` / `BUY NO` when our edge after fees beats `MIN_EDGE`; `NO TRADE`, `WAIT` (first minute / last seconds) or `STALE` (old data) otherwise |
| Window / Time left | Current KXBTC15M market and countdown |
| BTC now vs Start | Median of Coinbase, Kraken, Bitstamp, Gemini vs the window's reference price |
| Chance BTC finishes up | Ours (orange) vs Kalshi's mid price (blue), with a chart across the window |
| YES / NO | Kalshi bid/ask and our edge per $1 contract after the fee |
| BTC 1-min chart | Live candles (last bar updates every 2 s) with EMA 9/21, Bollinger (20, 2), this window's VWAP, the start price as a dashed line, an RSI 14 pane, and an **odds band** at the bottom of the chart: Kalshi's YES price (blue) and our chance (pink dashed), one point per minute, 50% dotted. Toggle each with the buttons above the chart; your choices are remembered. |
| Odds & edge / Scoreboard / Recent windows | Collapsible sections; each shows a one-line peek when closed. |
| Scoreboard | Brier score of ours vs Kalshi at 5 min and 1 min left, on settled windows. Lower is better. If ours isn't lower over a few hundred windows, we have no edge. |

## History + report card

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
2. **Paper**: log the trades a signal would take at real asks + fees, settle them, P&L per setup
3. **Backtest & train**: history + report card ✅ → calibration layer → trained model with weekly retrain, promoted only if it beats the current one on unseen windows after fees
4. **Live** (only if paper holds up): tiny stakes, daily loss cap, kill switch

## Ground rules

No future data in inputs · must beat Kalshi's own price · too-good backtest = bug ·
paper before money · "no trade" is a valid answer.

```bash
pip install pytest && python -m pytest -q   # offline tests
```

Chart library: [TradingView Lightweight Charts](https://github.com/tradingview/lightweight-charts) v4.2.3 (Apache 2.0), bundled in `s33k3r/static/vendor/`.
