"""Nightly backtest and safe retrain, for a computer that is always on.

    python -m s33k3r.nightly                    # get new rounds, rerun the backtests, write a report
    python -m s33k3r.nightly --retrain          # the same, and use the new model IF it passes every check
    python -m s33k3r.nightly --show             # the last results

What it never does: change a strategy's rules, pick winners, or place trades. It only learns new weights for the
same recipe, on more rounds, the way the walk-forward backtest did (a retrain every 7 days).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import time
import traceback
from pathlib import Path

from . import blend, config, history, report

STRATEGY = "early_blend"
MIN_WINDOWS = 5_000          # about 7 weeks of rounds: less than this is too little to train on
KEEP_SHARE = 0.97            # the new model must have learned from at least about as many rounds as the old one
MAX_AGE_DAYS = 3             # newest round must be fresh
MAX_WORSE = 0.002            # accuracy (Brier) may not be worse than Kalshi's own price by more than this, at any checkpoint
FEW_CALLS = 10               # fewer grade-A calls than this in 28 days: the edge may have stopped
MAX_SHIFT = 0.03             # average change in the bot's chance on recent rounds: a big jump means bad data


def _save(path: Path, data, **kw) -> None:
    """Write next to the file, then swap: the live bot never reads half a file."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, **kw))
    os.replace(tmp, path)


def checks(new: dict, old: dict | None, rep: dict, rows: list[dict], now: float) -> list[dict]:
    """Every reason to keep the old model. All must be ok before a new one goes live."""
    out = []

    def add(name: str, ok: bool, detail: str) -> None:
        out.append({"name": name, "ok": bool(ok), "detail": detail})

    need = max(MIN_WINDOWS, int(KEEP_SHARE * ((old or {}).get("windows") or 0)))
    add("enough history", new["windows"] >= need, f"{new['windows']:,} rounds, needs {need:,}")
    age = (now - max((r["close_ts"] for r in rows), default=0)) / 86400
    add("fresh data", age <= MAX_AGE_DAYS, f"newest round is {age:.1f} days old" if rows else "no rounds")
    ms = new.get("models") or {}
    nums = [v for m in ms.values() for k in ("w", "mu", "sd") for v in m[k]]
    add("complete model", len(ms) == len(blend.CHECKPOINTS) and all(math.isfinite(v) for v in nums),
        f"{len(ms)} of {len(blend.CHECKPOINTS)} parts")
    gaps = [c["blend"] - c["kalshi"] for c in rep.get("checkpoints") or []]
    add("accuracy", bool(gaps) and max(gaps) <= MAX_WORSE,
        f"worst checkpoint is {max(gaps):+.4f} vs Kalshi, limit {MAX_WORSE:+.4f}" if gaps else "nothing to test on")
    if old and old.get("models"):
        if old.get("features") != new.get("features"):
            add("no sudden jump", False, "the model's inputs changed: retrain by hand (s33k blend)")
        else:
            recent = sorted(rows, key=lambda r: r["close_ts"])[-2000:]
            pairs = [(a, b) for a, b in zip(blend.predict_rows(new["models"], recent), blend.predict_rows(old["models"], recent))
                     if a is not None and b is not None]
            shift = sum(abs(a - b) for a, b in pairs) / len(pairs) if pairs else 1.0
            add("no sudden jump", shift <= MAX_SHIFT, f"chances moved {shift:.1%} on average, limit {MAX_SHIFT:.0%}")
    return out


def summary(coin: str, rep: dict, now: float) -> dict:
    sc = rep.get("strategy_check") or {}
    pick = lambda b: {k: (b or {}).get(k) for k in ("n", "win_rate", "avg_pnl", "ci_low", "ci_high")}  # noqa: E731
    return {"coin": coin, "when": now, "windows": rep.get("windows"), "last": rep.get("last"),
            "grade_a": pick((sc.get("by_grade") or {}).get("A")), "all": pick(sc),
            "recent_a": pick(sc.get("recent_a")),
            "months": [{"month": m["month"], "rounds": m["rounds"], "spread": m["spread"], "gap": m["gap"],
                        "calls": m["calls"]["n"], "a": m["grade_a"]["n"], "a_avg": m["grade_a"]["avg_pnl"]}
                       for m in sc.get("by_month") or []]}


def run_coin(coin: str, retrain: bool = False, days: float = 8, download: bool = True, now: float | None = None) -> dict:
    now = now or time.time()
    config.use_coin(coin)
    base = config.DB_PATH.parent
    if download:
        asyncio.run(history.run(days))                # resumable: only what's missing
    db = history.connect()
    have = db.execute("SELECT COUNT(*) FROM hist_windows WHERE result IN ('yes','no') AND quotes_done=1").fetchone()[0]
    if have < MIN_WINDOWS:
        return {"coin": coin, "when": now, "skipped": f"only {have:,} rounds here, needs {MIN_WINDOWS:,}. Copy the full "
                "history over first (python -m s33k3r.carry)."}
    rows = report.build_rows(db)
    r = report.summarize(rows)
    del rows
    r["strategies"] = report.compare_strategies(db)
    _save(base / "report.json", r, indent=1)
    del r
    rep, new, rows = blend.build(strategy=STRATEGY)
    _save(base / "blend_report.json", rep, indent=1)
    out = summary(coin, rep, now)
    if retrain:
        old = blend.load_model()
        out["checks"] = checks(new, old, rep, rows, now)
        out["new_model"] = all(c["ok"] for c in out["checks"])
        if out["new_model"]:
            if old:
                _save(base / "blend.prev.json", old)  # to go back: copy it over blend.json
            _save(base / "blend.json", new)
    out["seconds"] = round(time.time() - now)
    return out


def _c(v) -> str:
    return "–" if v is None else f"{v * 100:+.1f}¢"


def show(o: dict) -> str:
    head = f"{o['coin'].upper()} · {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(o['when']))}"
    if o.get("error"):
        return f"{head}\n  FAILED: {o['error']}. The live model was not touched."
    if o.get("skipped"):
        return f"{head}\n  Skipped: {o['skipped']}"
    a = o["grade_a"]
    lines = [head, f"  Early blend, grade A (backtest, {o['windows']:,} rounds): {a['n'] or 0:,} calls, {_c(a['avg_pnl'])} each "
                   f"(range {_c(a['ci_low'])} to {_c(a['ci_high'])})"]
    recent = o.get("recent_a") or {}
    if recent.get("n") is not None:
        lines.append(f"  Last 28 days: {recent['n']:,} grade-A calls, {_c(recent['avg_pnl'])} each")
        if recent["n"] < FEW_CALLS:
            lines.append("  LOOK: almost no grade-A calls lately. The full-year average is about the past, not about now.")
    if o.get("months"):
        lines.append("  month    rounds  spread  gap vs Kalshi  all calls  grade A  A each")
        lines += [f"  {m['month']}  {m['rounds']:>6} {_c(m['spread']).lstrip('+'):>7} {_c(m['gap']).lstrip('+'):>14} {m['calls']:>10} "
                  f"{m['a']:>8} {_c(m['a_avg']):>7}" for m in o["months"]]
    if a["ci_low"] is None or a["ci_low"] <= 0:
        lines.append("  LOOK: the backtest range now touches zero. Don't trade on it until this is understood.")
    if "new_model" in o:
        lines.append("  Retrain: new model is live" if o["new_model"] else "  Retrain: KEPT THE OLD MODEL")
        lines += [f"    {'ok ' if c['ok'] else 'NO '} {c['name']}: {c['detail']}" for c in o["checks"]]
    return "\n".join(lines)


def log_path() -> Path:
    return config.ROOT / "data" / "nightly_log.json"


def read_log() -> list[dict]:
    try:
        return json.loads(log_path().read_text())
    except (OSError, ValueError):
        return []


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--coins", default="btc", help="comma list (default btc)")
    ap.add_argument("--retrain", action="store_true", help="use the new model if it passes every check")
    ap.add_argument("--retrain-on-sunday", action="store_true", help="the same, but only on Sundays (UTC)")
    ap.add_argument("--no-download", action="store_true")
    ap.add_argument("--show", action="store_true", help="print the last results and stop")
    a = ap.parse_args()
    if a.show:
        last = {o["coin"]: o for o in read_log()}
        print("\n".join(show(o) for o in last.values()) or "No nightly run yet.")
        return
    retrain = a.retrain or (a.retrain_on_sunday and time.gmtime().tm_wday == 6)
    failed = False
    for c in [x.strip().lower() for x in a.coins.split(",") if x.strip()]:
        try:
            o = run_coin(c, retrain, download=not a.no_download)
        except Exception as e:  # noqa: BLE001  one coin failing shouldn't stop the rest
            traceback.print_exc()
            o, failed = {"coin": c, "when": time.time(), "error": f"{type(e).__name__}: {e}"}, True
        log_path().parent.mkdir(parents=True, exist_ok=True)
        _save(log_path(), (read_log() + [o])[-200:], indent=1)
        print(show(o))
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
