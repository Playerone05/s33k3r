"""Proof tracker: is the Early-blend grade-A edge real in live trading?

The backtest said grade-A early calls make about +5¢ per contract after fees. Live, each call wins or
loses ~50¢, so luck is 10x the edge and it takes hundreds of calls to know. This module keeps the score
honestly:

* Only settled grade-A calls (graded on edge alone, exactly like the backtest) for the headline strategy.
* Only calls made under the CURRENT rules. Change the strategy's rules and the count starts over —
  tweaking after seeing results is how fake edges get made.
* Pass / stop lines are fixed here, written down BEFORE any results came in. Don't move them.
* Several coins can feed one combined record, but a coin only counts once its own backtest showed
  grade A above zero (its data/<coin>/blend_report.json). Other coins are shown, not counted.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import sqlite3
from pathlib import Path

from . import config
from . import rules as rules_mod

# Decided Dec 19, 2026, before any live grade-A results. Do not change after seeing results.
LINES = {
    "backtest": 0.05,        # what the backtest promised, per contract after fees
    "check_n": 100,          # first real checkpoint
    "go_small_mean": 0.02,   # at 100+ calls: average at least +2¢ -> trade 1 contract with a loss cap
    "stop_mean": 0.0,        # at 100+ calls: average below 0 -> stop, it's broken
    "stop_upper": 0.02,      # at 100+ calls: even the top of the 95% range is under +2¢ -> stop
    "early_stop_n": 30,      # before 100: stop only on a disaster (whole 95% range below zero)
}


# Calls made before Dec 26, 2026 used Kalshi's market list, which ran many seconds late: they were scored on prices
# nobody could buy at. The mark keeps them out of the record. Change it only if the source of prices changes again.
QUOTES = "b1-"


def rules_sig(rules: dict | None) -> str:
    """Short fingerprint of a strategy's rules and the price source. Same rules -> same fingerprint."""
    return QUOTES + hashlib.sha1(json.dumps(rules or {}, sort_keys=True).encode()).hexdigest()[:10]


def coin_dir(coin: str) -> Path:
    return config.ROOT / "data" if coin == "btc" else config.ROOT / "data" / coin


def current_sig(coin: str, strategy: str) -> str | None:
    """Fingerprint of the strategy's rules as saved for that coin (None if no saved setup)."""
    try:
        sts = json.loads((coin_dir(coin) / "strategies.json").read_text())
    except (OSError, ValueError):
        return None
    st = next((s for s in sts if s.get("id") == strategy), None)
    return rules_sig(st.get("rules")) if st else None


def backtest_ok(coin: str) -> dict:
    """Did this coin's own backtest show grade A above zero? (blend --strategy early_blend --coin X)"""
    try:
        rep = json.loads((coin_dir(coin) / "blend_report.json").read_text())
    except (OSError, ValueError):
        return {"ok": False, "why": "no backtest yet"}
    a = ((rep.get("strategy_check") or {}).get("by_grade") or {}).get("A") or {}
    if not a.get("n"):
        return {"ok": False, "why": "backtest has no grade-A calls"}
    lo, avg = a.get("ci_low"), a.get("avg_pnl")
    ok = lo is not None and lo > 0
    return {"ok": ok, "n": a["n"], "avg": avg, "lo": lo, "hi": a.get("ci_high"),
            "why": "backtest grade A above zero" if ok else "backtest grade A not clearly above zero"}


def counts_toward(coin: str, bt: dict | None = None) -> bool:
    """BTC is the coin the +5¢ was proven on (full year, all 4 quarters), so it always counts.
    Any other coin counts only once its own backtest shows grade A clearly above zero."""
    return coin == "btc" or bool((bt or backtest_ok(coin))["ok"])


def coin_calls(coin: str, strategy: str, sig: str | None, db: sqlite3.Connection | None = None) -> dict:
    """Settled grade-A (edge-only) calls for one coin under the current rules, plus how many were dropped."""
    path = coin_dir(coin) / "s33k3r.db"
    own = db is None
    if own:
        if not path.exists():
            return {"rows": [], "older_rules": 0, "found": False}
        try:
            db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        except sqlite3.Error:
            return {"rows": [], "older_rules": 0, "found": False}
    db.row_factory = sqlite3.Row
    try:
        cols = {r[1] for r in db.execute("PRAGMA table_info(calls)")}
        if not cols:
            return {"rows": [], "older_rules": 0, "found": True}
        rows = [dict(r) for r in db.execute(
            "SELECT * FROM calls WHERE result!='' AND strategy=? ORDER BY opened_ts", [strategy])]
    except sqlite3.Error:
        return {"rows": [], "older_rules": 0, "found": False}
    finally:
        if own:
            db.close()
    a = [r for r in rows if r.get("edge") is not None and rules_mod.grade(r["edge"]) == "A"]
    # only calls made on real order book prices, under the current rules
    keep = [r for r in a if (r.get("rules_sig") or "").startswith(QUOTES) and sig in (None, r["rules_sig"])]
    for r in keep:
        r["coin"] = coin
    return {"rows": keep, "older_rules": len(a) - len(keep), "found": True}


def stats(pnl: list[float]) -> dict:
    n = len(pnl)
    if not n:
        return {"n": 0, "avg": None, "lo": None, "hi": None, "sd": None, "wins": 0, "total": 0.0}
    avg = sum(pnl) / n
    sd = math.sqrt(sum((x - avg) ** 2 for x in pnl) / (n - 1)) if n > 1 else None
    half = 1.96 * sd / math.sqrt(n) if sd is not None else None
    return {"n": n, "avg": avg, "sd": sd, "lo": avg - half if half is not None else None,
            "hi": avg + half if half is not None else None,
            "wins": sum(1 for x in pnl if x > 0), "total": round(sum(pnl), 4)}


def calls_needed(sd: float | None, edge: float = LINES["backtest"]) -> int:
    """Calls needed for the 95% range to sit above zero if the true edge is `edge`."""
    s = sd if sd else 0.48
    return math.ceil((1.96 * s / edge) ** 2)


def verdict(st: dict) -> dict:
    """Where the live record stands against the fixed lines."""
    n, avg, lo, hi = st["n"], st["avg"], st["lo"], st["hi"]
    L = LINES
    if n == 0:
        return {"stage": "collecting", "label": "Collecting", "text": "No settled grade-A calls yet."}
    if n >= L["early_stop_n"] and hi is not None and hi < 0:
        return {"stage": "stop", "label": "Stop", "text": "Even the best case is below zero. The edge isn't showing up live."}
    if n < L["check_n"]:
        return {"stage": "collecting", "label": "Collecting",
                "text": f"{L['check_n'] - n} more calls to the first checkpoint. Too early to judge — watch only."}
    if avg < L["stop_mean"] or (hi is not None and hi < L["stop_upper"]):
        return {"stage": "stop", "label": "Stop",
                "text": "Below the stop line at the checkpoint. Something is different live (prices, fills or timing)."}
    if lo is not None and lo > 0:
        return {"stage": "proven", "label": "Proven",
                "text": "The whole 95% range is above zero. The edge holds live."}
    if avg >= L["go_small_mean"]:
        return {"stage": "go_small", "label": "Go small",
                "text": "Matching the backtest so far. OK to trade 1 contract per call with a hard loss cap; keep counting."}
    return {"stage": "collecting", "label": "Keep watching",
            "text": "Between the lines: not broken, not proven. Keep watching."}


def build(strategy: str, coins: list[str], own_coin: str, own_db: sqlite3.Connection | None = None,
          own_sig: str | None = None) -> dict:
    """The whole proof record: combined (only coins whose backtest passed), plus each coin."""
    per, counted = [], []
    for c in coins:
        sig = own_sig if c == own_coin and own_sig else current_sig(c, strategy)
        cc = coin_calls(c, strategy, sig, own_db if c == own_coin else None)
        bt = backtest_ok(c)
        counts = counts_toward(c, bt)
        st = stats([r["pnl"] for r in cc["rows"]])
        per.append({"coin": c, "name": config.COINS.get(c, {}).get("name", c.upper()), "counts": counts,
                    "backtest": bt, "running": cc["found"], "older_rules": cc["older_rules"], **st})
        if counts:
            counted += cc["rows"]
    counted.sort(key=lambda r: r["opened_ts"])
    st = stats([r["pnl"] for r in counted])
    cum, run, sq = [], 0.0, 0.0
    for i, r in enumerate(counted, 1):
        run += r["pnl"]; sq += r["pnl"] ** 2
        avg = run / i
        half = 1.96 * math.sqrt(max(0.0, (sq - i * avg * avg) / (i - 1)) / i) if i > 1 else None
        cum.append({"t": r["opened_ts"], "n": i, "total": round(run, 4), "avg": round(avg, 5), "coin": r["coin"],
                    "lo": round(avg - half, 5) if half is not None else None,
                    "hi": round(avg + half, 5) if half is not None else None})
    fills = [r for r in counted if r.get("ask_size") is not None]
    thin = [r for r in fills if r["ask_size"] < 10]
    return {"strategy": strategy, "lines": LINES, **st, "verdict": verdict(st),
            "needed": calls_needed(st["sd"]), "coins": per, "series": cum,
            "fills": {"known": len(fills), "thin": len(thin),
                      "avg_size": (sum(r["ask_size"] for r in fills) / len(fills)) if fills else None},
            "recent": [{k: r.get(k) for k in ("coin", "opened_ts", "side", "price", "secs_left", "edge",
                                              "ask_size", "result", "pnl")} for r in counted[-15:][::-1]]}


def to_csv(strategy: str, coins: list[str], own_coin: str, own_db=None, own_sig=None) -> str:
    """Every counted call, one row each — the record you can share."""
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["coin", "ticker", "called_at_utc", "secs_left", "side", "price", "fee", "edge",
                "contracts_at_ask", "result", "pnl_per_contract", "rules_sig"])
    import datetime as dt
    for c in coins:
        if not counts_toward(c):
            continue
        sig = own_sig if c == own_coin and own_sig else current_sig(c, strategy)
        for r in coin_calls(c, strategy, sig, own_db if c == own_coin else None)["rows"]:
            w.writerow([c, r.get("ticker"), dt.datetime.fromtimestamp(r["opened_ts"], dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
                        round(r["secs_left"] or 0), r["side"], round(r["price"], 2), r["fee"], round(r["edge"], 4),
                        r.get("ask_size"), r["result"], round(r["pnl"], 4), r.get("rules_sig") or ""])
    return out.getvalue()


def main() -> None:
    """python -m s33k3r.proof  — print where the live grade-A proof stands (reads the saved calls)."""
    try:
        coins = (config.ROOT / "data" / ".watch_coins").read_text().strip().split(",")
    except OSError:
        coins = config.WATCH_COINS
    coins = [c for c in coins if c in config.COINS] or ["btc"]
    d = build("early_blend", coins, own_coin="")
    c = lambda x: "–" if x is None else f"{x * 100:+.1f}¢"
    print(f"\nEarly blend · grade A · live proof  (watching {', '.join(coins)})")
    print(f"  {d['verdict']['label'].upper()}: {d['verdict']['text']}")
    print(f"  {d['n']} calls · {d['wins']} won · average {c(d['avg'])} per contract · 95% range {c(d['lo'])} to {c(d['hi'])}")
    print(f"  backtest promised {c(LINES['backtest'])} · about {d['needed']} calls needed to prove it\n")
    for x in d["coins"]:
        tag = "counts" if x["counts"] else f"shown only ({x['backtest']['why']})"
        print(f"  {x['name']:<9} {x['n']:>4} calls  {c(x['avg']):>8}   {tag}"
              + (f"  · {x['older_rules']} older-rules calls not counted" if x["older_rules"] else ""))
    print()


if __name__ == "__main__":
    main()
