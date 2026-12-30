"""Market scout: is there any kind of Kalshi market where patient limit orders really made money lately?

    python -m s33k3r.scout                 # every category, last 60 days (public data, no key, about an hour)
    python -m s33k3r.scout --no-download   # only the answer, from what's already saved

Why this question: buying at the asking price lost in Bitcoin, and public tests of weather models lost too. The one
thing two independent studies found was that resting limit orders did better than market orders, most of all in
entertainment, media and world events, and that limit buys at 50¢ or more did best. Their data is mostly older, and one
of them ignored fees. So: does it still hold, now, after fees?

The pass lines were fixed on Dec 29, 2026, before any result. The first version COUNTED wrong: on made-up fair markets,
where nobody can have an edge, it still showed +3 to +8¢ and often said PASS. So on Dec 30 the counting was replaced,
before the new version ever saw real data. The pass lines are the same. Don't change any of it after looking:
  * the 8 busiest series in each category, up to 400 random events in each, one random market in each event
  * one pretend order per event, placed at a random moment that's picked without looking at how things went. The next
    real trade where a resting order bought at 50¢ to 97¢ fills it. No such trade: no order
  * it pays Kalshi's maker fee (at 10 contracts) where that series has one, and is held to the end
  * markets that haven't finished count too, at today's price. Leaving them out would only show the quick endings
  * PASS for a category: 200+ events, the range above zero even after allowing for looking at many categories
    (99.7%, not 95%), and both the older and the newer half positive
  * more than 5¢ each is treated as a bug, not a win
  * added later on Dec 30, and it can only make a pass harder: markets on the same day often win and lose together
    (coins, stock indexes, weather), so the range is also worked out day by day and the wider one is used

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
import statistics
import time
from collections import defaultdict

from . import config
from .feeds import _num, parse_ts, parse_trade
from .history import Client, fetch_cutoff, progress

LOW, HIGH = .50, .97
DAYS, SERIES, EVENTS, PAGES, TRIES = 60, 8, 400, 30, 60   # series a category, events a series, pages of 1,000 markets, reads before an order is cancelled
NEED, Z, TOO_GOOD = 200, 3.0, .05
MAKER = {"quadratic_with_maker_fees": .0175, "quadratic_with_combo_maker_fees": .035}
SCHEMA = """CREATE TABLE IF NOT EXISTS orders (           -- (the first version's numbers are in a table called scout: wrong, not used)
    event TEXT PRIMARY KEY, category TEXT, series TEXT, ticker TEXT,
    placed REAL, filled REAL, side TEXT, price REAL,       -- filled is empty when nobody traded with it
    open INTEGER, maker_each REAL, taker_each REAL);       -- open=1: not finished, counted at that day's price
"""


def fee(price: float, rate: float, contracts: float = config.FEE_CONTRACTS) -> float:
    """Per contract, rounded up to the cent over the whole trade like Kalshi's fee table."""
    if rate <= 0 or contracts <= 0:
        return 0.0
    return math.ceil(rate * contracts * price * (1 - price) * 100 - 1e-9) / 100 / contracts


def resting(t: dict) -> tuple[str, float] | None:
    """The order on the other side of a trade, if it's one we look at. Taker bought YES at 40c = somebody's order bought NO at 60c."""
    side = "no" if t["side"] == "yes" else "yes"
    price = t["yes_price"] if side == "yes" else 1 - t["yes_price"]
    return (side, price) if LOW - 1e-9 <= price <= HIGH + 1e-9 else None


def score(side: str, price: float, yes_worth: float, maker_rate: float, taker_rate: float) -> tuple[float, float]:
    """(the resting order, the person who took it), after fees."""
    worth = yes_worth if side == "yes" else 1 - yes_worth
    return worth - price - fee(price, maker_rate), price - worth - fee(price, taker_rate)


def yes_worth(m: dict) -> tuple[float, bool] | None:
    """What YES paid, or what it's worth today if the market isn't finished: (value, still open)."""
    if m.get("result") in ("yes", "no"):
        return float(m["result"] == "yes"), False
    paid = _num(m.get("settlement_value_dollars"))
    if m.get("result") and paid is not None:
        return paid, False
    bid, ask, last = (_num(m.get(k)) for k in ("yes_bid_dollars", "yes_ask_dollars", "last_price_dollars"))
    if bid and ask and 0 < bid <= ask < 1:
        return (bid + ask) / 2, True
    return (last, True) if last else None


async def pages(c: Client, path: str, key: str, params: dict, most: int) -> tuple[list[dict], bool]:
    """(rows, whether that was all of them)."""
    out, cursor = [], None
    for _ in range(most):
        j = await c.get(f"{config.KALSHI_API}{path}", {**params, **({"cursor": cursor} if cursor else {})}, ok404=True) or {}
        out += j.get(key) or []
        cursor = j.get("cursor")
        if not cursor or not j.get(key):
            return out, True
    return out, False


async def list_markets(c: Client, series: str, since: float, now: float) -> tuple[list[dict], float] | None:
    """Every market of a series that ended since `since`, plus the unfinished ones. A series with too many markets
    gets a shorter time window, never a random part of the list. Returns (markets, the since that was used)."""
    rest = []
    for status in ("closed", "open"):
        ms, whole = await pages(c, "/markets", "markets", {"series_ticker": series, "status": status, "limit": 1000}, PAGES)
        if not whole:
            return None
        rest += ms
    for _ in range(6):
        ms, whole = await pages(c, "/markets", "markets", {"series_ticker": series, "status": "settled", "min_settled_ts": int(since),
                                                          "max_settled_ts": int(now), "limit": 1000}, PAGES)
        if whole:
            return list({m["ticker"]: m for m in rest + ms}.values()), since     # settled last: it wins if a market moved meanwhile
        since = now - (now - since) / 2
    return None


def pick_series(series: list[dict]) -> dict[str, list[dict]]:
    """The busiest series in each category. Flat-fee series and combos work differently, so they're left out."""
    by = defaultdict(list)
    for s in series:
        if s.get("category") and s.get("ticker") and s.get("fee_type") in ("quadratic", *MAKER) and not s["ticker"].startswith("KXMVE"):
            by[s["category"]].append(s)
    return {k: sorted(v, key=lambda s: -(_num(s.get("volume_fp")) or 0))[:SERIES] for k, v in by.items()}


def plan(ms: list[dict], series: str, since: float, now: float) -> list[tuple[dict, float]]:
    """(market, when the order goes in) for random events. Everything here could have been decided at that moment: the wait
    after opening is random, up to how long markets in this series usually last, never based on how long THIS one lasted."""
    rnd, by, lasts = random.Random(series), defaultdict(list), []
    for m in ms:
        o, e = parse_ts(m.get("open_time")), parse_ts(m.get("close_time"))
        if o and e and e > o:
            by[m.get("event_ticker") or m["ticker"]].append((m, o, e))
            if m.get("result"):
                lasts.append(e - o)
    if not lasts:
        return []
    usual, out = statistics.median(lasts), []
    for event in sorted(by):
        r = random.Random(event)                                    # the same event always gets the same order
        m, o, e = r.choice(sorted(by[event], key=lambda x: x[0]["ticker"]))
        at = math.ceil(o + r.random() * usual)
        # Before `since` we'd only see the markets that lasted. No volume means nobody could have filled it.
        if since <= at < min(e, now) and (_num(m.get("volume_fp")) or 0) > 0:
            out.append((m, at))
    return rnd.sample(out, min(EVENTS, len(out)))


async def first_fill(c: Client, ticker: str, at: float, end: float) -> tuple[float, str, float] | None:
    """The first trade from `at` on that fills the order: (when, side, price). Kalshi lists newest first, so walk forward in steps."""
    lo, step = at, max(60.0, (end - at) / 16)
    for _ in range(TRIES):
        if lo > end:
            return None
        hi = min(end, lo + step)
        p = {"ticker": ticker, "limit": 1000, "min_ts": int(lo) - 1, "max_ts": int(hi) + 2}
        raw, whole = await pages(c, "/markets/trades", "trades", p, 1 if step > 2 else 50)
        if not whole and step > 2:                                  # too busy: the oldest ones are cut off, so take a smaller step
            step = max(2.0, step / 8)
            continue
        ts = [t for t in (parse_trade(x) for x in reversed(raw) if not x.get("is_block_trade")) if t and lo <= t["ts"] <= hi]
        for t in sorted(ts, key=lambda t: t["ts"]):
            if r := resting(t):
                return t["ts"], *r
        if hi >= end:
            return None
        lo, step = hi, step * 4
    return None                                                     # waited too long: cancelled


async def start_of_data(c: Client, since: float) -> float:
    """Kalshi moves old markets and old trades to an archive on their own dates. Use the later one."""
    j = await c.get(f"{config.KALSHI_API}/historical/cutoff", ok404=True) or {}
    return max([since] + [t for t in (parse_ts(j.get(k)) for k in ("market_settled_ts", "trades_created_ts")) if t])


async def download(db: sqlite3.Connection, transport=None, now: float | None = None) -> None:
    now = now or time.time()
    c = Client(transport)
    try:
        since = await start_of_data(c, now - DAYS * 86400)
        if since > now - DAYS * 86400:
            print(f"Kalshi moved older trades to its archive: using the last {(now - since) / 86400:.0f} days.")
        got = await c.get(f"{config.KALSHI_API}/series", {"include_volume": "true"})
        have = {r[0] for r in db.execute("SELECT event FROM orders")}
        picked = [(cat, s) for cat, ss in sorted(pick_series(got.get("series") or []).items()) for s in ss]
        todo, skipped = [], []
        for i, (cat, s) in enumerate(picked):
            found = await list_markets(c, s["ticker"], since, now)
            if not found:
                skipped.append(s["ticker"])
            else:
                todo += [(cat, s, m, at) for m, at in plan(found[0], s["ticker"], found[1], now)
                         if (m.get("event_ticker") or m["ticker"]) not in have]
            progress("lists", i + 1, len(picked))
        if skipped:
            print("Too many markets to list, left out: " + ", ".join(skipped))
        random.Random(1).shuffle(todo)                              # stopping early then leaves a fair part of everything
        print(f"Placing {len(todo):,} pretend orders in past markets…")

        async def one(cat, s, m, at):
            row = (m.get("event_ticker") or m["ticker"], cat, s["ticker"], m["ticker"], at)
            worth = yes_worth(m)
            f = await first_fill(c, m["ticker"], at, min(parse_ts(m["close_time"]), now)) if worth else None
            if not f:
                return (*row, None, None, None, None, None, None)
            mult = _num(s.get("fee_multiplier"))
            mult = 1.0 if mult is None else mult
            return (*row, *f, int(worth[1]), *score(f[1], f[2], worth[0], MAKER.get(s["fee_type"], 0) * mult, .07 * mult))

        failed = 0
        for i in range(0, len(todo), 20):
            for r in await asyncio.gather(*(one(*x) for x in todo[i:i + 20]), return_exceptions=True):
                if isinstance(r, Exception):
                    failed += 1
                else:
                    db.execute("INSERT OR REPLACE INTO orders VALUES (?,?,?,?,?,?,?,?,?,?,?)", r)
            db.commit()
            progress("orders", min(i + 20, len(todo)), len(todo))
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
    spread, days, z = sum((x - mean) ** 2 for x in v) * n / (n - 1), defaultdict(float), Z
    for when, x in xs:
        days[(when - 18000) // 86400] += x - mean                   # New York's day, near enough
    if len(days) > 1:
        z *= 1 + (Z * Z + 1) / (4 * (len(days) - 1))                # a month is only 30 days: allow more (Student's t)
        spread = max(spread, sum(x * x for x in days.values()) * len(days) / (len(days) - 1))
    half = z * math.sqrt(spread) / n
    halves = [sum(p) / len(p) for p in (v[:n // 2], v[n // 2:])]
    verdict = ("too few" if n < NEED else "check for a bug" if mean > TOO_GOOD else
               "PASS" if mean - half > 0 and min(halves) > 0 else "fail" if mean + half < 0 else "no proof")
    return {"events": n, "each": mean, "low": mean - half, "high": mean + half, "halves": halves, "verdict": verdict}


def report(db: sqlite3.Connection) -> dict:
    db.row_factory = sqlite3.Row
    by = defaultdict(list)
    for r in db.execute("SELECT * FROM orders WHERE filled IS NOT NULL"):
        by[r["category"]].append(r)
    out = [{"category": cat, **summary([(r["placed"], r["maker_each"]) for r in rs]), "open": sum(r["open"] for r in rs),
            "taker": sum(r["taker_each"] for r in rs) / len(rs)} for cat, rs in by.items()]
    return {"made": time.time(), "days": DAYS, "rows": sorted(out, key=lambda r: -(r["each"] or 0))}


def show(rep: dict) -> str:
    if not rep["rows"]:
        return "Nothing saved yet. Run it without --no-download first."
    c = lambda v: "–" if v is None else f"{v * 100:+.1f}¢"                       # noqa: E731
    out = ["One pretend resting buy per event at 50 to 97¢, after fees (per contract)", "",
           f"{'Category':<26}{'Orders':>7}{'Open':>6}{'Each':>8}{'Range':>18}{'Older/newer half':>19}{'Takers':>9}  Verdict"]
    for r in rep["rows"]:
        rng = f"{c(r['low'])} to {c(r['high'])}" if r["low"] is not None else "–"
        hv = " / ".join(c(x) for x in r["halves"]) if r["halves"] else "–"
        out.append(f"{r['category'][:25]:<26}{r['events']:>7,}{r['open']:>6,}{c(r['each']):>8}{rng:>18}{hv:>19}{c(r['taker']):>9}  {r['verdict']}")
    won = [r["category"] for r in rep["rows"] if r["verdict"] == "PASS"]
    out += ["", ("Passed: " + ", ".join(won) + ". Next step: pretend orders on live markets. Not money yet.") if won else
            "Nothing passed. That's an answer too: don't build a bot for these from this idea."]
    out.append("Open = not finished yet, counted at today's price. Range = where the true number probably is.")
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
