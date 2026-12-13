"""Maker (limit order) backtest: post your own price instead of paying the ask.

    python -m s33k3r.maker                  # after history + tape
    python -m s33k3r.maker --coin sol --hold 60 --edge 0.02

At each checkpoint (14, 10, 5, 2, 1 min left) the bot considers resting a buy order:
  YES at the YES bid (or 1¢ better if the spread allows), or NO at the NO bid.
It places it only if a fair-value estimate says the order has at least --edge after
the maker fee. The order rests for --hold seconds (never past 20 s before close).

Fills come from Kalshi's real trade tape:
  through  (honest): someone traded at a price WORSE than ours, so we were definitely filled
  touch    (hopeful): someone traded AT our price; true only if we were first in line
Filled orders are held to settlement. One fill per window.

The catch with limit orders: you get filled most often when the price is moving
against you ("adverse selection"). The report shows it by comparing the win rate of
filled orders with what the fair value expected.

Fair values compared: Kalshi's own mid, our math, and the blend (blend only on
windows it never trained on).
"""
from __future__ import annotations

import argparse
import json
import math
import time
from bisect import bisect_right

from . import blend, config
from .history import CHECKPOINTS, connect


def maker_fee(price: float, contracts: int, rate: float) -> float:
    """Per-contract maker fee: round_up(rate × C × P × (1−P)) / C."""
    if rate <= 0 or not 0 < price < 1:
        return 0.0
    return math.ceil(rate * contracts * price * (1 - price) * 100 - 1e-9) / 100 / contracts


def load_tape(db) -> dict[str, tuple[list[float], list[tuple]]]:
    tape: dict[str, list[tuple]] = {}
    try:
        rows = db.execute("SELECT ticker, ts, yes_price, taker FROM hist_trades ORDER BY ticker, ts")
    except Exception:  # noqa: BLE001  table missing → no tape downloaded yet
        return {}
    for tk, ts, yp, side in rows:
        tape.setdefault(tk, []).append((ts, yp, side))
    return {tk: ([t[0] for t in v], v) for tk, v in tape.items()}


def filled(tape_w, t0: float, t1: float, side: str, price: float, mode: str) -> float | None:
    """Time of the first trade that fills a resting buy of `side` at `price`, or None."""
    if not tape_w:
        return None
    times, trades = tape_w
    for ts, yp, taker in trades[bisect_right(times, t0):]:
        if ts > t1:
            break
        if side == "YES" and taker == "no":            # someone sold YES into the bids
            if yp < price - 1e-9 or (mode == "touch" and yp <= price + 1e-9):
                return ts
        if side == "NO" and taker == "yes":            # someone bought YES = sold NO into NO bids
            no_px = 1 - yp
            if no_px < price - 1e-9 or (mode == "touch" and no_px <= price + 1e-9):
                return ts
    return None


def simulate(rows: list[dict], tape: dict, fair_key: str, mode: str, edge_min: float, hold: float,
             improve: bool, fee_rate: float, contracts: int, min_price: float = 0.05,
             max_price: float = 0.95) -> list[dict]:
    by_w: dict[str, list[dict]] = {}
    for r in rows:
        if r.get(fair_key) is not None and r["ticker"] in tape:
            by_w.setdefault(r["ticker"], []).append(r)
    orders = []
    for tk, rs in by_w.items():
        for r in sorted(rs, key=lambda r: -r["left"]):
            q, yb, ya = r[fair_key], r["yes_bid"], r["yes_ask"]
            better = improve and ya - yb >= 0.02 - 1e-9
            cands = []
            for side, px, fair in (("YES", yb + (0.01 if better else 0), q),
                                   ("NO", (1 - ya) + (0.01 if better else 0), 1 - q)):
                px = round(px, 2)
                if not (min_price <= px <= max_price):
                    continue
                e = fair - px - maker_fee(px, contracts, fee_rate)
                if e >= edge_min:
                    cands.append((e, side, px))
            if not cands:
                continue
            e, side, px = max(cands)
            t0 = r["close_ts"] - r["left"]
            t1 = min(t0 + hold, r["close_ts"] - 20)
            ft = filled(tape[tk], t0, t1, side, px, mode)
            won = r["outcome"] if side == "YES" else 1 - r["outcome"]
            o = {"ticker": tk, "left": r["left"], "side": side, "price": px, "edge": e,
                 "fair": q if side == "YES" else 1 - q, "filled": ft is not None, "won": won,
                 "pnl": (won - px - maker_fee(px, contracts, fee_rate)) if ft is not None else None}
            orders.append(o)
            if o["filled"]:
                break                                   # one fill per window
    return orders


def _ci(xs):
    if len(xs) < 2:
        return None, None
    m = sum(xs) / len(xs)
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))
    h = 1.96 * sd / math.sqrt(len(xs))
    return m - h, m + h


def stats(orders: list[dict]) -> dict:
    fills = [o for o in orders if o["filled"]]
    unf = [o for o in orders if not o["filled"]]
    pnl = [o["pnl"] for o in fills]
    lo, hi = _ci(pnl)
    mean = lambda xs: sum(xs) / len(xs) if xs else None  # noqa: E731
    return {"orders": len(orders), "fills": len(fills),
            "fill_rate": len(fills) / len(orders) if orders else None,
            "avg_pnl": mean(pnl), "total_pnl": round(sum(pnl), 2), "ci_low": lo, "ci_high": hi,
            "expected_edge": mean([o["edge"] for o in fills]),
            "fair_said": mean([o["fair"] for o in fills]),
            "filled_won": mean([o["won"] for o in fills]),
            "unfilled_won": mean([o["won"] for o in unf])}


def run(db_path=None, edge_min: float = 0.02, hold: float = 120, improve: bool = True,
        fee_rate: float = 0.0175, contracts: int = 10, min_train_days: float = 10, test_days: float = 7) -> dict:
    db = connect(db_path)
    tape = load_tape(db)
    rows = [r for r in blend.feature_rows(db) if r["ticker"] in tape]
    for r in rows:
        r["kalshi"] = r["mid"]
    oos = blend.walk_forward(rows, min_train_days, test_days) if rows else []
    blend_by = {(r["ticker"], r["left"]): r["q"] for r in oos}
    for r in rows:
        r["blend"] = blend_by.get((r["ticker"], r["left"]))
    rep = {"generated": time.time(), "coin": config.COIN, "windows": len({r["ticker"] for r in rows}),
           "settings": {"edge": edge_min, "hold": hold, "improve": improve, "maker_fee_rate": fee_rate,
                        "contracts": contracts}, "results": {}}
    for fair in ("kalshi", "ours", "blend"):
        key = "p" if fair == "ours" else fair
        for mode in ("through", "touch"):
            os_ = simulate(rows, tape, key, mode, edge_min, hold, improve, fee_rate, contracts)
            res = {"all": stats(os_),
                   "by_checkpoint": {str(l): stats([o for o in os_ if o["left"] == l]) for l in CHECKPOINTS}}
            rep["results"][f"{fair}/{mode}"] = res
    rep["verdict"] = verdict(rep)
    (config.DB_PATH.parent if db_path is None else db_path.parent).joinpath("maker_report.json").write_text(
        json.dumps(rep, indent=1))
    return rep


def verdict(rep: dict) -> list[str]:
    if not rep["windows"]:
        return ["No trade tape yet. Run: python -m s33k3r.tape --days 30"]
    v = []
    best = None
    for name, res in rep["results"].items():
        a = res["all"]
        if name.endswith("/through") and a["fills"] >= 100 and a["ci_low"] is not None:
            if best is None or a["ci_low"] > best[1]["ci_low"]:
                best = (name, a)
    for name in ("kalshi/through", "blend/through"):
        a = rep["results"][name]["all"]
        if a["fills"]:
            v.append(f"{name.split('/')[0].capitalize()} fair value, honest fills: {a['fills']} fills of "
                     f"{a['orders']} orders ({a['fill_rate']:.0%}), avg {a['avg_pnl'] * 100:+.1f}¢ per contract"
                     + (f" (95% range {a['ci_low'] * 100:+.1f}¢ … {a['ci_high'] * 100:+.1f}¢)." if a["ci_low"] is not None else "."))
            if a["fair_said"] is not None and a["filled_won"] is not None and a["filled_won"] < a["fair_said"] - 0.03:
                v.append(f"  Adverse selection: filled orders won {a['filled_won']:.0%} vs {a['fair_said']:.0%} "
                         "expected. You get filled most when you're about to be wrong.")
    if best and best[1]["ci_low"] > 0:
        v.append(f"PROMISING: {best[0]} has a 95% range above zero on honest fills. Next: watch it live "
                 "resting orders live before any money.")
    else:
        v.append("No maker setup shows a profit clearly above zero on honest fills yet. "
                 "Try --hold, --edge, or more days of tape; the 'touch' rows are the optimistic ceiling.")
    return v


def _c(x):
    return "–" if x is None else f"{x * 100:+.1f}¢"


def print_report(rep: dict) -> None:
    s = rep["settings"]
    print(f"\nMAKER BACKTEST · {rep['coin'].upper()} · {rep['windows']} windows with trade tape")
    print(f"  edge ≥ {s['edge'] * 100:.1f}¢ · rest {s['hold']:.0f}s · improve 1¢: {s['improve']} · "
          f"maker fee rate {s['maker_fee_rate']}")
    print(f"\n  {'fair / fills':<16} {'orders':>7} {'filled':>7} {'rate':>5} {'won':>5} {'said':>5} "
          f"{'avg':>7} {'95% range':>17} {'total':>8}")
    for name, res in rep["results"].items():
        a = res["all"]
        rng = f"{_c(a['ci_low'])} … {_c(a['ci_high'])}" if a["ci_low"] is not None else "–"
        pct = lambda x: "–" if x is None else f"{x:.0%}"  # noqa: E731
        print(f"  {name:<16} {a['orders']:>7} {a['fills']:>7} {pct(a['fill_rate']):>5} {pct(a['filled_won']):>5} "
              f"{pct(a['fair_said']):>5} {_c(a['avg_pnl']):>7} {rng:>17} {a['total_pnl']:>+7.2f}$")
    print("\n  won = how often filled orders won · said = what the fair value expected")
    print("\nVerdict")
    for line in rep["verdict"]:
        print("   • " + line)
    print()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--coin", default=config.COIN, choices=list(config.COINS))
    ap.add_argument("--edge", type=float, default=0.02, help="min edge after maker fee, $ (default 0.02)")
    ap.add_argument("--hold", type=float, default=120, help="seconds an order rests (default 120)")
    ap.add_argument("--no-improve", action="store_true", help="join the best bid instead of 1¢ better")
    ap.add_argument("--maker-fee", type=float, default=0.0175,
                    help="maker fee rate (default 0.0175; set 0 if this series has no maker fee)")
    a = ap.parse_args()
    config.use_coin(a.coin)
    rep = run(edge_min=a.edge, hold=a.hold, improve=not a.no_improve, fee_rate=a.maker_fee)
    print_report(rep)
    print("Saved maker_report.json. See http://localhost:8000/report\n")


if __name__ == "__main__":
    main()
