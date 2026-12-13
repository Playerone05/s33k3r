"""Compare coins: which Kalshi 15-minute market is the most beatable?

    python -m s33k3r.compare --download              # download 30 days for every coin, then grade + rank
    python -m s33k3r.compare --download --days 14 --coins sol,xrp
    python -m s33k3r.compare                         # just re-grade what's already downloaded

For each coin it runs the same report card and blended model as for BTC, with that
coin's own signal rules (defaults until you change them), and ranks the coins by
what matters: trading after fees on windows the model never saw.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time

from . import blend, config, history, report

FIELDS = ("coin", "windows", "math_vs_kalshi_5m", "math_vs_kalshi_1m", "math_trades", "math_avg",
          "math_lo", "math_hi", "blend_beats", "blend_trades", "blend_avg", "blend_lo", "blend_hi", "passed")


def grade(coin: str) -> dict | None:
    config.use_coin(coin)
    if not config.DB_PATH.exists():
        return None
    db = history.connect()
    rows = report.build_rows(db)
    if not rows:
        return None
    rep = report.summarize(rows)
    (config.DB_PATH.parent / "report.json").write_text(json.dumps(rep, indent=1))
    b = blend.run()
    cp = {c["left"]: c for c in rep["checkpoints"]}
    gap = lambda l: (cp[l]["ours_h2h"] - cp[l]["kalshi"]) if l in cp and cp[l]["kalshi"] is not None else None  # noqa: E731
    t, bt = rep["trades"]["all"], (b.get("trades") or {}).get("all") or {}
    return {
        "coin": coin, "windows": rep["windows"],
        "math_vs_kalshi_5m": gap(300), "math_vs_kalshi_1m": gap(60),
        "math_trades": t["n"], "math_avg": t["avg_pnl"], "math_lo": t["ci_low"], "math_hi": t["ci_high"],
        "blend_beats": (b.get("gate") or {}).get("beats_kalshi_at"),
        "blend_trades": bt.get("n"), "blend_avg": bt.get("avg_pnl"),
        "blend_lo": bt.get("ci_low"), "blend_hi": bt.get("ci_high"),
        "passed": bool((b.get("gate") or {}).get("passed")),
    }


def score(r: dict) -> float:
    """Rank by the blend's worst-case (95% low) result on unseen windows, then its average."""
    lo = r["blend_lo"] if r["blend_lo"] is not None else -1
    return lo * 10 + (r["blend_avg"] or -1)


def _c(x):
    return "–" if x is None else f"{x * 100:+.1f}¢"


def _b(x):
    return "–" if x is None else f"{x:+.4f}"


def print_table(rows: list[dict]) -> None:
    print("\nCOIN COMPARISON  (unseen windows for the blend; ¢ = per $1 contract after fees)\n")
    print(f"  {'coin':<5} {'windows':>7}  {'math−Kalshi 5m':>14} {'1m':>8}  "
          f"{'math trades':>11} {'avg':>7}  {'blend trades':>12} {'avg':>7} {'95% range':>17}  gate")
    for r in rows:
        rng = f"{_c(r['blend_lo'])} … {_c(r['blend_hi'])}" if r["blend_lo"] is not None else "–"
        print(f"  {r['coin'].upper():<5} {r['windows']:>7}  {_b(r['math_vs_kalshi_5m']):>14} {_b(r['math_vs_kalshi_1m']):>8}  "
              f"{r['math_trades']:>11} {_c(r['math_avg']):>7}  {r['blend_trades'] or 0:>12} {_c(r['blend_avg']):>7} "
              f"{rng:>17}  {'PASSED' if r['passed'] else 'no'}")
    print("\n  math−Kalshi: accuracy gap (negative = our math beats Kalshi's price; positive = Kalshi better)")
    best = rows[0] if rows else None
    if best and best["passed"]:
        print(f"\n  → {best['coin'].upper()} passed: run the live bot with  python -m s33k3r --coin {best['coin']}"
              "  and set Model → Blend. Watch its calls before trading on them.")
    elif best:
        print("\n  → No coin passed the gate: none shows a clear edge after fees at these settings.")
        print(f"    Closest: {best['coin'].upper()} (blend avg {_c(best['blend_avg'])}). "
              "More days of history make the test sharper.")
    print()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--coins", default=",".join(config.COINS), help="comma list (default: all)")
    ap.add_argument("--download", action="store_true", help="download history first")
    ap.add_argument("--days", type=float, default=30)
    ap.add_argument("--all", action="store_true", help="download everything Kalshi has")
    a = ap.parse_args()
    coins = [c.strip().lower() for c in a.coins.split(",") if c.strip()]
    for c in coins:
        if c not in config.COINS:
            raise SystemExit(f"Unknown coin '{c}'. Choose from: {', '.join(config.COINS)}")

    if a.download:
        for c in coins:
            config.use_coin(c)
            print(f"\n=== {c.upper()} ({config.SERIES}) ===")
            try:
                asyncio.run(history.run(3650 if a.all else a.days))
            except Exception as e:  # noqa: BLE001  keep going with the other coins
                print(f"  download failed for {c.upper()}: {e}")

    rows = []
    for c in coins:
        print(f"Grading {c.upper()}…")
        try:
            r = grade(c)
        except Exception as e:  # noqa: BLE001
            print(f"  skipped {c.upper()}: {e}")
            continue
        if r is None:
            print(f"  no data for {c.upper()} yet (run with --download)")
            continue
        rows.append(r)
    rows.sort(key=score, reverse=True)
    out = config.ROOT / "data" / "compare.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"generated": time.time(), "rows": rows}, indent=1))
    print_table(rows)
    print("Saved data/compare.json. The /report page shows it too.\n")


if __name__ == "__main__":
    main()
