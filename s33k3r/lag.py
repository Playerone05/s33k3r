"""Is Kalshi slow? When the exchange price jumps, does Kalshi's price follow late enough to buy after fees?

    python -m s33k3r.lag                       # BTC, on the bot's own ~2-second recordings
    python -m s33k3r.lag --coins btc,eth,sol

The rule was fixed on Dec 26, 2026, BEFORE seeing any result. Don't tune it on the same recordings:
  * jump: the price moved at least 3 times its normal amount for 10 seconds
  * buy the side of the jump at the ask on the NEXT reading (you can't buy the price you were looking at)
  * at least 10 contracts for sale, 1 to 14 minutes left, only the first jump of each round
  * score: Kalshi's middle price 30 seconds later, minus what you paid, minus the fee
The score needs far fewer calls than waiting for the result, because one round's luck (about 48 cents) isn't in it.
It is generous: really getting out again costs a second fee and half the spread. So a pass here is a reason to look
closer, never a reason to trade.

Cross-check (added Dec 26 after the first result looked too good): the 2-second prices come from Kalshi's market list,
which could itself be behind. So every jump is scored again on the separately recorded order book, the prices you would
really buy at. If the two disagree, the order book wins and the answer is about our feed, not about Kalshi.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import os
import sqlite3
import time

from . import config
from .model import taker_fee_per_contract

LOOKBACK, JUMP, SCORE_AT = 10.0, 3.0, 30.0
MIN_SIZE, MIN_LEFT, MAX_LEFT = 10, 60, 840
MIN_CALLS = 200
AFTER = (0, 2, 5, 10, 30, 60)                  # seconds after the jump, for the "how fast does it follow" line


def _at(ts: list[float], i: int, when: float, slack: float) -> int | None:
    """Index of the first reading at or after `when`, if it came within `slack` seconds (no gaps in between)."""
    while i < len(ts) and ts[i] < when:
        i += 1
    return i if i < len(ts) and ts[i] - when <= slack else None


def _mid(r) -> float | None:
    b, a = r["yes_bid"], r["yes_ask"]
    return (a + b) / 2 if a is not None and b is not None and 0 < a <= 1 and 0 <= b < a else None


def round_call(rows: list, result: str | None) -> dict | None:
    """The first jump of one round, and what buying it would have done."""
    ts = [r["ts"] for r in rows]
    j = 0
    for i, r in enumerate(rows):
        while ts[j] < r["ts"] - LOOKBACK - 4:
            j += 1
        k = j
        while k < i and ts[k + 1] <= r["ts"] - LOOKBACK:
            k += 1
        old = rows[k]
        if not (LOOKBACK <= r["ts"] - old["ts"] <= LOOKBACK + 4) or not MIN_LEFT <= r["secs_left"] <= MAX_LEFT:
            continue
        if not r["btc"] or not old["btc"] or not r["sigma"]:
            continue
        z = math.log(r["btc"] / old["btc"]) / (r["sigma"] * math.sqrt(r["ts"] - old["ts"]))
        if abs(z) < JUMP:
            continue
        up, start = z > 0, _mid(old)
        n = _at(ts, i + 1, r["ts"] + 0.5, 6)                              # the next reading: the soonest you could buy
        if start is None or n is None:
            return None
        ask = rows[n]["yes_ask"] if up else rows[n]["no_ask"]
        size = rows[n]["yes_ask_size"] if up else rows[n]["no_ask_size"]
        s = _at(ts, n + 1, ts[n] + SCORE_AT, 6)
        later = _mid(rows[s]) if s is not None else None
        if ask is None or not 0 < ask < 1 or (size is not None and size < MIN_SIZE) or later is None:
            return None
        fee = taker_fee_per_contract(ask, config.FEE_CONTRACTS, config.FEE_RATE)
        side = lambda yes: yes if up else 1 - yes  # noqa: E731
        path = []
        for d in AFTER:
            m = _at(ts, i, r["ts"] + d, 4)
            v = _mid(rows[m]) if m is not None else None
            path.append(None if v is None else side(v) - side(start))
        won = None if result not in ("yes", "no") else int((result == "yes") == up)
        return {"ts": r["ts"], "up": up, "z": z, "price": ask, "score": side(later) - ask - fee, "path": path,
                "held": None if won is None else won - ask - fee}
    return None


def book_call(books: list[tuple], c: dict) -> dict | None:
    """The same buy on the order book: (ts, best yes bid, best no bid) readings, about 5 seconds apart."""
    ts = [b[0] for b in books]
    mid = lambda b: ((b[1] + 1 - b[2]) / 2) if c["up"] else ((b[2] + 1 - b[1]) / 2)  # noqa: E731
    before = [b for b in books if c["ts"] - LOOKBACK - 8 <= b[0] <= c["ts"] - LOOKBACK]
    n = _at(ts, 0, c["ts"] + 0.5, 8)
    s = _at(ts, n + 1, ts[n] + SCORE_AT, 10) if n is not None else None
    if not before or s is None:
        return None
    ask = 1 - (books[n][2] if c["up"] else books[n][1])
    if not 0 < ask < 1:
        return None
    path = []
    for d in AFTER:
        m = _at(ts, 0, c["ts"] + d, 8)
        path.append(None if m is None else mid(books[m]) - mid(before[-1]))
    return {"score": mid(books[s]) - ask - taker_fee_per_contract(ask, config.FEE_CONTRACTS, config.FEE_RATE),
            "path": path, "dearer": ask - c["price"]}


def read_books(db, ticker: str) -> list[tuple]:
    out = []
    for r in db.execute("SELECT ts, yes, no FROM orderbook WHERE ticker=? ORDER BY ts", [ticker]):
        y, n = json.loads(r["yes"] or "[]"), json.loads(r["no"] or "[]")
        if y and n and y[0][0] + n[0][0] < 1:
            out.append((r["ts"], y[0][0], n[0][0]))
    return out


def _path(calls: list[dict]) -> list[dict]:
    out = []
    for i, d in enumerate(AFTER):
        xs = [c["path"][i] for c in calls if c["path"][i] is not None]
        out.append({"secs": d, "moved": sum(xs) / len(xs) if xs else None})
    return out


def stats(xs: list[float]) -> dict:
    n = len(xs)
    if n < 2:
        return {"n": n, "avg": xs[0] if xs else None, "low": None, "high": None}
    m = sum(xs) / n
    se = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1) / n)
    return {"n": n, "avg": m, "low": m - 1.96 * se, "high": m + 1.96 * se}


def verdict(rep: dict) -> str:
    s, b = rep["score"], rep["book"]
    if s["n"] >= 30 and b["n"] >= 30 and s["low"] > 0 and b["low"] <= 0:
        return ("OUR PRICES ARE LATE, NOT KALSHI: on the real order book the profit is gone. The bot needs a faster "
                "price feed, and its live calls were made on old prices.")
    if min(s["n"], b["n"]) < MIN_CALLS:
        return f"NOT ENOUGH YET: {min(s['n'], b['n'])} of {MIN_CALLS} jumps. Keep recording."
    if s["low"] > 0 and all(h["avg"] > 0 for h in rep["halves"]):
        return "WORTH A CLOSER LOOK: Kalshi followed late by more than the fee. Next: the same rule, untouched, on new recordings."
    return "NO: Kalshi keeps up. What's left after the jump doesn't cover the fee."


def run(coin: str) -> dict:
    config.use_coin(coin)
    db = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True, timeout=30)
    db.row_factory = sqlite3.Row
    results = {r["ticker"]: r["result"] for r in db.execute("SELECT ticker, result FROM windows")}
    cur = db.execute("SELECT ts, ticker, secs_left, btc, sigma, yes_bid, yes_ask, no_ask, yes_ask_size, no_ask_size, "
                     "instr(ind, '\"quotes\": \"book\"') AS fresh FROM ticks WHERE ticker IS NOT NULL ORDER BY rowid")
    # once there are rounds recorded with order book prices, only those count: the older ones had late prices
    only_fresh = db.execute("SELECT 1 FROM ticks WHERE instr(ind, '\"quotes\": \"book\"') > 0 LIMIT 1").fetchone() is not None
    rounds, calls, first, last = 0, [], None, None
    for ticker, group in itertools.groupby(cur, key=lambda r: r["ticker"]):
        rows = [r for r in group if r["secs_left"] is not None]
        if len(rows) < 30 or (only_fresh and not rows[0]["fresh"]):
            continue
        rounds += 1
        first, last = first or rows[0]["ts"], rows[-1]["ts"]
        c = round_call(rows, results.get(ticker))
        if c:
            calls.append({**c, "ticker": ticker})
    booked = []
    for c in calls:
        b = book_call(read_books(db, c["ticker"]), c)
        if b:
            booked.append(b)
    db.close()
    half = len(calls) // 2
    rep = {"coin": coin, "when": time.time(), "first": first, "last": last, "rounds": rounds,
           "score": stats([c["score"] for c in calls]),
           "halves": [stats([c["score"] for c in calls[:half]]), stats([c["score"] for c in calls[half:]])],
           "held": stats([c["held"] for c in calls if c["held"] is not None]), "path": _path(calls),
           "book": stats([b["score"] for b in booked]), "book_path": _path(booked),
           "book_dearer": sum(b["dearer"] for b in booked) / len(booked) if booked else None}
    rep["verdict"] = verdict(rep)
    out = config.DB_PATH.parent / "lag_report.json"
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(rep, indent=1))
    os.replace(tmp, out)
    return rep


def _c(v) -> str:
    return "–" if v is None else f"{v * 100:+.1f}¢"


def show(r: dict) -> str:
    day = lambda t: time.strftime("%b %d", time.gmtime(t)) if t else "–"  # noqa: E731
    s, h, b = r["score"], r["held"], r["book"]
    return "\n".join([
        f"{r['coin'].upper()} · is Kalshi slow? {r['rounds']:,} recorded rounds, {day(r['first'])} to {day(r['last'])}",
        "  Kalshi's move toward the jump: " + ", ".join(f"{p['secs']}s {_c(p['moved'])}" for p in r["path"]),
        f"  Buy the next reading, score 30s later: {s['n']:,} jumps, {_c(s['avg'])} each after the fee "
        f"(range {_c(s['low'])} to {_c(s['high'])})",
        f"  Same buys held to the end: {_c(h['avg'])} each (range {_c(h['low'])} to {_c(h['high'])})",
        "  Cross-check on the real order book: " + ", ".join(f"{p['secs']}s {_c(p['moved'])}" for p in r["book_path"]),
        f"    {b['n']:,} jumps, {_c(b['avg'])} each after the fee (range {_c(b['low'])} to {_c(b['high'])}); "
        f"the real price to buy was {_c(r['book_dearer'])} vs the bot's",
        "  " + r["verdict"]])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--coins", default="btc", help="comma list (default btc)")
    a = ap.parse_args()
    for c in [x.strip().lower() for x in a.coins.split(",") if x.strip()]:
        try:
            print(show(run(c)))
        except sqlite3.Error as e:
            print(f"{c.upper()} · no recordings to test here ({e})")


if __name__ == "__main__":
    main()
