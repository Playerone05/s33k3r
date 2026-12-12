"""Weekly refresh: fill in new history, then rebuild the report card and the blend.

    python -m s33k3r.retrain                    # BTC
    python -m s33k3r.retrain --coins btc,sol

Run by the weekly timer that deploy/install.sh sets up, or by hand. The live bot picks
up a new blend within a minute; it is only used if it passes its test.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time
import traceback

from . import blend, config, history, report


def retrain(coin: str, days: float = 8) -> dict:
    config.use_coin(coin)
    t0 = time.time()
    print(f"\n=== {coin.upper()} · {time.strftime('%Y-%m-%d %H:%M')} ===")
    asyncio.run(history.run(days))              # resumable: only fetches what's missing
    db = history.connect()
    rows = report.build_rows(db)
    rep = report.summarize(rows)
    rep["strategies"] = report.compare_strategies(db)
    (config.DB_PATH.parent / "report.json").write_text(json.dumps(rep, indent=1))
    b = blend.run()
    out = {"coin": coin, "when": time.time(), "seconds": round(time.time() - t0),
           "windows": rep["windows"], "blend_passed": bool((b.get("gate") or {}).get("passed")),
           "verdict": rep["verdict"] + (b.get("verdict") or [])}
    print("\n".join("  • " + v for v in out["verdict"]))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--coins", default="btc", help="comma list (default btc)")
    ap.add_argument("--days", type=float, default=8, help="how far back to fill gaps (default 8)")
    a = ap.parse_args()
    log = []
    for c in [x.strip().lower() for x in a.coins.split(",") if x.strip()]:
        try:
            log.append(retrain(c, a.days))
        except Exception as e:  # noqa: BLE001  one coin failing shouldn't stop the rest
            traceback.print_exc()
            log.append({"coin": c, "when": time.time(), "error": f"{type(e).__name__}: {e}"})
    path = config.ROOT / "data" / "retrain_log.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        old = json.loads(path.read_text())
    except (OSError, ValueError):
        old = []
    path.write_text(json.dumps((old + log)[-100:], indent=1))


if __name__ == "__main__":
    main()
