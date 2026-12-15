"""Candidate grade — grade a directional lead by how often that safety margin ACTUALLY won in real
settled history (volatility-conditioned), instead of by the model's confidence.

The idea from the rubric people use: the lead over the target divided by the move BTC can still make
before settlement is a "safety margin". We bucket real history by that margin and read off the true
win rate — "past windows with this safety margin won". Then we only keep the new grade if its A bucket
beats the current edge-grade on ACTUAL cents per contract, tighter, and positive across the year.

Two honest gates from the same rubric: Kalshi's price must agree with the side, and we don't call into
a fresh move the other way. Everything is walk-forward (the calibration table is built only from windows
BEFORE the one being graded), so there is no peeking.

    python -m s33k3r.grading                 # 14-min entry, the window the live edge lives in
    python -m s33k3r.grading --left 600       # grade at 10 min left instead
    python -m s33k3r.grading --no-gates       # turn the two gates off
"""
from __future__ import annotations

import argparse
import json
import math

from . import config
from . import rules as rules_mod
from .blend import _ci, _mean, block, feature_rows
from .history import connect
from .model import taker_fee_per_contract

ENTRY = 840            # default checkpoint: 14 minutes left


def safety_z(spot: float, strike: float, sigma: float, left: float) -> float:
    """Signed volatility-adjusted lead: how far above the target the price is, measured in
    the size of the move BTC can still make before settlement. >0 favors UP, <0 favors DOWN."""
    move = sigma * spot * math.sqrt(left)
    return (spot - strike) / move if move else 0.0


def _lead(r: dict) -> tuple[str, float, int, float]:
    """The leading side at entry: (side, taker price, 1 if that side won, signed z)."""
    z = safety_z(r["spot"], r["strike"], r["sigma"], r["left"])
    if z >= 0:
        return "YES", r["yes_ask"], r["outcome"], z
    return "NO", 1 - r["yes_bid"], 1 - r["outcome"], z


def calibrate(train: list[dict], bins: int = 10) -> tuple[list[float], list[float], float]:
    """Win rate of the leading side by |z| bucket, from settled history (equal-count buckets)."""
    data = sorted((abs(_lead(r)[3]), _lead(r)[2]) for r in train)
    if not data:
        return [], [], 0.5
    base = _mean([w for _, w in data])
    edges, rates, step = [], [], max(1, len(data) // bins)
    for i in range(0, len(data), step):
        chunk = data[i:i + step]
        if len(chunk) < 10:
            continue
        edges.append(chunk[0][0])
        rates.append(_mean([w for _, w in chunk]))
    return edges, rates, base


def win_rate(edges: list[float], rates: list[float], base: float, z: float) -> float:
    """Historical win rate for a lead of this size: the bucket whose floor is the largest ≤ |z|."""
    az, r = abs(z), base
    for e, rt in zip(edges, rates):
        if az >= e:
            r = rt
        else:
            break
    return r


def _fee(price: float) -> float:
    return taker_fee_per_contract(price, config.FEE_CONTRACTS, config.FEE_RATE)


def grade_entry(r: dict, cal: tuple, gate_kalshi: bool = True, gate_move_bps: float | None = 8.0) -> dict | None:
    """Grade the leading side using the empirical win rate; None if a gate blocks it."""
    side, price, won, z = _lead(r)
    if not (0 < price < 1):
        return None
    if gate_kalshi:                                           # Kalshi must agree with the side
        kal = r["mid"] if side == "YES" else 1 - r["mid"]
        if kal < 0.5:
            return None
    if gate_move_bps is not None:                            # not into a fresh move the other way
        against = (-r["move3"] if side == "YES" else r["move3"])
        if against > gate_move_bps / 10000:
            return None
    wr = win_rate(*cal, z)
    ev = wr - price - _fee(price)                            # expected cents per contract, from real history
    return {"ticker": r["ticker"], "close_ts": r["close_ts"], "side": side, "price": price,
            "edge": ev, "grade": rules_mod.grade(ev), "pnl": won - price - _fee(price)}


def baseline_entry(r: dict) -> dict | None:
    """The CURRENT grade for the same lead: edge from the model's probability, not history."""
    side, price, won, _ = _lead(r)
    if not (0 < price < 1):
        return None
    p_side = r["p"] if side == "YES" else 1 - r["p"]
    edge = p_side - price - _fee(price)
    return {"ticker": r["ticker"], "close_ts": r["close_ts"], "side": side, "price": price,
            "edge": edge, "grade": rules_mod.grade(edge), "pnl": won - price - _fee(price)}


def _quarters(trades: list[dict]) -> list[dict]:
    ts = sorted(trades, key=lambda t: t["close_ts"])
    n, out = len(ts), []
    for k in range(4):
        chunk = ts[k * n // 4:(k + 1) * n // 4]
        if chunk:
            out.append({"n": len(chunk), "avg_pnl": _mean([t["pnl"] for t in chunk])})
    return out


def grade_report(trades: list[dict]) -> dict:
    by = {g: block([t for t in trades if t["grade"] == g]) for g in ("A", "B", "C")}
    return {"all": block(trades), "by_grade": by,
            "grade_a_quarters": _quarters([t for t in trades if t["grade"] == "A"])}


def run(db, left: int = ENTRY, min_train_days: float = 20, test_days: float = 14,
        bins: int = 10, gate_kalshi: bool = True, gate_move_bps: float | None = 8.0) -> dict:
    rows = [r for r in feature_rows(db)
            if r["left"] == left and r["yes_ask"] and r["yes_bid"]
            and 0 < r["yes_ask"] < 1 and 0 < r["yes_bid"] < 1]
    rows.sort(key=lambda r: r["close_ts"])
    if not rows:
        return {"left": left, "windows": 0}
    cand, base = [], []
    t0, last = rows[0]["close_ts"], rows[-1]["close_ts"]
    start = t0 + min_train_days * 86400
    while start <= last:
        end = start + test_days * 86400
        train = [r for r in rows if r["close_ts"] < start]
        test = [r for r in rows if start <= r["close_ts"] < end]
        if train and test:
            cal = calibrate(train, bins)
            for r in test:
                c = grade_entry(r, cal, gate_kalshi, gate_move_bps)
                if c:
                    cand.append(c)
                b = baseline_entry(r)
                if b:
                    base.append(b)
        start = end
    return {"left": left, "windows": len(rows), "tested": len(base),
            "candidate": grade_report(cand), "baseline": grade_report(base),
            "gates": {"kalshi_agrees": gate_kalshi, "move_bps": gate_move_bps}}


def _c(v):                                                   # cents, signed
    return "   –  " if v is None else f"{v * 100:+5.1f}¢"


def print_report(rep: dict) -> None:
    if not rep.get("windows"):
        print("No history yet — run `python -m s33k3r.history --all` first.")
        return
    print(f"\nCANDIDATE GRADE · lead graded by real win rate · {rep['left'] // 60}-min entry · "
          f"{rep['windows']} windows\n")
    ca, ba = rep["candidate"], rep["baseline"]
    print("Grade A — the calls you'd act on")
    for name, g in (("  current (model edge)", ba), ("  candidate (real win rate)", ca)):
        a = g["by_grade"]["A"]
        rng = f"{_c(a['ci_low'])} … {_c(a['ci_high'])}" if a["n"] else "          "
        print(f"{name:<28} {a['n']:>5} calls  {(_c(a['avg_pnl']))}/contract   95% {rng}")
    print("\n  Grade A by quarter (a real edge is positive in all four):")
    for name, g in (("   current ", ba), ("   candidate", ca)):
        qs = " ".join(_c(q["avg_pnl"]) for q in g["grade_a_quarters"])
        print(f"{name}: {qs}")
    print("\n  Full spread (candidate):")
    for gr in ("A", "B", "C"):
        b = ca["by_grade"][gr]
        print(f"    {gr}: {b['n']:>5} calls  {_c(b['avg_pnl'])}/contract")
    # verdict
    a_new, a_old = ca["by_grade"]["A"], ba["by_grade"]["A"]
    qs = ca["grade_a_quarters"]
    allq = qs and all(q["avg_pnl"] and q["avg_pnl"] > 0 for q in qs)
    better = (a_new["n"] and a_old["avg_pnl"] is not None and a_new["avg_pnl"] is not None
              and a_new["avg_pnl"] > a_old["avg_pnl"] and a_new["ci_low"] is not None and a_new["ci_low"] > 0 and allq)
    print("\nVerdict")
    if better:
        print("   • PROMISING: the candidate grade A beats the current one, clears zero, and is positive "
              "every quarter. Worth promoting (as a candidate the live watch then confirms).")
    else:
        print("   • Not better yet: the candidate grade A doesn't clearly beat the current grade on real "
              "cents. Keep the current grade; tune bins/gates or wait for the live flow signals.")
    print()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--coin", default=config.COIN, choices=list(config.COINS))
    ap.add_argument("--left", type=int, default=ENTRY, help="checkpoint to grade (seconds left; default 840 = 14m)")
    ap.add_argument("--bins", type=int, default=10, help="win-rate calibration buckets (default 10)")
    ap.add_argument("--test-days", type=float, default=14)
    ap.add_argument("--no-gates", action="store_true", help="turn off the Kalshi-agrees and no-fresh-move gates")
    a = ap.parse_args()
    config.use_coin(a.coin)
    db = connect()
    rep = run(db, left=a.left, test_days=a.test_days, bins=a.bins,
              gate_kalshi=not a.no_gates, gate_move_bps=None if a.no_gates else 8.0)
    print_report(rep)
    with open("data/grading_report.json", "w") as f:
        json.dump(rep, f, indent=2)
    print("Saved data/grading_report.json.\n")


if __name__ == "__main__":
    main()
