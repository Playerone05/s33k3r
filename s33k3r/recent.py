"""Does the model do better if it learns from the last 90 days only, instead of all history?

    python -m s33k3r.recent                 # BTC
    python -m s33k3r.recent --coins eth,sol

Fixed on Dec 28, 2026, before seeing any result. One setting, one test. Don't try 60 or 120 days and keep the best:
  * same inputs, same rules, same grades, retrained every 7 days; only the training rounds differ
  * judged only on rounds from Sep 1, 2026 on, when Kalshi's prices were already sharp
  * BETTER means: more accurate 14 minutes before the end (where the bot enters), with the whole 95% range on the good
    side, AND its Early blend calls made at least as much money in total as the current model's
  * more grade-A calls alone is not a win: a model trained on less data is noisier and can see edges that aren't there
Changes nothing: it only reads the history and writes data/recent_report.json.
"""
from __future__ import annotations

import argparse
import calendar
import json
import os
import time

from . import blend, config, history, strategies

DAYS = 90
SINCE = calendar.timegm((2026, 9, 1, 0, 0, 0))
STRATEGY = "early_blend"
MIN_ROUNDS = 2_000
MIN_A = 30


def predictions(rows: list[dict], since: float = SINCE, days: float = DAYS, min_train_days: float = 10,
                test_days: float = 7) -> list[dict]:
    """Each week is predicted by two models that only saw earlier rounds: `q` (all history) and `q90` (last `days`)."""
    if not rows:
        return []
    start = min(r["close_ts"] for r in rows) + min_train_days * 86400       # the same weeks as the main backtest
    last, out = max(r["close_ts"] for r in rows), []
    while start <= last:
        end = start + test_days * 86400
        test = [r for r in rows if start <= r["close_ts"] < end and r["close_ts"] >= since]
        train = [r for r in rows if r["close_ts"] < start] if test else []
        if train:
            every = blend.fit_all(train)
            new = blend.fit_all([r for r in train if r["close_ts"] >= start - days * 86400])
            for r, a, b in zip(test, blend.predict_rows(every, test), blend.predict_rows(new, test)):
                if a is not None and b is not None:
                    out.append({**r, "q": a, "q90": b})
        start = end
    return out


def compare(oos: list[dict], rules: dict) -> dict:
    early = [r for r in oos if r["left"] == blend.CHECKPOINTS[0]]
    err = lambda r, k: (r[k] - r["outcome"]) ** 2  # noqa: E731

    def diff(a, b):                                                        # below zero = `a` is more accurate
        xs = [err(r, a) - err(r, b) for r in early]
        lo, hi = blend._ci(xs)
        return {"avg": blend._mean(xs), "low": lo, "high": hi}

    def calls(key):
        ts = blend.simulate(oos, rules, key)
        return {"all": blend.block(ts), "a": blend.block([t for t in ts if t["grade"] == "A"])}

    return {"rounds": len(early), "first": min((r["close_ts"] for r in early), default=None),
            "last": max((r["close_ts"] for r in early), default=None),
            "vs_current": diff("q90", "q"), "vs_kalshi": diff("q90", "mid"), "current_vs_kalshi": diff("q", "mid"),
            "current": calls("q"), "recent": calls("q90")}


def verdict(r: dict) -> str:
    d, new, old = r["vs_current"], r["recent"], r["current"]
    if r["rounds"] < MIN_ROUNDS or d["high"] is None:
        return f"NOT ENOUGH: {r['rounds']:,} rounds since September, needs {MIN_ROUNDS:,}."
    if d["high"] >= 0:
        return "DROP IT: learning from 90 days is not reliably more accurate than learning from everything."
    if new["all"]["total_pnl"] < old["all"]["total_pnl"]:
        return "DROP IT: more accurate, but its calls made less money in total than the current model's."
    a = new["a"]
    if a["n"] >= MIN_A and a["ci_low"] is not None and a["ci_low"] > 0:
        return "BETTER, and its grade-A calls made money. Next: watch it on new live rounds before trusting it."
    return "BETTER MODEL, BUT NO EDGE YET: more accurate, but its grade-A calls are too few or don't clearly make money."


def run(coin: str) -> dict:
    config.use_coin(coin)
    db = history.connect()
    st = strategies.get(strategies.load(), STRATEGY)
    rules = st["rules"] if st else strategies.preset_rules(STRATEGY)
    r = compare(predictions(blend.feature_rows(db)), rules)
    r = {"coin": coin, "when": time.time(), "days": DAYS, **r}
    r["verdict"] = verdict(r)
    out = config.DB_PATH.parent / "recent_report.json"
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(r, indent=1))
    os.replace(tmp, out)
    return r


def show(r: dict) -> str:
    day = lambda t: time.strftime("%b %d", time.gmtime(t)) if t else "–"  # noqa: E731
    c = lambda v: "–" if v is None else f"{v * 100:+.1f}¢"  # noqa: E731
    s = lambda d: "–" if d["low"] is None else f"{d['avg'] * 1e4:+.1f} (range {d['low'] * 1e4:+.1f} to {d['high'] * 1e4:+.1f})"  # noqa: E731
    row = lambda n, b: (f"  {n:<22} {b['all']['n']:>9,} {c(b['all']['avg_pnl']):>8} {b['a']['n']:>9,} {c(b['a']['avg_pnl']):>8}"  # noqa: E731
                        f"   {c(b['a']['ci_low'])} to {c(b['a']['ci_high'])}")
    return "\n".join([
        f"{r['coin'].upper()} · learn from the last {r['days']} days only? {r['rounds']:,} rounds, {day(r['first'])} to {day(r['last'])}",
        "  Accuracy 14 minutes before the end (error points, below 0 = better):",
        f"    90 days vs current model: {s(r['vs_current'])}",
        f"    90 days vs Kalshi:        {s(r['vs_kalshi'])}",
        f"    current model vs Kalshi:  {s(r['current_vs_kalshi'])}",
        "  Early blend              all calls     each   grade A     each   grade A range",
        row("current (all history)", r["current"]), row("last 90 days", r["recent"]),
        "  " + r["verdict"]])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--coins", default="btc", help="comma list (default btc)")
    a = ap.parse_args()
    for coin in [x.strip().lower() for x in a.coins.split(",") if x.strip()]:
        print(show(run(coin)))


if __name__ == "__main__":
    main()
