"""Read-only BTC 15m experiment. Run python -m s33k3r.window_study --days 30."""
import argparse
import json
import math
from collections import Counter, defaultdict

from . import config, model, replay


def assess(r):
    """Experimental thresholds. A lean can exist even when the entry is WAIT."""
    mid = r["mid"]
    lean = "yes" if mid >= .55 else "no" if mid <= .45 else None
    out = dict(lean=lean, call=None, reason="unclear")
    if not lean:
        return out
    sign = 1 if lean == "yes" else -1
    price = r["ask"] if sign == 1 else 1 - r["bid"]
    p = r["p"] if sign == 1 else 1 - r["p"]
    # Shrink the uncalibrated estimate towards the contract midpoint.
    fair = .5 * (p + (mid if sign == 1 else 1 - mid))
    fill = round(price + .01, 8)
    cost = fill + model.taker_fee_per_contract(fill, contracts=1)
    edge = fair - cost
    out.update(cost=cost, edge=edge)
    if r["ask"] - r["bid"] > .03000001:
        out.update(reason="spread")
    elif fill > .85:
        out.update(reason="price")
    elif sign * r["move"] <= 0 or sign * r["confirm"] <= 0:
        out.update(reason="target or momentum")
    elif edge < .02:
        out.update(reason="edge")
    else:
        grade = "A" if edge >= .06 else "B" if edge >= .04 else "C"
        out.update(call=lean, grade=grade, reason="call")
    return out


def observe(w, left, quote, bars):
    t = int(w["close_ts"]) - left
    if not quote or not 0 < quote[0] <= quote[1] < 1:
        return None
    if not w["strike"] or not 0 < w["strike"] < math.inf:
        return None
    # Require uninterrupted completed candles. Never read the candle opening at t.
    if any(not 0 < (bars.get(i, {}).get("c") or 0) < math.inf
           for i in range(t - 3660, t, 60)):
        return None
    r = replay.snapshot(w, left, quote, bars)
    if not r or not math.isfinite(r["p"]):
        return None
    return assess(r)


def study(path, days=30):
    start, end, windows, bars, quotes = replay.load(path, days, None)
    counts = Counter()
    directions = defaultdict(Counter)
    groups = defaultdict(list)
    for w in windows:
        if w["close_ts"] <= start or not w["ticker"].startswith("KXBTC15M-"):
            continue
        counts["windows"] += 1
        taken = False
        for left in (600, 300):
            decision = observe(w, left, quotes.get(w["ticker"], {}).get(left), bars)
            if not decision:
                counts["missing_reads"] += 1
                continue
            if decision["lean"]:
                directions[left]["reads"] += 1
                directions[left]["right"] += int(decision["lean"] == w["result"])
            if taken:
                continue
            counts[decision["reason"]] += 1
            if decision["call"]:
                taken = True
                win = int(decision["call"] == w["result"])
                for key in ("all", decision["grade"], str(left)):
                    groups[key].append((win, decision["cost"]))
    if not counts["windows"]:
        raise ValueError("No settled KXBTC15M rounds in this period.")
    summary = {}
    for key, rows in groups.items():
        n = len(rows)
        wins = sum(win for win, cost in rows)
        paid = sum(cost for win, cost in rows)
        summary[key] = dict(n=n, wins=wins, win_rate=round(wins/n, 5),
                            break_even=round(paid/n, 5), net_usd=round(wins-paid, 2))
    return dict(start=start, end=end, counts=dict(counts), direction_by_seconds=dict(directions),
                paper_by_grade_and_seconds=summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=30)
    args = parser.parse_args()
    if args.days < 1:
        parser.error("days must be positive")
    print(json.dumps(study(config.DB_PATH, args.days), indent=2))
