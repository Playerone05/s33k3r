"""Blended model: use Kalshi's price as an input instead of something to beat.

    python -m s33k3r.blend                 # walk-forward test + train the live model
    python -m s33k3r.blend --test-days 5   # shorter test chunks

For each checkpoint (14, 10, 5, 2, 1 min left) a small logistic regression
combines:
    Kalshi's mid price, our math chance, BTC momentum (1m, 5m), RSI,
    EMA trend, volatility and the bid/ask spread.

Walk-forward test (no peeking): train on every window before a date, predict the
next chunk of days it has never seen, roll forward, repeat. Only those unseen
predictions are scored. The blend is allowed to drive live signals only if it
passes the gate: better than Kalshi's own price on unseen windows AND simulated
trades after fees with a 95% range above zero.
"""
from __future__ import annotations

import argparse
import json
import math
import time

import numpy as np

from . import config, indicators
from . import rules as rules_mod
from .history import CHECKPOINTS, connect
from .model import fair_prob_yes, sigma_from_closes, taker_fee_per_contract

FEATURES = ["kalshi", "ours", "gap", "mom1", "mom5", "rsi", "trend", "vol", "spread"]
SIG_REF = 9e-5          # typical BTC per-second volatility, for the vol feature
L2 = 2.0                # ridge penalty (bigger = simpler model)
EDGE_BUCKETS = [(0.0, 0.03, "<3¢"), (0.03, 0.05, "3–5¢"), (0.05, 0.10, "5–10¢"), (0.10, 1.0, "10¢+")]


def logit(p: float) -> float:
    p = min(max(p, 0.005), 0.995)
    return math.log(p / (1 - p))


def sigmoid(x):
    return 1 / (1 + np.exp(-x))


# --------------------------------------------------------------- features
def features(p: float, mid: float, yes_bid: float, yes_ask: float, closes: list[float],
             sigma: float) -> list[float]:
    """Feature vector for one moment. `closes`: recent 1-min BTC closes, oldest first, last = now."""
    spot = closes[-1]
    s1 = spot * sigma * math.sqrt(60)
    mom1 = (spot - closes[-2]) / s1 if len(closes) >= 2 and s1 else 0.0
    mom5 = (spot - closes[-6]) / (s1 * math.sqrt(5)) if len(closes) >= 6 and s1 else 0.0
    r = indicators.rsi(closes)
    trend = 1.0 if indicators.ema(closes, 9)[-1] > indicators.ema(closes, 21)[-1] else -1.0
    lk, lo = logit(mid), logit(p)
    return [lk, lo, lo - lk, max(min(mom1, 5), -5), max(min(mom5, 5), -5),
            ((r if r is not None else 50) - 50) / 50, trend, math.log(sigma / SIG_REF),
            (yes_ask - yes_bid) if yes_ask is not None and yes_bid is not None else 0.02]


def feature_rows(db, since: float | None = None) -> list[dict]:
    """One row per (window, checkpoint) with features, quotes and outcome."""
    btc = {r["t"]: r["c"] for r in db.execute("SELECT t, c FROM btc_1m")}
    quotes = {(r["ticker"], r["secs_left"]): dict(r) for r in db.execute("SELECT * FROM hist_quotes")}
    q, params = "SELECT * FROM hist_windows WHERE result IN ('yes','no')", []
    if since:
        q += " AND close_ts >= ?"
        params.append(since)
    rows = []
    for w in db.execute(q + " ORDER BY close_ts", params):
        strike = w["strike"] or btc.get(int(w["open_ts"]) - 60)
        if not strike:
            continue
        for left in CHECKPOINTS:
            qt = quotes.get((w["ticker"], left))
            if not qt or qt["yes_bid"] is None or qt["yes_ask"] is None:
                continue
            t = int(w["close_ts"] - left)
            closes = [btc.get(t - 60 * k) for k in range(61, 0, -1)]   # minutes that have finished
            closes = [c for c in closes if c]
            if len(closes) < 30:
                continue
            sigma = max(sigma_from_closes(closes) or 0, config.SIGMA_FLOOR)
            p = fair_prob_yes(closes[-1], strike, sigma, left)
            yb, ya = qt["yes_bid"], qt["yes_ask"]
            mid = (yb + ya) / 2
            rows.append({"ticker": w["ticker"], "close_ts": w["close_ts"], "left": left,
                         "outcome": 1 if w["result"] == "yes" else 0, "p": p, "mid": mid,
                         "yes_bid": yb, "yes_ask": ya,
                         "strike": strike, "spot": closes[-1], "sigma": sigma,
                         "move3": (closes[-1] - closes[-4]) / closes[-4] if len(closes) >= 4 and closes[-4] else 0.0,
                         "x": features(p, mid, yb, ya, closes, sigma),
                         "ind": {"trend": "up" if indicators.ema(closes, 9)[-1] > indicators.ema(closes, 21)[-1] else "down",
                                 "rsi": indicators.rsi(closes)}})
    return rows


# ------------------------------------------------------------------ model
def fit(X: np.ndarray, y: np.ndarray, l2: float = L2) -> dict:
    """Ridge logistic regression (Newton's method). Features are standardized."""
    mu = X.mean(axis=0)
    sd = X.std(axis=0)
    sd[sd < 1e-9] = 1.0
    Z = np.hstack([np.ones((len(X), 1)), (X - mu) / sd])
    w = np.zeros(Z.shape[1])
    pen = np.full(Z.shape[1], l2)
    pen[0] = 0.0
    for _ in range(50):
        pr = sigmoid(Z @ w)
        g = Z.T @ (pr - y) + pen * w
        H = (Z * (pr * (1 - pr))[:, None]).T @ Z + np.diag(pen) + 1e-9 * np.eye(len(w))
        step = np.linalg.solve(H, g)
        w -= step
        if np.abs(step).max() < 1e-8:
            break
    return {"w": w.tolist(), "mu": mu.tolist(), "sd": sd.tolist()}


def predict(m: dict, X) -> np.ndarray:
    X = np.atleast_2d(np.asarray(X, dtype=float))
    Z = np.hstack([np.ones((len(X), 1)), (X - np.array(m["mu"])) / np.array(m["sd"])])
    return np.clip(sigmoid(Z @ np.array(m["w"])), 0.001, 0.999)


def fit_all(rows: list[dict], cols: list[int] | None = None) -> dict:
    out = {}
    for left in CHECKPOINTS:
        rs = [r for r in rows if r["left"] == left]
        if len(rs) < 50:
            continue
        X = np.array([[r["x"][i] for i in (cols or range(len(FEATURES)))] for r in rs])
        out[str(left)] = fit(X, np.array([r["outcome"] for r in rs], dtype=float))
    return out


def predict_rows(models: dict, rows: list[dict], cols: list[int] | None = None) -> list[float | None]:
    out = []
    for r in rows:
        m = models.get(str(r["left"]))
        out.append(None if m is None else float(predict(m, [[r["x"][i] for i in (cols or range(len(FEATURES)))]])[0]))
    return out


# ------------------------------------------------------------ walk-forward
def walk_forward(rows: list[dict], min_train_days: float = 10, test_days: float = 7) -> list[dict]:
    """Out-of-sample predictions: each chunk is predicted by a model trained only on earlier windows."""
    if not rows:
        return []
    t0, t1 = min(r["close_ts"] for r in rows), max(r["close_ts"] for r in rows)
    start = t0 + min_train_days * 86400
    out = []
    while start <= t1:
        end = start + test_days * 86400
        train = [r for r in rows if r["close_ts"] < start]
        test = [r for r in rows if start <= r["close_ts"] < end]
        if train and test:
            blend = fit_all(train)
            recal = fit_all(train, cols=[0])          # Kalshi price alone, re-calibrated
            for r, q, k in zip(test, predict_rows(blend, test), predict_rows(recal, test, cols=[0])):
                if q is not None:
                    out.append({**r, "q": q, "q_kalshi": k, "fold": start})
        start = end
    return out


# ----------------------------------------------------------------- scoring
def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def _ci(xs):
    if len(xs) < 2:
        return None, None
    m = _mean(xs)
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))
    h = 1.96 * sd / math.sqrt(len(xs))
    return m - h, m + h


def simulate(oos: list[dict], rules: dict, key: str = "q") -> list[dict]:
    """First signal per window using the same rules as the live bot, priced at the ask + fee."""
    taken, trades = set(), []
    n, fr = config.FEE_CONTRACTS, config.FEE_RATE
    for r in sorted(oos, key=lambda r: (r["close_ts"], -r["left"])):
        if r["ticker"] in taken:
            continue
        q = r[key]
        ya, no_ask = r["yes_ask"], 1 - r["yes_bid"]
        e_yes = q - ya - taker_fee_per_contract(ya, n, fr) if 0 < ya < 1 else None
        e_no = (1 - q) - no_ask - taker_fee_per_contract(no_ask, n, fr) if 0 < no_ask < 1 else None
        sig, _ = rules_mod.evaluate(rules, {"p": q, "secs_left": r["left"], "yes_bid": r["yes_bid"],
                                            "yes_ask": ya, "no_ask": no_ask, "edge_yes": e_yes,
                                            "edge_no": e_no, "ind": r["ind"]})
        if sig not in ("YES", "NO"):
            continue
        price, e = (ya, e_yes) if sig == "YES" else (no_ask, e_no)
        won = r["outcome"] if sig == "YES" else 1 - r["outcome"]
        trades.append({"ticker": r["ticker"], "close_ts": r["close_ts"], "left": r["left"], "side": sig, "edge": e, "price": price,
                       "grade": rules_mod.grade(e), "pnl": won - price - taker_fee_per_contract(price, n, fr)})
        taken.add(r["ticker"])
    return trades


def block(ts: list[dict]) -> dict:
    pnl = [t["pnl"] for t in ts]
    lo, hi = _ci(pnl)
    return {"n": len(ts), "win_rate": _mean([1 if t["pnl"] > 0 else 0 for t in ts]),
            "expected_edge": _mean([t["edge"] for t in ts]), "avg_pnl": _mean(pnl),
            "total_pnl": round(sum(pnl), 2), "ci_low": lo, "ci_high": hi}


def evaluate(oos: list[dict], rules: dict) -> dict:
    rep = {"rows": len(oos), "windows": len({r["ticker"] for r in oos}), "checkpoints": []}
    if not oos:
        return rep
    rep["first"], rep["last"] = min(r["close_ts"] for r in oos), max(r["close_ts"] for r in oos)
    for left in CHECKPOINTS:
        rs = [r for r in oos if r["left"] == left]
        if not rs:
            continue
        b = lambda k: _mean([(r[k] - r["outcome"]) ** 2 for r in rs])  # noqa: E731
        rep["checkpoints"].append({"left": left, "n": len(rs), "blend": b("q"), "kalshi": b("mid"),
                                   "kalshi_recal": b("q_kalshi"), "ours": b("p")})
    cal = []
    for lo in [i / 10 for i in range(10)]:
        bs = [r for r in oos if lo <= r["q"] < lo + 0.1 + (1e-9 if lo >= 0.9 else 0)]
        cal.append({"bin": f"{lo:.0%}–{lo + 0.1:.0%}", "n": len(bs), "said": _mean([r["q"] for r in bs]),
                    "happened": _mean([r["outcome"] for r in bs])})
    rep["calibration"] = cal
    trades = simulate(oos, rules)
    rep["trades"] = {"all": block(trades),
                     "by_checkpoint": {str(l): block([t for t in trades if t["left"] == l]) for l in CHECKPOINTS},
                     "by_side": {s: block([t for t in trades if t["side"] == s]) for s in ("YES", "NO")},
                     "by_edge": {lab: block([t for t in trades if lo <= t["edge"] < hi]) for lo, hi, lab in EDGE_BUCKETS},
                     "by_grade": {g: block([t for t in trades if t.get("grade") == g]) for g in ("A", "B", "C")}}
    # Same rules but trading on our old math, on the same unseen windows, for comparison
    rep["trades_math"] = block(simulate(oos, rules, key="p"))
    beats = sum(1 for c in rep["checkpoints"] if c["blend"] < c["kalshi"])
    t = rep["trades"]["all"]
    rep["gate"] = {
        "beats_kalshi_at": beats, "checkpoints": len(rep["checkpoints"]),
        "accuracy_ok": beats >= 3,
        "trades_ok": t["n"] >= 100 and t["ci_low"] is not None and t["ci_low"] > 0,
    }
    rep["gate"]["passed"] = rep["gate"]["accuracy_ok"] and rep["gate"]["trades_ok"]
    rep["verdict"] = verdict(rep)
    return rep


def verdict(rep: dict) -> list[str]:
    g, t, tm = rep["gate"], rep["trades"]["all"], rep["trades_math"]
    v = [f"Accuracy on unseen windows: the blend beats Kalshi's price at {g['beats_kalshi_at']} of "
         f"{g['checkpoints']} checkpoints."]
    if t["n"] < 100:
        v.append(f"Trades: only {t['n']} signals on unseen windows. Too few to judge.")
    else:
        rng = f"{t['ci_low'] * 100:+.1f}¢ … {t['ci_high'] * 100:+.1f}¢"
        v.append(f"Trades: {t['n']} signals, avg {t['avg_pnl'] * 100:+.1f}¢ per contract (95% range {rng}). "
                 f"The old math on the same windows: {tm['avg_pnl'] * 100:+.1f}¢ over {tm['n']} trades."
                 if tm["n"] and tm["avg_pnl"] is not None else
                 f"Trades: {t['n']} signals, avg {t['avg_pnl'] * 100:+.1f}¢ per contract (95% range {rng}).")
    if g["passed"]:
        v.append("PASSED the gate. The blend may drive signals (set Model → blend in Signal rules). "
                 "Watch its calls for 1–2 weeks before trading on them.")
    else:
        why = []
        if not g["accuracy_ok"]:
            why.append("not more accurate than Kalshi often enough")
        if not g["trades_ok"]:
            why.append("trades don't show a profit clearly above zero after fees")
        v.append("Did NOT pass the gate (" + "; ".join(why) + "). The live bot keeps using the math model. "
                 "Not passing is a valid answer: it means there's no edge here yet at these settings.")
    return v


# -------------------------------------------------------------------- live
def load_model() -> dict | None:
    try:
        return json.loads((config.DB_PATH.parent / "blend.json").read_text())
    except (OSError, ValueError):
        return None


def live_prob(model: dict, secs_left: float, p: float, mid: float, yes_bid: float, yes_ask: float,
              closes: list[float], sigma: float) -> float | None:
    """Blended chance for the live bot: uses the model of the nearest checkpoint."""
    if not model or p is None or mid is None or len(closes) < 30 or not sigma:
        return None
    left = min(CHECKPOINTS, key=lambda c: abs(c - secs_left))
    m = model.get("models", {}).get(str(left))
    if not m:
        return None
    return float(predict(m, [features(p, mid, yes_bid, yes_ask, closes, sigma)])[0])


# -------------------------------------------------------------------- main
def _f(x, cents=False, pct=False):
    if x is None:
        return "–"
    return f"{x:.0%}" if pct else f"{x * 100:+.1f}¢" if cents else f"{x:.4f}"


def print_report(rep: dict) -> None:
    print(f"\nBLEND · walk-forward on {rep['windows']} unseen windows")
    print("\n1) Accuracy on unseen windows (Brier, lower = better)")
    print(f"   {'left':>5} {'n':>6} {'blend':>8} {'Kalshi':>8} {'K recal':>8} {'old math':>9}")
    for c in rep["checkpoints"]:
        flag = "   ← blend better" if c["blend"] < c["kalshi"] else ""
        print(f"   {c['left'] // 60:>3}m {c['n']:>6} {_f(c['blend']):>8} {_f(c['kalshi']):>8} "
              f"{_f(c['kalshi_recal']):>8} {_f(c['ours']):>9}{flag}")
    t = rep["trades"]
    print("\n2) Trades on unseen windows (current signal rules, first per window, ask + fee)")
    print(f"   {'':>10} {'trades':>7} {'win%':>6} {'expected':>9} {'actual':>8} {'95% range':>18} {'total':>8}")

    def line(name, b):
        rng = f"{_f(b['ci_low'], cents=True)} … {_f(b['ci_high'], cents=True)}" if b["ci_low"] is not None else "–"
        print(f"   {name:>10} {b['n']:>7} {_f(b['win_rate'], pct=True):>6} {_f(b['expected_edge'], cents=True):>9} "
              f"{_f(b['avg_pnl'], cents=True):>8} {rng:>18} {b['total_pnl']:>+7.2f}$")
    line("blend", t["all"])
    line("old math", rep["trades_math"])
    for k, b in t["by_checkpoint"].items():
        if b["n"]:
            line(f"{int(k) // 60}m left", b)
    for k, b in list(t["by_side"].items()) + list(t["by_edge"].items()):
        if b["n"]:
            line(k, b)
    print("   — by grade (does conviction separate once the model is calibrated?) —")
    for g in ("A", "B", "C"):
        b = (t.get("by_grade") or {}).get(g) or {}
        if b.get("n"):
            line(f"grade {g}", b)
    print("\nVerdict")
    for s in rep["verdict"]:
        print("   • " + s)
    print()


def by_period(ts: list[dict], parts: int = 4) -> list[dict]:
    """Split the calls into equal stretches of time: a real edge should show up in most of them, not one."""
    ts = sorted(ts, key=lambda t: t["close_ts"])
    if len(ts) < parts * 20:
        return []
    out = []
    for k in range(parts):
        chunk = ts[k * len(ts) // parts:(k + 1) * len(ts) // parts]
        out.append({"from": chunk[0]["close_ts"], "to": chunk[-1]["close_ts"], **block(chunk)})
    return out


def by_month(oos: list[dict], ts: list[dict]) -> list[dict]:
    """Calls per calendar month (UTC). by_period splits by number of calls, which hides an edge that stopped firing."""
    month = lambda t: time.strftime("%Y-%m", time.gmtime(t))  # noqa: E731
    out = []
    for m in sorted({month(r["close_ts"]) for r in oos}):
        rs = [r for r in oos if month(r["close_ts"]) == m]
        early = [r for r in rs if r["left"] == CHECKPOINTS[0]]
        cs = [t for t in ts if month(t["close_ts"]) == m]
        out.append({"month": m, "rounds": len({r["ticker"] for r in rs}),
                    "spread": _mean([r["yes_ask"] - r["yes_bid"] for r in early]),
                    "gap": _mean([abs(r["q"] - r["mid"]) for r in early]),
                    "calls": block(cs), "grade_a": block([t for t in cs if t.get("grade") == "A"])})
    return out


def build(min_train_days: float = 10, test_days: float = 7, db_path=None, strategy: str | None = None) -> tuple[dict, dict, list[dict]]:
    """Test and train without saving anything: (report, model, rows). `run` saves; the nightly job decides."""
    db = connect(db_path)
    rows = feature_rows(db)
    rules = rules_mod.load()
    oos = walk_forward(rows, min_train_days, test_days)
    rep = evaluate(oos, rules)
    if strategy:                                  # one strategy's own rules, on the same unseen rounds
        from . import strategies as strat_mod
        st = strat_mod.get(strat_mod.load(), strategy)
        if st:
            ts = simulate(oos, st["rules"])
            rep["strategy_check"] = {"id": st["id"], "name": st["name"], **block(ts),
                                     "by_checkpoint": {str(l): block([t for t in ts if t["left"] == l])
                                                       for l in sorted({t["left"] for t in ts}, reverse=True)},
                                     "by_period": by_period(ts),
                                     "by_month": by_month(oos, ts),
                                     "recent_a": block([t for t in ts if t.get("grade") == "A" and oos
                                                        and t["close_ts"] > max(r["close_ts"] for r in oos) - 28 * 86400]),
                                     "by_grade": {g: block([t for t in ts if t.get("grade") == g]) for g in ("A", "B", "C")}}
    rep["generated"] = time.time()
    rep["features"] = FEATURES
    final = {"trained": time.time(), "features": FEATURES, "windows": len({r["ticker"] for r in rows}),
             "models": fit_all(rows), "gate": rep.get("gate", {"passed": False})}
    return rep, final, rows


def run(min_train_days: float = 10, test_days: float = 7, db_path=None, strategy: str | None = None) -> dict:
    rep, final, _ = build(min_train_days, test_days, db_path, strategy)
    base = (db_path or config.DB_PATH).parent
    (base / "blend.json").write_text(json.dumps(final))
    (base / "blend_report.json").write_text(json.dumps(rep, indent=1))
    return rep


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--coin", default=config.COIN, choices=list(config.COINS), help="which coin (default btc)")
    ap.add_argument("--min-train-days", type=float, default=10)
    ap.add_argument("--test-days", type=float, default=7)
    ap.add_argument("--strategy", help="also grade this strategy's rules on the same unseen rounds (e.g. early_blend)")
    a = ap.parse_args()
    config.use_coin(a.coin)
    rep = run(a.min_train_days, a.test_days, strategy=a.strategy)
    if not rep.get("checkpoints"):
        print("Not enough history. Run: python -m s33k3r.history --days 30")
        return
    print_report(rep)
    sc = rep.get("strategy_check")
    if sc:
        rng = (f"{sc['ci_low'] * 100:+.1f}¢ … {sc['ci_high'] * 100:+.1f}¢" if sc.get("ci_low") is not None else "–")
        print(f"3) {sc['name']} on the same unseen rounds: {sc['n']} calls, "
              f"{(sc['avg_pnl'] or 0) * 100:+.1f}¢ per contract after fees (95% range {rng})"
              + ("  ← above zero" if sc.get("ci_low") is not None and sc["ci_low"] > 0 else ""))
        per = sc.get("by_period") or []
        if per:
            print("   Each quarter of the history (a real edge should be positive in most of them):")
            for q in per:
                d = lambda ts: time.strftime("%b %d %Y", time.localtime(ts))
                print(f"     {d(q['from'])} – {d(q['to'])}: {q['n']} calls, {(q['avg_pnl'] or 0) * 100:+.1f}¢ per contract")
            good = sum(1 for q in per if (q["avg_pnl"] or 0) > 0)
            print(f"   Positive in {good} of {len(per)} quarters.")
        bg = sc.get("by_grade") or {}
        if any((bg.get(g) or {}).get("n") for g in ("A", "B", "C")):
            print("   By grade:")
            for g in ("A", "B", "C"):
                b = bg.get(g) or {}
                if b.get("n"):
                    rg = (f"{b['ci_low'] * 100:+.1f}…{b['ci_high'] * 100:+.1f}¢" if b.get("ci_low") is not None else "–")
                    print(f"     grade {g}: {b['n']} calls, {(b['avg_pnl'] or 0) * 100:+.1f}¢ (range {rg})"
                          + ("  ← above zero" if b.get("ci_low") is not None and b["ci_low"] > 0 else ""))
        print()
    elif a.strategy:
        print(f"(No strategy called '{a.strategy}' for {a.coin}.)\n")
    print("Saved data/blend.json (live model) and data/blend_report.json. See http://localhost:8000/report\n")


if __name__ == "__main__":
    main()
