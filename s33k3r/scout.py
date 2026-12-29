"""Market scout: is there any kind of Kalshi market where patient limit orders really made money lately?

    python -m s33k3r.scout                 # every category, last 60 days (public data, no key, 30 to 60 minutes)
    python -m s33k3r.scout --no-download   # only the answer, from what's already saved

Why this question: buying at the asking price lost in Bitcoin, and public tests of weather models lost too. The one
thing two independent studies found was that resting limit orders did better than market orders, most of all in
entertainment, media and world events, and that limit buys at 50¢ or more did best. Their data is mostly older, and one
of them ignored fees. So: does it still hold, now, after fees?

The rule was fixed on Dec 29, 2026, BEFORE seeing any result. Don't change it after looking:
  * settled markets from the last 60 days, the 8 busiest series in each category, up to 60 random events in
    each series and 2 random markets in each event
  * every real trade had somebody's resting order on the other side. We score that order: it bought at 50¢ to 97¢, pays
    Kalshi's maker fee (at 10 contracts) where that series has one, and is held to the end
  * each EVENT counts once (its trades and its markets are averaged), because they win and lose together
  * PASS for a category: 200+ events, the range above zero even after allowing for looking at many categories
    (99.7%, not 95%), and both the older and the newer half positive
  * more than 5¢ each is treated as a bug, not a win

What a pass means: "worth testing with live, pretend orders". It's the AVERAGE resting order. Yours waits behind older
ones at the same price, and gets filled more easily when the price is about to go against you, so expect less.
Changes nothing in the bot: it keeps its own file (data/scout.db) and places no orders.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import sqlite3
import time
from collections import defaultdict

from . import config
from .feeds import _num, parse_ts, parse_trade
from .history import Client, fetch_cutoff, progress

LOW, HIGH = .50, .97
DAYS, SERIES, EVENTS, EACH, PAGES = 60, 8, 60, 2, 5        # series a category, events a series, markets an event, pages of 1,000 trades
NEED, Z, TOO_GOOD = 200, 3.0, .05
MAKER = {"quadratic_with_maker_fees": .0175, "quadratic_with_combo_maker_fees": .035}
SCHEMA = """CREATE TABLE IF NOT EXISTS scout (
    ticker TEXT PRIMARY KEY, category TEXT, series TEXT, event TEXT, settled REAL, trades INTEGER,
    maker_n INTEGER, maker_each REAL,         -- resting buys at 50-97c: how many, average result after fees
    taker_n INTEGER, taker_each REAL);        -- the people who took those orders, after their fee
"""


def fee(price: float, rate: float, contracts: float = config.FEE_CONTRACTS) -> float:
    """Per contract, rounded up to the cent over the whole trade like Kalshi's fee table."""
    if rate <= 0 or contracts <= 0:
        return 0.0
    return math.ceil(rate * contracts * price * (1 - price) * 100 - 1e-9) / 100 / contracts


def score(trades: list[dict], result: str, maker_rate: float, taker_rate: float) -> dict:
    """The resting side of every trade. If the taker bought YES at 40c, somebody's order bought NO at 60c."""
    mk, tk = [], []
    for t in trades:
        side = "no" if t["side"] == "yes" else "yes"
        price = t["yes_price"] if side == "yes" else 1 - t["yes_price"]
        if not LOW - 1e-9 <= price <= HIGH + 1e-9:
            continue
        won = side == result
        mk.append(won - price - fee(price, maker_rate))
        tk.append((not won) - (1 - price) - fee(price, taker_rate))
    avg = lambda x: sum(x) / len(x) if x else None                              # noqa: E731
    return {"maker_n": len(mk), "maker_each": avg(mk), "taker_n": len(tk), "taker_each": avg(tk)}


async def pages(c: Client, path: str, key: str, params: dict, most: int) -> list[dict]:
    out, cursor = [], None
    for _ in range(most):
        j = await c.get(f"{config.KALSHI_API}{path}", {**params, **({"cursor": cursor} if cursor else {})}, ok404=True) or {}
        out += j.get(key) or []
        cursor = j.get("cursor")
        if not cursor or not j.get(key):
            break
    return out


def pick_series(series: list[dict]) -> dict[str, list[dict]]:
    """The busiest series in each category. Flat-fee series and combos work differently, so they're left out."""
    by = defaultdict(list)
    for s in series:
        if s.get("category") and s.get("ticker") and s.get("fee_type") in ("quadratic", *MAKER) and not s["ticker"].startswith("KXMVE"):
            by[s["category"]].append(s)
    return {k: sorted(v, key=lambda s: -(_num(s.get("volume_fp")) or 0))[:SERIES] for k, v in by.items()}


def sample(ms: list[dict], seed: str) -> list[dict]:
    """Random events, then random markets inside each. Seeded, so a second run picks the same ones."""
    rnd, by = random.Random(seed), defaultdict(list)
    for m in ms:
        by[m.get("event_ticker") or m["ticker"]].append(m)
    events = rnd.sample(sorted(by), min(EVENTS, len(by)))
    return [m for e in events for m in rnd.sample(by[e], min(EACH, len(by[e])))]


async def download(db: sqlite3.Connection, transport=None, now: float | None = None) -> None:
    now = now or time.time()
    since, c = now - DAYS * 86400, Client(transport)
    try:
        cutoff = await fetch_cutoff(c) or 0
        if cutoff > since:
            print(f"Kalshi moved older trades to its archive: using the last {(now - cutoff) / 86400:.0f} days.")
            since = cutoff
        got = await c.get(f"{config.KALSHI_API}/series", {"include_volume": "true"})
        have = {r[0] for r in db.execute("SELECT ticker FROM scout")}
        todo = []
        for cat, ss in sorted(pick_series(got.get("series") or []).items()):
            for s in ss:
                ms = await pages(c, "/markets", "markets", {"series_ticker": s["ticker"], "status": "settled",
                                 "min_settled_ts": int(since), "max_settled_ts": int(now), "limit": 1000}, 5)
                ms = [m for m in ms if m.get("result") in ("yes", "no") and (_num(m.get("volume_fp")) or 0) > 0]
                ms.sort(key=lambda m: m["ticker"])
                ms = sample(ms, s["ticker"])
                todo += [(cat, s, m) for m in ms if m["ticker"] not in have]
        print(f"Reading the trades of {len(todo):,} settled markets…")

        async def one(cat, s, m):
            raw = await pages(c, "/markets/trades", "trades", {"ticker": m["ticker"], "limit": 1000}, PAGES)
            trades = [t for t in (parse_trade(x) for x in raw if not x.get("is_block_trade")) if t]
            mult = _num(s.get("fee_multiplier"))
            mult = 1.0 if mult is None else mult
            r = score(trades, m["result"], MAKER.get(s["fee_type"], 0) * mult, .07 * mult)
            return (m["ticker"], cat, s["ticker"], m.get("event_ticker") or m["ticker"],
                    parse_ts(m.get("settlement_ts") or m.get("close_time")) or now, len(trades),
                    r["maker_n"], r["maker_each"], r["taker_n"], r["taker_each"])

        failed = 0
        for i in range(0, len(todo), 20):
            for r in await asyncio.gather(*(one(*x) for x in todo[i:i + 20]), return_exceptions=True):
                if isinstance(r, Exception):
                    failed += 1
                else:
                    db.execute("INSERT OR REPLACE INTO scout VALUES (?,?,?,?,?,?,?,?,?,?)", r)
            db.commit()
            progress("markets", min(i + 20, len(todo)), len(todo))
        if failed:
            print(f"{failed} markets couldn't be read. Run it again to fill them in.")
    finally:
        await c.close()


def summary(xs: list[tuple[float, float]]) -> dict:
    """xs: (when, result) per event."""
    n = len(xs)
    if n < 2:
        return {"events": n, "each": xs[0][1] if xs else None, "low": None, "high": None, "halves": None, "verdict": "too few"}
    xs = sorted(xs)
    v = [x for _, x in xs]
    mean = sum(v) / n
    half = Z * math.sqrt(sum((x - mean) ** 2 for x in v) / (n - 1) / n)
    halves = [sum(p) / len(p) for p in (v[:n // 2], v[n // 2:])]
    verdict = ("too few" if n < NEED else "check for a bug" if mean > TOO_GOOD else
               "PASS" if mean - half > 0 and min(halves) > 0 else "fail" if mean + half < 0 else "no proof")
    return {"events": n, "each": mean, "low": mean - half, "high": mean + half, "halves": halves, "verdict": verdict}


def report(db: sqlite3.Connection) -> dict:
    db.row_factory = sqlite3.Row
    ev: dict = defaultdict(lambda: defaultdict(list))
    for r in db.execute("SELECT * FROM scout WHERE maker_n > 0"):
        ev[r["category"]][r["event"]].append(r)
    out = []
    for cat, events in ev.items():
        avg = lambda k: [(max(m["settled"] for m in ms), sum(m[k] for m in ms) / len(ms)) for ms in events.values()]   # noqa: B023,E731
        t = summary(avg("taker_each"))
        out.append({"category": cat, "markets": sum(len(m) for m in events.values()), **summary(avg("maker_each")), "taker": t["each"]})
    return {"made": time.time(), "days": DAYS, "rows": sorted(out, key=lambda r: -(r["each"] or 0))}


def show(rep: dict) -> str:
    if not rep["rows"]:
        return "Nothing saved yet. Run it without --no-download first."
    c = lambda v: "–" if v is None else f"{v * 100:+.1f}¢"                       # noqa: E731
    out = [f"Resting buys at 50 to 97¢, last {rep['days']} days, after fees (per contract, each event counted once)", "",
           f"{'Category':<26}{'Events':>7}{'Each':>8}{'Range':>18}{'Older/newer half':>19}{'Takers':>9}  Verdict"]
    for r in rep["rows"]:
        rng = f"{c(r['low'])} to {c(r['high'])}" if r["low"] is not None else "–"
        hv = " / ".join(c(x) for x in r["halves"]) if r["halves"] else "–"
        out.append(f"{r['category'][:25]:<26}{r['events']:>7,}{c(r['each']):>8}{rng:>18}{hv:>19}{c(r['taker']):>9}  {r['verdict']}")
    won = [r["category"] for r in rep["rows"] if r["verdict"] == "PASS"]
    out += ["", ("Passed: " + ", ".join(won) + ". Next step: pretend orders on live markets. Not money yet.") if won else
            "Nothing passed. That's an answer too: don't build a bot for these from this idea."]
    out.append("These are average resting orders. Yours would wait in line behind others, so expect less.")
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-download", action="store_true")
    a = ap.parse_args()
    path = config.ROOT / "data" / "scout.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.executescript(SCHEMA)
    if not a.no_download:
        asyncio.run(download(db))
    rep = report(db)
    (path.parent / "scout_report.json").write_text(json.dumps(rep, indent=1))
    print("\n" + show(rep))


if __name__ == "__main__":
    main()
