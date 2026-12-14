"""Report card: replay the current price model over downloaded history.

    python -m s33k3r.report              # everything downloaded
    python -m s33k3r.report --days 30    # only the last 30 days

Answers four questions, at each checkpoint (14, 10, 5, 2, 1 min left):
  1. Accuracy  - Brier score: ours vs Kalshi's price vs a coin flip (lower = better)
  2. Honesty   - calibration: when we say 70%, does YES happen ~70% of the time?
  3. Money     - if we'd bought every signal at the ask + fee, what's the P&L?
  4. Luck?     - a 95% range on that P&L, so a lucky streak isn't mistaken for an edge

Spot price here is Coinbase's 1-minute close (the live bot uses a 4-exchange median),
and Kalshi prices are 1-minute candle closes, so treat results as a close approximation.
"""
from __future__ import annotations

import argparse
import json
import math
import time

from . import config
from .history import CHECKPOINTS, MINUTES, connect
from . import indicators
from . import rules as rules_mod
from .model import edge, fair_prob_yes, sigma_from_closes, taker_fee_per_contract

BINS = [(0.0, 0.1), (0.1, 0.2), (0.2, 0.3), (0.3, 0.4), (0.4, 0.5),
        (0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 0.9), (0.9, 1.0001)]
EDGE_BUCKETS = [(0.03, 0.05, "3–5¢"), (0.05, 0.10, "5–10¢"), (0.10, 1.0, "10¢+")]


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def _ci(xs):
    """95% range for the mean (normal approximation)."""
    if len(xs) < 2:
        return None, None
    m = _mean(xs)
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))
    h = 1.96 * sd / math.sqrt(len(xs))
    return m - h, m + h


def build_rows(db, since: float | None = None, rules: dict | None = None) -> list[dict]:
    """One row per (window, checkpoint) with our chance, Kalshi's quote and the outcome.
    Signals use the same rules as the live bot, including the momentum filters."""
    rules = rules or rules_mod.load()
    btc = {r["t"]: r["c"] for r in db.execute("SELECT t, c FROM btc_1m")}
    from . import setups as setups_mod
    setup, looks = None, CHECKPOINTS
    if rules.get("entry") in setups_mod.SETUPS:           # chart setups can fire any minute: look every minute
        bars = [dict(r) for r in db.execute("SELECT t, o, h, l, c, v FROM btc_1m ORDER BY t")]
        setup = setups_mod.Lookup(setups_mod.events(rules["entry"], bars))
        looks = MINUTES
    quotes = {(r["ticker"], r["secs_left"]): dict(r) for r in db.execute("SELECT * FROM hist_quotes")}
    q = "SELECT * FROM hist_windows WHERE result IN ('yes','no')"
    params: list = []
    if since:
        q += " AND close_ts >= ?"
        params.append(since)
    rows = []
    sides_hist: list[str] = []                     # this strategy's past trades, for the side-balance rule
    n_conf = int(rules.get("confirm_minutes") or 3)
    prev: list[str] = []                           # results of the windows right before this one (streak entry)
    last_close = None
    for w in db.execute(q + " ORDER BY close_ts", params):
        if last_close is None or abs(w["open_ts"] - last_close) > 1:
            prev = []                              # a gap in the history breaks the streak
        before = list(prev)
        prev.append(w["result"])
        prev, last_close = prev[-8:], w["close_ts"]
        strike, strike_est = w["strike"], False
        if not strike:  # fall back to Coinbase's minute before open (approximate)
            strike, strike_est = btc.get(int(w["open_ts"]) - 60), True
        if not strike:
            continue
        outcome = 1 if w["result"] == "yes" else 0
        traded = False
        for left in looks:
            t = int(w["close_ts"] - left)          # the moment we "look"
            spot = btc.get(t - 60)                 # close of the minute that just finished
            hist = [btc.get(t - 60 * k) for k in range(61, 0, -1)]
            hist = [h for h in hist if h]
            if not spot or len(hist) < 30:
                continue
            sigma = max(sigma_from_closes(hist) or 0, config.SIGMA_FLOOR)
            p = fair_prob_yes(spot, strike, sigma, left)
            qt = quotes.get((w["ticker"], left)) or {}
            yb, ya = qt.get("yes_bid"), qt.get("yes_ask")
            mid = (yb + ya) / 2 if yb is not None and ya is not None else None
            no_ask = (1 - yb) if yb else None      # buying NO = selling YES at the bid
            e_yes = edge(p, ya, config.FEE_CONTRACTS, config.FEE_RATE)
            e_no = edge(1 - p, no_ask, config.FEE_CONTRACTS, config.FEE_RATE)
            ind = {}
            if rules["trend_filter"] or rules["rsi_filter"]:
                ind = {"trend": "up" if indicators.ema(hist, 9)[-1] > indicators.ema(hist, 21)[-1] else "down",
                       "rsi": indicators.rsi(hist)}
            past = btc.get(t - 60 - 60 * n_conf)
            sig, _ = rules_mod.evaluate(rules, {
                "p": p, "secs_left": left, "yes_bid": yb, "yes_ask": ya, "no_ask": no_ask,
                "edge_yes": e_yes, "edge_no": e_no, "ind": ind, "move": math.log(spot / strike),
                "confirm": math.log(spot / past) if past else None, "strike_est": strike_est,
                "recent_sides": sides_hist, "prev_results": before, "now": t,
                "setups": {rules["entry"]: setup.at(t)} if setup else {}})
            side = sig if sig in ("YES", "NO") else None
            if side:
                e, price = (e_yes, ya) if side == "YES" else (e_no, no_ask)
            pnl = grd = None
            if side:
                won = outcome if side == "YES" else 1 - outcome
                pnl = won - price - taker_fee_per_contract(price, config.FEE_CONTRACTS, config.FEE_RATE)
                tr_up = indicators.ema(hist, 9)[-1] > indicators.ema(hist, 21)[-1]
                mv = math.log(spot / strike)
                agree = ((tr_up == (side == "YES")) + ((mv > 0) == (side == "YES")))
                grd = rules_mod.grade(e, agree)
                if not traded:
                    sides_hist.append(side)
                    traded = True
            rows.append({"ticker": w["ticker"], "close_ts": w["close_ts"], "left": left,
                         "p": p, "mid": mid, "outcome": outcome, "side": side, "sigma": sigma,
                         "edge": e if side else None, "pnl": pnl, "grade": grd})
    return rows


def summarize(rows: list[dict]) -> dict:
    out = {"generated": time.time(), "windows": len({r["ticker"] for r in rows}),
           "settings": {"min_edge": rules_mod.load()["min_edge"], "fee_rate": config.FEE_RATE,
                        "rules": rules_mod.load()},
           "checkpoints": [], "calibration": {}, "trades": {}}
    if rows:
        out["first"], out["last"] = min(r["close_ts"] for r in rows), max(r["close_ts"] for r in rows)
        out["yes_rate"] = _mean([r["outcome"] for r in {r["ticker"]: r for r in rows}.values()])

    for left in CHECKPOINTS:
        rs = [r for r in rows if r["left"] == left]
        both = [r for r in rs if r["mid"] is not None]
        out["checkpoints"].append({
            "left": left, "n": len(rs), "n_quoted": len(both),
            "ours": _mean([(r["p"] - r["outcome"]) ** 2 for r in rs]),
            # same windows for a fair head-to-head
            "ours_h2h": _mean([(r["p"] - r["outcome"]) ** 2 for r in both]),
            "kalshi": _mean([(r["mid"] - r["outcome"]) ** 2 for r in both]),
            "coinflip": 0.25 if rs else None,
        })

    for who, key in (("ours", "p"), ("kalshi", "mid")):
        cal = []
        rs = [r for r in rows if r[key] is not None and r["left"] in (300, 120)]
        for lo, hi in BINS:
            b = [r for r in rs if lo <= r[key] < hi]
            cal.append({"bin": f"{lo:.0%}–{min(hi, 1):.0%}", "n": len(b),
                        "said": _mean([r[key] for r in b]), "happened": _mean([r["outcome"] for r in b])})
        out["calibration"][who] = cal

    # Trades: first signal in each window only (no stacking bets on one window)
    first: dict[str, dict] = {}
    for r in sorted(rows, key=lambda r: (r["ticker"], -r["left"])):
        if r["side"] and r["ticker"] not in first:
            first[r["ticker"]] = r
    trades = list(first.values())

    def block(ts):
        pnl = [t["pnl"] for t in ts]
        lo, hi = _ci(pnl)
        return {"n": len(ts), "win_rate": _mean([1 if t["pnl"] > 0 else 0 for t in ts]),
                "expected_edge": _mean([t["edge"] for t in ts]), "avg_pnl": _mean(pnl),
                "total_pnl": sum(pnl) if pnl else 0.0, "ci_low": lo, "ci_high": hi}

    out["trades"]["all"] = block(trades)
    out["trades"]["by_checkpoint"] = {str(l): block([t for t in trades if t["left"] == l]) for l in CHECKPOINTS}
    out["trades"]["by_side"] = {s: block([t for t in trades if t["side"] == s]) for s in ("YES", "NO")}
    out["trades"]["by_edge"] = {lab: block([t for t in trades if lo <= t["edge"] < hi])
                                for lo, hi, lab in EDGE_BUCKETS}
    out["trades"]["by_grade"] = {g: block([t for t in trades if t.get("grade") == g]) for g in ("A", "B", "C")}
    out["trades"]["when"] = when_breakdown(trades)
    out["verdict"] = verdict(out)
    return out


def when_breakdown(trades: list[dict]) -> dict:
    """When signals work best: by hour of day and weekday (this computer's time zone) and by volatility."""
    def blk(ts):
        pnl = [t["pnl"] for t in ts]
        lo, hi = _ci(pnl)
        return {"n": len(ts), "avg_pnl": _mean(pnl), "ci_low": lo, "ci_high": hi,
                "win_rate": _mean([1 if t["pnl"] > 0 else 0 for t in ts])}
    by_hour = {h: [] for h in range(24)}
    by_day = {d: [] for d in range(7)}
    grid = {(d, h): [] for d in range(7) for h in range(24)}
    for t in trades:
        lt = time.localtime(t["close_ts"] - t["left"])
        by_hour[lt.tm_hour].append(t)
        by_day[lt.tm_wday].append(t)
        grid[(lt.tm_wday, lt.tm_hour)].append(t)
    sig = sorted(t["sigma"] for t in trades if t.get("sigma"))
    vol = {}
    if len(sig) >= 3:
        a, b = sig[len(sig) // 3], sig[2 * len(sig) // 3]
        per_hr = lambda x: x * 3600 ** 0.5 * 100  # noqa: E731
        vol = {f"calm (<{per_hr(a):.2f}%/hr)": blk([t for t in trades if t["sigma"] < a]),
               f"normal": blk([t for t in trades if a <= t["sigma"] < b]),
               f"wild (≥{per_hr(b):.2f}%/hr)": blk([t for t in trades if t["sigma"] >= b])}
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    return {"by_hour": {str(h): blk(v) for h, v in by_hour.items()},
            "by_weekday": {days[d]: blk(v) for d, v in by_day.items()},
            "grid": [[_mean([t["pnl"] for t in grid[(d, h)]]) for h in range(24)] for d in range(7)],
            "grid_n": [[len(grid[(d, h)]) for h in range(24)] for d in range(7)],
            "by_volatility": vol}


def verdict(rep: dict) -> list[str]:
    v = []
    cps = [c for c in rep["checkpoints"] if c["n_quoted"] >= 50]
    if not cps:
        return ["Not enough windows with Kalshi prices yet. Download more history (--days 30 or more)."]
    if any(c["kalshi"] is not None and c["kalshi"] > 0.30 for c in cps):
        v.append("WARNING: Kalshi's prices score worse than a coin flip. That's almost surely bad price data, "
                 "not a real result: don't trust this report. Tell Claude.")
    ga = (rep.get("trades", {}).get("by_grade") or {}).get("A") or {}
    if ga.get("n"):
        tag = " — above zero after fees" if ga.get("ci_low") is not None and ga["ci_low"] > 0 else ""
        v.append(f"Grade A calls: {ga['n']} of them, {ga['win_rate'] * 100:.0f}% right, "
                 f"{ga['avg_pnl'] * 100:+.1f}¢ per contract after fees{tag}.")
    beats = [c for c in cps if c["ours_h2h"] is not None and c["ours_h2h"] < c["kalshi"]]
    v.append(f"Accuracy: ours beats Kalshi's price at {len(beats)} of {len(cps)} checkpoints."
             + ("" if beats else " Kalshi's crowd is more accurate than our math right now."))
    t = rep["trades"]["all"]
    if t["n"] < 30:
        v.append(f"Trades: only {t['n']} signals. Too few to judge.")
    elif t["ci_low"] is not None and t["ci_low"] > 0:
        v.append(f"Trades: {t['n']} signals, avg {t['avg_pnl'] * 100:+.1f}¢ per contract, and the 95% range "
                 f"stays above zero. Promising, but watch its live calls for 1–2 weeks before trading on them.")
    elif t["ci_high"] is not None and t["ci_high"] < 0:
        v.append(f"Trades: {t['n']} signals, avg {t['avg_pnl'] * 100:+.1f}¢ per contract, clearly losing after fees. "
                 "The signals as they stand shouldn't be traded.")
    else:
        v.append(f"Trades: {t['n']} signals, avg {t['avg_pnl'] * 100:+.1f}¢ per contract, but the 95% range "
                 "includes zero. Can't tell edge from luck yet.")
    if t["n"] and t["expected_edge"] is not None and t["avg_pnl"] is not None:
        gap = (t["expected_edge"] - t["avg_pnl"]) * 100
        if gap > 2:
            v.append(f"Overconfidence: the model expected {t['expected_edge'] * 100:+.1f}¢ but got "
                     f"{t['avg_pnl'] * 100:+.1f}¢. This is what the calibration step will fix.")
    return v


# ------------------------------------------------------------------ output
def _f(x, pct=False, cents=False):
    if x is None:
        return "–"
    return f"{x:.0%}" if pct else f"{x * 100:+.1f}¢" if cents else f"{x:.4f}"


def print_report(rep: dict) -> None:
    print(f"\nREPORT CARD  ·  {rep['windows']} windows"
          + (f"  ·  YES settled {rep['yes_rate']:.0%} of the time" if rep.get("yes_rate") is not None else ""))
    print("\n1) Accuracy (Brier, lower = better; coin flip = 0.2500)")
    print(f"   {'left':>6} {'windows':>8} {'ours':>8} {'Kalshi':>8}   (head-to-head on windows with Kalshi prices)")
    for c in rep["checkpoints"]:
        print(f"   {c['left'] // 60:>4}m {c['n_quoted']:>8} {_f(c['ours_h2h']):>8} {_f(c['kalshi']):>8}"
              + ("   ← ours better" if c["ours_h2h"] is not None and c["kalshi"] is not None
                 and c["ours_h2h"] < c["kalshi"] else ""))
    print("\n2) Calibration at 5m & 2m left (said → happened)")
    for a, b in zip(rep["calibration"]["ours"], rep["calibration"]["kalshi"]):
        if a["n"] or b["n"]:
            print(f"   {a['bin']:>9}  ours: {_f(a['said'], pct=True):>4} → {_f(a['happened'], pct=True):>4} (n={a['n']:<5})"
                  f"  Kalshi: {_f(b['said'], pct=True):>4} → {_f(b['happened'], pct=True):>4} (n={b['n']})")
    t = rep["trades"]
    print(f"\n3) Signals (≥{rep['settings']['min_edge'] * 100:.0f}¢ edge, first per window, taker + fee)")
    print(f"   {'':>10} {'trades':>7} {'win%':>6} {'expected':>9} {'actual':>8} {'95% range':>18} {'total':>9}")

    def line(name, b):
        rng = f"{_f(b['ci_low'], cents=True)} … {_f(b['ci_high'], cents=True)}" if b["ci_low"] is not None else "–"
        print(f"   {name:>10} {b['n']:>7} {_f(b['win_rate'], pct=True):>6} {_f(b['expected_edge'], cents=True):>9} "
              f"{_f(b['avg_pnl'], cents=True):>8} {rng:>18} {b['total_pnl']:>+8.2f}$")
    line("all", t["all"])
    for k, b in t["by_checkpoint"].items():
        if b["n"]:
            line(f"{int(k) // 60}m left", b)
    for k, b in t["by_side"].items():
        if b["n"]:
            line(k, b)
    for k, b in t["by_edge"].items():
        if b["n"]:
            line(k, b)
    print("   — by grade (A = biggest edge + signals agreeing) —")
    for g in ("A", "B", "C"):
        b = (t.get("by_grade") or {}).get(g) or {}
        if b.get("n"):
            line(f"grade {g}", b)
    print("\nVerdict")
    for s in rep["verdict"]:
        print("   • " + s)
    print("\nSaved to data/report.json. The dashboard shows it at http://localhost:8000/report\n")


def compare_strategies(db, since: float | None = None) -> list[dict]:
    """The same report card for every strategy (blend ones are tested by `python -m s33k3r.blend`)."""
    from . import strategies as strat_mod
    out = []
    for st in strat_mod.load():
        if st["rules"].get("model") == "blend":
            out.append({"id": st["id"], "name": st["name"], "active": st["active"], "blend": True})
            continue
        tr = summarize(build_rows(db, since, st["rules"]))["trades"]
        out.append({"id": st["id"], "name": st["name"], "active": st["active"], **tr["all"],
                    "by_grade": tr.get("by_grade")})
    return out


def print_strategies(rows: list[dict]) -> None:
    print("\nSTRATEGIES SIDE BY SIDE (same windows, taker price + fee, first signal per window)")
    print(f"   {'strategy':<22} {'trades':>7} {'win%':>6} {'expected':>9} {'actual':>8} {'95% range':>18}")
    for r in rows:
        if r.get("blend"):
            print(f"   {r['name']:<22} {'tested by: python -m s33k3r.blend':>51}")
            continue
        rng = f"{_f(r['ci_low'], cents=True)} … {_f(r['ci_high'], cents=True)}" if r["ci_low"] is not None else "–"
        flag = "  ← above zero" if r["ci_low"] is not None and r["ci_low"] > 0 else ""
        print(f"   {r['name']:<22} {r['n']:>7} {_f(r['win_rate'], pct=True):>6} {_f(r['expected_edge'], cents=True):>9} "
              f"{_f(r['avg_pnl'], cents=True):>8} {rng:>18}{flag}")
    print()


def print_when(rep: dict) -> None:
    w = rep["trades"].get("when") or {}
    if not w or not rep["trades"]["all"]["n"]:
        return
    print("WHEN IT WORKS BEST (this computer's time zone)")
    days = w["by_weekday"]
    print("   " + "  ".join(f"{d} {_f(b['avg_pnl'], cents=True)} ({b['n']})" for d, b in days.items() if b["n"]))
    hours = sorted(((int(h), b) for h, b in w["by_hour"].items() if b["n"] >= 10),
                   key=lambda x: x[1]["avg_pnl"], reverse=True)
    if hours:
        best = ", ".join(f"{h}:00 {_f(b['avg_pnl'], cents=True)}" for h, b in hours[:3])
        worst = ", ".join(f"{h}:00 {_f(b['avg_pnl'], cents=True)}" for h, b in hours[-3:])
        print(f"   best hours: {best}\n   worst hours: {worst}   (hours with ≥10 trades; small samples are noisy)")
    for k, b in (w.get("by_volatility") or {}).items():
        if b["n"]:
            rng = f"{_f(b['ci_low'], cents=True)} … {_f(b['ci_high'], cents=True)}" if b["ci_low"] is not None else "–"
            print(f"   {k:<24} {b['n']:>6} trades  avg {_f(b['avg_pnl'], cents=True):>7}   95% {rng}")
    print()


def main() -> None:
    from . import strategies as strat_mod
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--coin", default=config.COIN, choices=list(config.COINS), help="which coin (default btc)")
    ap.add_argument("--days", type=float, default=None, help="only the most recent N days")
    ap.add_argument("--strategy", default=None,
                    help="strategy id to grade in full (default: the first one switched on), e.g. strong_momentum")
    a = ap.parse_args()
    config.use_coin(a.coin)
    db = connect()
    since = time.time() - a.days * 86400 if a.days else None
    items = strat_mod.load()
    st = (strat_mod.get(items, a.strategy) if a.strategy
          else next((x for x in items if x["active"] and x["rules"].get("model") != "blend"), items[0]))
    if st is None:
        raise SystemExit(f"No strategy '{a.strategy}'. Choose from: {', '.join(x['id'] for x in items)}")
    rep = summarize(build_rows(db, since, st["rules"]))
    rep["strategy"] = {"id": st["id"], "name": st["name"]}
    rep["strategies"] = compare_strategies(db, since)
    path = config.DB_PATH.parent / "report.json"
    path.write_text(json.dumps(rep, indent=1))
    print(f"\nStrategy graded in full: {st['name']}  (--strategy {st['id']})")
    print_report(rep)
    print_when(rep)
    print_strategies(rep["strategies"])


if __name__ == "__main__":
    main()
