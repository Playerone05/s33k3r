"""Do limit orders make money here? Instead of paying the asking price, name your own price and wait to be filled.

    python -m s33k3r.limit                 # download what's missing (about an hour the first time), then the answer
    python -m s33k3r.limit --no-download   # only the answer, from what's already saved

No key needed, and it places no orders: it replays Kalshi's real trades.

The rule was fixed on Dec 29, 2026, BEFORE seeing any result. One setting, one test. Don't try other minutes or prices after:
  * every other round from Sep 1 to Dec 28, 2026 (UTC). Later rounds are kept for the repeat
  * at 14, 10, 7 and 4 minutes left, join the best bid on BOTH sides, so no direction is favoured
  * skipped if our price is outside 5¢ to 95¢ or the gap between the two sides is over 5¢
  * the order reaches Kalshi 5 seconds later. If the last trade by then is already past our price, Kalshi would refuse
    it (post only), so there is no order. It's cancelled after 60 seconds
  * it counts as filled only when somebody trades PAST our price. A trade AT our price fills whoever was first in line,
    which we can't know, so those are shown but never counted
  * score 1: Kalshi's middle price at the first whole minute at least 60 seconds after the fill, minus our price and fee
  * score 2: held to the end
  * PASS: 3,500+ fills, score 1's whole 95% range above zero, score 2 not below zero, and both halves of the rounds
    positive on score 1. Fills in one round move together, so the ranges treat a round as one piece of evidence
  * more than 3¢ each on score 1 is treated as a bug, not a win
A pass means "place pretend orders live, on new rounds". It never means "trade".

The data is checked first: Kalshi's saved price has to agree with the trades made in the 2 seconds after it.
Changes nothing in the bot: it only adds its own tables (limit_*) and writes data/limit_report.json.
"""
from __future__ import annotations

import argparse
import asyncio
import calendar
import json
import math
import os
import time

from . import config, history
from .feeds import parse_trade
from .maker import maker_fee

SINCE = calendar.timegm((2026, 9, 1, 0, 0, 0))
UNTIL = calendar.timegm((2026, 12, 29, 0, 0, 0))
MOMENTS = (840, 600, 420, 240)             # seconds left when an order is sent
DELAY, REST, LATER = 5, 60, 60
LOW, HIGH, MAX_GAP = 0.05, 0.95, 0.05
MIN_ROUNDS, MIN_FILLS = 2_000, 3_500
TOO_GOOD, OFF = 0.03, 0.03
MAKER_RATE = 0.0175                        # only if Kalshi lists this market as charging makers
EPS = 1e-6

SCHEMA = """
CREATE TABLE IF NOT EXISTS limit_trades (       -- per second: who started the trade, and the lowest, highest and last UP price
    ticker TEXT, s INTEGER, taker TEXT, lo REAL, hi REAL, last REAL, PRIMARY KEY (ticker, s, taker)
);
CREATE TABLE IF NOT EXISTS limit_done (ticker TEXT PRIMARY KEY, n INTEGER);
CREATE TABLE IF NOT EXISTS limit_info (k TEXT PRIMARY KEY, v TEXT);
"""


def picked(close: float) -> bool:
    """Every other round, swapping each day so both halves of the hour are covered."""
    c = int(round(close))
    return (c // 900 + c // 86400) % 2 == 0


# ----------------------------------------------------------------- download
def squeeze(trades: list[dict]) -> list[tuple]:
    out: dict[tuple, list] = {}
    for t in sorted(trades, key=lambda t: t["ts"]):
        k, p = (int(t["ts"]), t["side"]), t["yes_price"]
        if k in out:
            b = out[k]
            b[0], b[1], b[2] = min(b[0], p), max(b[1], p), p
        else:
            out[k] = [p, p, p]
    return [(s, side, *v) for (s, side), v in out.items()]


async def _piece(c: history.Client, ticker: str, start: int, end: int, archived: bool) -> list[dict]:
    paths = ["/historical/trades", "/markets/trades"]
    for path in paths if archived else paths[::-1]:
        got, cursor = [], None
        for _ in range(20):
            p = {"ticker": ticker, "limit": 1000, "min_ts": start - 1, "max_ts": end + 1}
            if cursor:
                p["cursor"] = cursor
            j = await c.get(f"{config.KALSHI_API}{path}", p, ok404=True) or {}
            got += [d for d in map(parse_trade, j.get("trades") or []) if d and start <= d["ts"] < end]
            cursor = j.get("cursor")
            if not cursor or not j.get("trades"):
                break
        if got:
            return got
    return []


async def _round(c: history.Client, w: dict, cutoff: float | None, need_quotes: bool) -> tuple[list, list]:
    close, old = int(round(w["close_ts"])), bool(cutoff and w["close_ts"] < cutoff)
    quotes = await history.fetch_quotes(c, w, cutoff) if need_quotes else []
    parts = await asyncio.gather(*(_piece(c, w["ticker"], close - left, close - left + DELAY + REST, old) for left in MOMENTS))
    return quotes, squeeze([t for p in parts for t in p])


def windows(db) -> list[dict]:
    return [dict(r) for r in db.execute(
        "SELECT ticker, open_ts, close_ts, result FROM hist_windows WHERE close_ts > ? AND close_ts <= ? "
        "AND result IN ('yes','no') ORDER BY close_ts", [SINCE, UNTIL]) if picked(r["close_ts"])]


async def download(db, transport=None, now: float | None = None, per_second: float = 2) -> str:
    """Fill the gaps. Safe to stop and run again."""
    now = now or time.time()
    end, have = min(now, UNTIL), [r[0] for r in db.execute(
        "SELECT close_ts FROM hist_windows WHERE close_ts > ? AND close_ts <= ? ORDER BY close_ts", [SINCE, UNTIL])]
    if not have or have[0] > SINCE + 86400 or have[-1] < end - 3600:
        first = SINCE if not have or have[0] > SINCE + 86400 else have[-1]
        await history.run((now - first) / 86400 + .1, quotes=False, transport=transport, now=now)
    done = {r[0] for r in db.execute("SELECT ticker FROM limit_done")}
    quoted = {r[0] for r in db.execute("SELECT ticker FROM hist_quotes GROUP BY ticker HAVING COUNT(*) >= ?", [len(history.MINUTES) - 1])}
    todo, c, failed = [w for w in windows(db) if w["ticker"] not in done], history.Client(transport), 0
    print(f"Still to download: {len(todo):,} rounds (about {len(todo) / per_second / 60:.0f} minutes or more). "
          "You can stop and run it again.")
    try:
        try:
            j = await c.get(f"{config.KALSHI_API}/series/{config.SERIES}", ok404=True)
            kind = ((j or {}).get("series") or {}).get("fee_type")
            if kind:
                db.execute("INSERT OR REPLACE INTO limit_info VALUES ('fee_type',?)", [str(kind)])
                db.commit()
        except Exception:  # noqa: BLE001  (the report says it wasn't confirmed)
            pass
        cutoff = await history.fetch_cutoff(c)
        size = max(1, int(per_second * 2))
        for i in range(0, len(todo), size):                 # a few rounds a second, so the live bot keeps its share
            began, batch = time.monotonic(), todo[i:i + size]
            res = await asyncio.gather(*(_round(c, w, cutoff, w["ticker"] not in quoted) for w in batch), return_exceptions=True)
            for w, r in zip(batch, res):
                if isinstance(r, BaseException):
                    failed += 1
                    continue
                db.executemany("INSERT OR REPLACE INTO hist_quotes VALUES (?,?,?,?,?,?)", r[0])
                db.executemany("INSERT OR REPLACE INTO limit_trades VALUES (?,?,?,?,?,?)", [(w["ticker"], *t) for t in r[1]])
                db.execute("INSERT OR REPLACE INTO limit_done VALUES (?,?)", [w["ticker"], len(r[1])])
            db.commit()
            history.progress("rounds", min(i + size, len(todo)), len(todo))
            await asyncio.sleep(max(0.0, size / per_second - (time.monotonic() - began)))
        return f"{failed:,} rounds didn't download. Run it again to fill them in." if failed else ""
    finally:
        await c.close()


# --------------------------------------------------------------------- test
def order(trades: list[tuple], side: str, bid: float, ask: float, t: int) -> dict | None:
    """What happens to one order sent at second `t`. Trades are (second, taker, lo, hi, last), oldest first, in UP prices.
    Joining the DOWN bid is the same as offering UP at the asking price."""
    up = side == "YES"
    at = bid if up else ask
    px = bid if up else round(1 - ask, 4)
    if not LOW - EPS <= px <= HIGH + EPS:
        return None
    live = t + DELAY
    before = [x for x in trades if t <= x[0] < live]
    if before:
        s = before[-1][0]
        ends = [x[4] for x in before if x[0] == s]
        if (max(ends) < at - EPS) if up else (min(ends) > at + EPS):
            return None                                       # the price has already gone past us: refused
    past = touch = None
    for s, taker, lo, hi, _ in trades:
        if s < live or s >= live + REST or taker != ("no" if up else "yes"):
            continue
        if touch is None and (lo <= at + EPS if up else hi >= at - EPS):
            touch = s
        if lo < at - EPS if up else hi > at + EPS:
            past = s
            break
    return {"side": side, "price": px, "past": past, "touch": touch}


def later_mid(quotes: dict[int, tuple], close: int, fill: int) -> float | None:
    """Kalshi's middle price at the first whole minute at least LATER seconds after the fill."""
    left = (close - fill - 1 - LATER) // 60 * 60              # the fill happened somewhere inside its second
    q = quotes.get(left)
    return (q[0] + q[1]) / 2 if q and q[0] is not None and q[1] else None


def rows(db, rate: float = 0.0) -> tuple[list[dict], dict]:
    quotes: dict[str, dict] = {}
    for tk, left, yb, ya in db.execute(
            "SELECT q.ticker, q.secs_left, q.yes_bid, q.yes_ask FROM hist_quotes q JOIN limit_done d ON d.ticker = q.ticker"):
        quotes.setdefault(tk, {})[left] = (yb, ya)
    tape: dict[str, list] = {}
    for tk, *x in db.execute("SELECT ticker, s, taker, lo, hi, last FROM limit_trades ORDER BY ticker, s, taker"):
        tape.setdefault(tk, []).append(tuple(x))
    out, skip = [], {"not downloaded": 0, "no Kalshi prices": 0, "no trades": 0}
    done = {r[0] for r in db.execute("SELECT ticker FROM limit_done")}
    for w in windows(db):
        tk, close = w["ticker"], int(round(w["close_ts"]))
        q, tr = quotes.get(tk), tape.get(tk)
        if tk not in done or not q or not tr:
            skip["not downloaded" if tk not in done else "no trades" if q else "no Kalshi prices"] += 1
            continue
        won, r = w["result"] == "yes", {"t": close, "orders": [], "off": []}
        for left in MOMENTS:
            bid, ask = q.get(left) or (None, None)
            if bid is None or not ask or not 0 < ask - bid <= MAX_GAP + EPS:
                continue
            t = close - left
            r["off"] += [abs(x[4] - (bid + ask) / 2) for x in tr if t <= x[0] < t + 2]
            for side in ("YES", "NO"):
                o = order(tr, side, bid, ask, t)
                if not o:
                    continue
                o["left"], pays, fee = left, float(won == (side == "YES")), maker_fee(o["price"], config.FEE_CONTRACTS, rate)
                for k in ("past", "touch"):
                    m = later_mid(q, close, o[k]) if o[k] is not None else None
                    o[k] = None if m is None else {"later": (m if side == "YES" else 1 - m) - o["price"] - fee,
                                                   "end": pays - o["price"] - fee}
                r["orders"].append(o)
        out.append(r)
    return out, skip


def score(rounds: list[list[float]]) -> dict:
    """Average per fill, with a range that treats each round as one piece of evidence."""
    rounds = [r for r in rounds if r]
    n = sum(map(len, rounds))
    if not n:
        return {"n": 0, "avg": None, "low": None, "high": None}
    avg = sum(map(sum, rounds)) / n
    if len(rounds) < 2:
        return {"n": n, "avg": avg, "low": None, "high": None}
    se = math.sqrt(sum((sum(r) - avg * len(r)) ** 2 for r in rounds) * len(rounds) / (len(rounds) - 1)) / n
    return {"n": n, "avg": avg, "low": avg - 1.96 * se, "high": avg + 1.96 * se}


def judge(rs: list[dict]) -> dict:
    def take(kind, what, keep=lambda r, o: True):
        return score([[o[kind][what] for o in r["orders"] if o[kind] and keep(r, o)] for r in rs])
    middle = rs[len(rs) // 2]["t"] if rs else 0
    off = [x for r in rs for x in r["off"]]
    fills = [o for r in rs for o in r["orders"] if o["past"]]
    out = {"rounds": len(rs), "first": rs[0]["t"] if rs else None, "last": rs[-1]["t"] if rs else None,
           "orders": sum(len(r["orders"]) for r in rs), "off": sum(off) / len(off) if off else None,
           "later": take("past", "later"), "end": take("past", "end"),
           "halves": [take("past", "later", lambda r, o, h=h: (r["t"] >= middle) == h) for h in (False, True)],
           "sides": {s: sum(o["side"] == s for o in fills) for s in ("YES", "NO")},
           "hopeful": {"later": take("touch", "later"), "end": take("touch", "end")},
           "moments": {str(m): take("past", "later", lambda r, o, m=m: o["left"] == m) for m in MOMENTS}}
    out["verdict"] = verdict(out)
    return out


def verdict(r: dict) -> str:
    a, e, h = r["later"], r["end"], r["hopeful"]["later"]
    if r["rounds"] < MIN_ROUNDS:
        return f"NOT ENOUGH: {r['rounds']:,} usable rounds, needs {MIN_ROUNDS:,}."
    if r["off"] is None or r["off"] > OFF:
        return "DATA PROBLEM: Kalshi's saved prices and the trades right after them don't agree. Nothing below can be trusted until that's fixed."
    if a["n"] < MIN_FILLS:
        return f"NOT ENOUGH: {a['n']:,} sure fills, needs {MIN_FILLS:,}. There's no answer yet."
    if a["avg"] > TOO_GOOD:
        return "TOO GOOD TO BE TRUE: more than 3¢ each in a market with a 1¢ gap is almost surely a bug. Find it first."
    if a["low"] > 0 and e["avg"] >= 0 and all(x["n"] and x["avg"] > 0 for x in r["halves"]):
        return "PASSED. Not a reason to trade: next, place pretend orders live on rounds after Dec 28."
    if h["avg"] is not None and h["avg"] <= 0:
        return "NO: it loses even if you were always first in line. Drop it, don't retune it."
    return ("NO: the fills you could count on don't make money. It only looks good if you were always first in line, "
            "and you can't count on that. Drop it, don't retune it.")


def run(coin: str = "btc", fetch: bool = True, transport=None, now: float | None = None, per_second: float = 2) -> dict:
    config.use_coin(coin)
    db = history.connect()
    db.executescript(SCHEMA)
    note = asyncio.run(download(db, transport, now, per_second)) if fetch else ""
    kind = (db.execute("SELECT v FROM limit_info WHERE k='fee_type'").fetchone() or [None])[0]
    rate = MAKER_RATE if kind and "maker" in kind else 0.0
    rs, skip = rows(db, rate)
    db.close()
    rep = {"coin": coin, "when": time.time(), "note": note, "fee_type": kind, "maker_rate": rate, "skipped": skip, **judge(rs)}
    out = config.DB_PATH.parent / "limit_report.json"
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(rep, indent=1))
    os.replace(tmp, out)
    return rep


def show(r: dict) -> str:
    c = lambda v: "–" if v is None else f"{v * 100:+.1f}¢"  # noqa: E731
    s = lambda b: f"{b['n']:>7,} fills  {c(b['avg']):>7}  (95% range {c(b['low'])} to {c(b['high'])})"  # noqa: E731
    day = lambda t: time.strftime("%b %d", time.gmtime(t)) if t else "–"  # noqa: E731
    lines = [f"\n{r['coin'].upper()} · limit orders at the best bid · {r['rounds']:,} rounds, {day(r['first'])} to {day(r['last'])}"]
    if r["note"]:
        lines.append(f"  Note: {r['note']}")
    left_out = ", ".join(f"{n:,} {k}" for k, n in r["skipped"].items() if n)
    if left_out:
        lines.append(f"  Left out: {left_out}")
    lines.append("  Fee for limit orders: " + ("Kalshi charges makers here, included" if r["maker_rate"] else
                 "none on this market, per Kalshi" if r["fee_type"] else "taken as none, but Kalshi didn't confirm it"))
    if r["rounds"]:
        off = "–" if r["off"] is None else f"{r['off'] * 100:.1f}¢"
        lines += [f"  Data check: saved prices are {off} from the trades right after them (needs 3¢ or less)",
                  f"  Orders sent: {r['orders']:,}. Sure fills: {r['sides']['YES']:,} UP, {r['sides']['NO']:,} DOWN",
                  f"  A minute after the fill:  {s(r['later'])}", f"    first half              {s(r['halves'][0])}",
                  f"    second half             {s(r['halves'][1])}", f"  Held to the end:          {s(r['end'])}",
                  "  Only to look at, not to pick from:",
                  f"    always first in line, a minute after  {s(r['hopeful']['later'])}",
                  f"    always first in line, held to the end {s(r['hopeful']['end'])}"]
        lines += [f"    sent with {int(m) // 60:>2} min left, a minute after   {s(b)}" for m, b in r["moments"].items()]
    return "\n".join(lines + ["  " + r["verdict"], ""])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--coin", default="btc", choices=list(config.COINS))
    ap.add_argument("--no-download", action="store_true", help="use only what's already saved")
    a = ap.parse_args()
    print(show(run(a.coin, not a.no_download)))


if __name__ == "__main__":
    main()
