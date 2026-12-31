"""Offline KXBTC15M replay. No live signals, order entry or settings writes."""
import argparse
import csv
import json
import math
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from . import config, model, replay, rules, strategies

DAY = 86400
BASE = "Strong Momentum"
FILTERS = (BASE, "Tight", "Flow", "Tight + flow", "Price cap", "Late", "Persistent", "V2")
MINUTES = range(720, 119, -60)


def pressure(folder, start, end):
    """Binance spot BTCUSDT daily 1m files, microsecond open times."""
    result = {}
    for d in range(start // DAY - 1, end // DAY):
        path = folder / f"{date(1970, 1, 1) + timedelta(days=d)}.csv"
        with path.open() as f:
            for row in csv.reader(f):
                t = int(row[0]) // 1000000
                total, buy = float(row[5]), float(row[9])
                if t // DAY != d or t % 60 or not 0 <= buy <= total < math.inf or t in result:
                    raise ValueError(f"Invalid flow row in {path}")
                result[t] = (total, buy)
    return result


def imbalance(flow, t, minutes):
    rows = [flow.get(t - 60 * i) for i in range(1, minutes + 1)]
    if None in rows:
        return None
    volume = sum(row[0] for row in rows)
    return 2 * sum(row[1] for row in rows) / volume - 1 if volume else None


def allowed(name, row, side):
    sign = 1 if side == "YES" else -1
    price = row["ask"] if sign == 1 else 1 - row["bid"]
    tight = row["ask"] - row["bid"] <= .02000001
    agrees = all(x is not None and sign * x > 0 for x in row["flow"])
    cap = price <= .75000001
    persistent = sign * row["one"] > 0 and sign * row["five"] > 0
    return {BASE: True, "Tight": tight, "Flow": agrees, "Tight + flow": tight and agrees,
            "Price cap": cap, "Late": row["left"] <= 420, "Persistent": persistent,
            "V2": tight and agrees and cap}[name]


def cost(price, size, grid=.01):
    """Single taker fill, rounded model fee then rounded cash debit."""
    fee = math.ceil(.07 * size * price * (1-price) * 1e6 - 1e-8) / 1e6
    return math.ceil((size * price + fee) / grid - 1e-8) * grid


def signals(rows, recent, size):
    spec = strategies.preset_rules("strong_momentum")
    pending = set(FILTERS)
    for r in rows:
        p, bid, ask = r["p"], r["bid"], r["ask"]
        ctx = dict(p=p, secs_left=r["left"], yes_bid=bid, yes_ask=ask, no_ask=1-bid,
                   edge_yes=model.edge(p, ask, size), edge_no=model.edge(1-p, 1-bid, size),
                   move=r["move"], confirm=r["confirm"], ind={})
        for name in tuple(pending):
            side, _ = rules.evaluate(spec, dict(ctx, recent_sides=recent[name][-10:]))
            if side not in ("YES", "NO") or not allowed(name, r, side):
                continue
            recent[name].append(side)
            pending.remove(name)
            yield name, side, r["left"]


def simulate(windows, bars, quotes, flow, start, end, size):
    recent = {name: [] for name in FILTERS}
    trades = {name: [] for name in FILTERS}
    coverage = Counter()
    for w in windows:
        close = int(w["close_ts"])
        if not start < close <= end or not w["ticker"].startswith("KXBTC15M-"):
            continue
        coverage["settled"] += 1
        book = quotes.get(w["ticker"], {})
        rows = []
        for left in MINUTES:
            t = close-left
            q = book.get(left)
            if not q or not 0 < q[0] <= q[1] < 1 or not w["strike"] or w["strike"] <= 0:
                continue
            if any(not 0 < (bars.get(i, {}).get("c") or 0) < math.inf for i in range(t-3660, t, 60)):
                continue
            r = replay.snapshot(w, left, q, bars)
            hist = r.pop("hist")
            r.update(flow=(imbalance(flow, t, 1), imbalance(flow, t, 5)),
                     one=hist[-1]["c"] - hist[-2]["c"], five=hist[-1]["c"] - hist[-6]["c"])
            coverage["readings"] += 1
            coverage["flow_missing"] += int(None in r["flow"])
            rows.append(r)
        if rows:
            coverage["usable"] += 1
        for name, side, left in signals(rows, recent, size):
            def entry(key):
                pair = book.get(key)
                if pair and 0 < pair[0] <= pair[1] < 1:
                    return pair[1] if side == "YES" else 1-pair[0]
                return None
            trades[name].append(((close-start-1)//DAY, side.lower() == w["result"],
                                 entry(left), entry(left-60), side, left, w["ticker"], close-left))
    return trades, dict(coverage)


def stats(trades, days, size, slip=1, delay=False, grid=.01):
    daily = np.zeros(days)
    peak = equity = dd = paid = wins = n = 0
    for day, win, ask, later, side, left, ticker, when in trades:
        price = later if delay else ask
        if price is None or price + slip/100 >= 1:
            continue
        debit = cost(price + slip/100, size, grid)
        net = int(win)*size - debit
        paid += debit
        equity += net
        peak = max(peak, equity)
        dd = max(dd, peak-equity)
        daily[day] += net
        wins += int(win)
        n += 1
    return dict(n=n, skipped=len(trades)-n, wins=wins, paid=round(paid, 4),
                net=round(equity, 4), drawdown=round(dd, 4),
                weekly=[round(float(sum(daily[i:i+7])), 4) for i in range(0, days, 7)]), daily


def interval(daily):
    rng = np.random.default_rng(20261231)
    totals = rng.choice(daily, (20000, len(daily))).sum(axis=1)
    return np.quantile(totals, [.025, .975]).round(4).tolist()


def evaluate(data, start, end, names, size=10):
    days = (end-start)//DAY
    trades, coverage = simulate(*data, start, end, size)
    bench = stats(trades[BASE], days, size)[1]
    result = {}
    for name in names:
        rows = trades[name]
        main, daily = stats(rows, days, size)
        for key, args in {"zero": dict(slip=0), "two": dict(slip=2), "three": dict(slip=3),
                          "direct": dict(grid=.0001), "delay60": dict(delay=True)}.items():
            alt = stats(rows, days, size, **args)[0]
            main[key] = alt["net"]
            if key == "delay60":
                main["late_skips"] = alt["skipped"]
        main["by_side"] = {side: stats([r for r in rows if r[4] == side], days, size)[0]["net"]
                           for side in ("YES", "NO")}
        main.update(net_ci=interval(daily), difference_ci=interval(daily-bench),
                    without_best_day=round(float(daily.sum()-daily.max()), 4))
        result[name] = main
    return dict(coverage=coverage, results=result)


def select(results):
    # Rank on stressed profit, then ordinary profit. Negative results are diagnostic only.
    eligible = [n for n in FILTERS[1:] if results[n]["n"] >= 50]
    return max(eligible, key=lambda n: (results[n]["two"], results[n]["net"])) if eligible else None


def run(path, folder, end, phase):
    first = end - 48*DAY
    _, _, windows, bars, quotes = replay.load(path, 48, end)
    flow = pressure(folder, first, end)
    data = windows, bars, quotes, flow
    split = end - 14*DAY
    dev = evaluate(data, split-14*DAY, split, FILTERS)
    if dev["coverage"].get("usable", 0) < 0.9 * 14 * 96:
        raise ValueError("Too few usable development rounds. Check quote and BTC history.")
    selected = select(dev["results"])
    out = dict(development=dev, selected=selected)
    if phase == "all" and selected:
        for label, a, b in [("later", split, end), ("earlier", first, split-14*DAY)]:
            out[label] = evaluate(data, a, b, (BASE, selected))
            out[label+"_single"] = evaluate(data, a, b, (BASE, selected), 1)
        out["continuous"] = evaluate(data, first, end, (BASE, selected))
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", type=Path, default=config.DB_PATH)
    ap.add_argument("--flow", type=Path, required=True)
    ap.add_argument("--end", type=date.fromisoformat, required=True, help="exclusive UTC day for window starts")
    ap.add_argument("--phase", choices=["development", "all"], default="development")
    args = ap.parse_args()
    print(json.dumps(run(args.db, args.flow, (args.end-date(1970, 1, 1)).days*DAY, args.phase), indent=2))
