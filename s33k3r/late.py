"""Is Kalshi's price wrong in the last 30 seconds? Rounds settle on a 60-second average, so half the answer is already in.

    python -m s33k3r.late                 # download what's missing, then the answer (BTC)
    python -m s33k3r.late --no-download   # only the answer, from what's already saved

Needs your Kalshi key (the past values of the settlement index are only given to key holders), so run it on the laptop.

The rule was fixed on Dec 28, 2026, BEFORE seeing any result. One setting, one test. Don't try 20 or 45 seconds after:
  * rounds from Sep 1 to Dec 28, 2026 (UTC). Later rounds are kept for the repeat
  * at 30 seconds left, our chance = the bot's own formula, fed with the real index: its average so far in the final
    minute and its newest value. The newest index value used is 1 second old, as it would be live
  * first check: over all rounds, is that chance more accurate than Kalshi's price at the same moment? If not, stop
  * buy a side if our chance beats price + fee by 3¢. The price is the first real trade by a buyer of that side at least
    3 seconds later (within 10 seconds). If that trade is already too expensive, there is no call
  * held to the end, one call per round at most
  * PASS: 500+ calls, the whole 95% range above zero, and both halves of the rounds positive
  * more than 8¢ each is treated as a bug, not a win
A pass means "repeat it live, without money, on new rounds". It never means "trade".

The data is checked first: our own average of the index must give the same winner as Kalshi in 99% of rounds.
Changes nothing in the bot: it only adds its own tables (late_*) and writes data/late_report.json.
"""
from __future__ import annotations

import argparse
import asyncio
import calendar
import json
import math
import os
import time

import httpx

from . import blend, config, history
from .feeds import parse_trade
from .kalshi_auth import KalshiAuth
from .model import fair_prob_yes, sigma_from_closes, taker_fee_per_contract

SINCE = calendar.timegm((2026, 9, 1, 0, 0, 0))
UNTIL = calendar.timegm((2026, 12, 29, 0, 0, 0))
LEFT, INDEX_AGE, DELAY, BUY_WITHIN = 30, 1, 3, 10
MIN_EDGE = 0.03
QUOTE_AGE = 10                             # Kalshi's price: the last trades on each side, at most this old
MIN_ROUNDS, MIN_CALLS = 2_000, 500
MATCH, TOO_GOOD = 0.99, 0.08
SHOW_DELAYS = (0, 3, 6, 9)                 # only DELAY counts; the others show whether speed is what matters

SCHEMA = """
CREATE TABLE IF NOT EXISTS late_index (s INTEGER PRIMARY KEY, value REAL);      -- newest index value at each second
CREATE TABLE IF NOT EXISTS late_hours (h INTEGER PRIMARY KEY, n INTEGER);
CREATE TABLE IF NOT EXISTS late_trades (                                        -- first and last trade per second and side
    ticker TEXT, side TEXT, s INTEGER, first REAL, last REAL, PRIMARY KEY (ticker, side, s)
);
"""


# ----------------------------------------------------------------- download
def index_points(j) -> list[tuple[float, float]]:
    """Every {"time": ms, "value": "…"} in the reply, however deep it sits, oldest first."""
    out, todo = [], [j]
    while todo:
        x = todo.pop()
        if isinstance(x, str) and x[:1] in "{[":
            try:
                x = json.loads(x)
            except ValueError:
                continue
        if isinstance(x, list):
            todo += x
        elif isinstance(x, dict):
            if "time" in x and "value" in x:
                try:
                    t, v = float(x["time"]), float(x["value"])
                except (TypeError, ValueError):
                    continue
                if v > 0:
                    out.append((t / 1000 if t > 1e11 else t, v))
            else:
                todo += x.values()
    return sorted(out)


def per_second(points: list[tuple[float, float]]) -> dict[int, float]:
    """The newest value known at each whole second. A value never counts for a second before it was published."""
    return {math.ceil(t - 0.02): v for t, v in points}


def needed(s: int) -> bool:
    """Only the last minute of each round is kept."""
    return s % 900 >= 835 or s % 900 == 0


def squeeze(trades: list[dict]) -> list[tuple]:
    """First and last price paid per second and side, in dollars for the side the buyer took."""
    out: dict[tuple, list] = {}
    for t in sorted(trades, key=lambda t: t["ts"]):
        side = "YES" if t["side"] == "yes" else "NO"
        px = round(t["yes_price"] if side == "YES" else 1 - t["yes_price"], 4)
        k = (side, int(t["ts"]))
        out[k] = [out[k][0], px] if k in out else [px, px]
    return [(side, s, a, b) for (side, s), (a, b) in out.items()]


async def _index_hours(db, auth, http, hours: list[int]) -> str:
    """One request per hour, two a second. Returns "" or why it stopped."""
    url = f"{config.KALSHI_API}/cfbenchmarks/history/values"
    empty = 0
    for i, h in enumerate(hours, 1):
        params = {"id": config.SYMBOLS["cf_index"], "timespan": "HOUR",
                  "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(h))}
        r, began = None, time.monotonic()
        for attempt in range(6):
            try:
                r = await http.get(url, params=params, headers=auth.headers("GET", url))
            except httpx.TransportError:
                r = None
            if r is not None and r.status_code != 429 and r.status_code < 500:
                break
            await asyncio.sleep(min(2 ** attempt, 20))
        if r is None or r.status_code == 429 or r.status_code >= 500:
            return "Kalshi stopped answering for the index. Run it again later: it continues where it left off."
        if r.status_code in (401, 403):
            return f"Kalshi won't give this key the index's past values ({r.status_code}). Only what the bot recorded itself is used."
        pts = per_second(index_points(r.json())) if r.status_code < 400 else {}
        if pts:
            db.executemany("INSERT OR REPLACE INTO late_index VALUES (?,?)", [(s, v) for s, v in pts.items() if needed(s)])
            db.execute("INSERT OR REPLACE INTO late_hours VALUES (?,?)", [h, len(pts)])
            db.commit()
        empty = 0 if pts else empty + 1
        if empty >= 10:
            return f"No index values for 10 hours in a row (last answer: {r.status_code} {r.text[:120]!r})."
        if i % 20 == 0 or i == len(hours):
            history.progress("index hours", i, len(hours))
        await asyncio.sleep(max(0.0, 0.5 - (time.monotonic() - began)))
    return ""


async def _round_trades(c: history.Client, w: dict, archived: bool) -> list[tuple]:
    t = int(w["close_ts"]) - LEFT
    paths = ["/historical/trades", "/markets/trades"]
    for path in paths if archived else paths[::-1]:
        got, cursor = [], None
        for _ in range(20):
            p = {"ticker": w["ticker"], "limit": 1000, "min_ts": t - QUOTE_AGE - 1, "max_ts": t + BUY_WITHIN + 1}
            if cursor:
                p["cursor"] = cursor
            j = await c.get(f"{config.KALSHI_API}{path}", p, ok404=True) or {}
            got += [d for d in map(parse_trade, j.get("trades") or []) if d and t - QUOTE_AGE <= d["ts"] < t + BUY_WITHIN + 1]
            cursor = j.get("cursor")
            if not cursor or not j.get("trades"):
                break
        if got:
            return squeeze(got)
    return []


async def _trades(db, c: history.Client, todo: list[dict]) -> None:
    cutoff = await history.fetch_cutoff(c)
    for i in range(0, len(todo), 5):                       # five rounds a second, so the live bot keeps its share
        began, batch = time.monotonic(), todo[i:i + 5]
        res = await asyncio.gather(*(_round_trades(c, w, bool(cutoff and w["close_ts"] < cutoff)) for w in batch),
                                   return_exceptions=True)
        for w, rows in zip(batch, res):
            if not isinstance(rows, BaseException):
                db.executemany("INSERT OR REPLACE INTO late_trades VALUES (?,?,?,?,?)", [(w["ticker"], *r) for r in rows])
        db.commit()
        history.progress("rounds with trades", min(i + 5, len(todo)), len(todo))
        await asyncio.sleep(max(0.0, 1 - (time.monotonic() - began)))


def windows(db) -> list[dict]:
    return [dict(r) for r in db.execute(
        "SELECT ticker, open_ts, close_ts, strike, result FROM hist_windows WHERE close_ts > ? AND close_ts <= ? "
        "AND result IN ('yes','no') ORDER BY close_ts", [SINCE, UNTIL])]


async def download(db, auth, transport=None, now: float | None = None) -> str:
    """Fill the gaps. Safe to stop and run again."""
    now = now or time.time()
    end, have = min(now, UNTIL), [w["close_ts"] for w in windows(db)]
    if not have or have[0] > SINCE + 86400:
        await history.run((now - SINCE) / 86400, quotes=False, transport=transport, now=now)
    elif have[-1] < end - 3600:
        await history.run((now - have[-1]) / 86400 + .1, quotes=False, transport=transport, now=now)
    ws = windows(db)
    done = {r[0] for r in db.execute("SELECT DISTINCT ticker FROM late_trades")}
    got = {r[0] for r in db.execute("SELECT h FROM late_hours")}
    index = _index(db)
    hours = sorted({int((w["close_ts"] - 1) // 3600 * 3600) for w in ws
                    if settled_value(index, int(round(w["close_ts"]))) is None} - got)
    todo = [w for w in ws if w["ticker"] not in done]
    print(f"Still to download: trades for {len(todo):,} rounds and {len(hours):,} hours of the index "
          f"(about {max(len(todo) / 5, len(hours) / 2) / 60:.0f} minutes or more). You can stop and run it again.")
    c = history.Client(transport)
    http = httpx.AsyncClient(timeout=30.0, transport=transport, headers={"User-Agent": "s33k3r/1.0 (late)"})
    try:
        index = (_index_hours(db, auth, http, hours) if auth else
                 asyncio.sleep(0, "No Kalshi key found, so only index values the bot recorded itself are used."))
        why, _ = await asyncio.gather(index, _trades(db, c, todo))
        return why
    finally:
        await c.close()
        await http.aclose()


# --------------------------------------------------------------------- test
def _index(db) -> dict[int, float]:
    out: dict[int, float] = {}
    try:                                                    # what the bot recorded itself, where the download has nothing
        out = {s: v for s, v in per_second([(r[0], r[1]) for r in db.execute(
            "SELECT ts, value FROM index_values WHERE ts > ? AND ts <= ? ORDER BY ts", [SINCE, UNTIL + 1])]).items() if needed(s)}
    except Exception:  # noqa: BLE001  (never recorded on this computer)
        pass
    out.update({r[0]: r[1] for r in db.execute("SELECT s, value FROM late_index")})
    return out


def settled_value(index: dict[int, float], close: int) -> float | None:
    """The average Kalshi settles on: one value a second over the last minute."""
    xs = [index[s] for s in range(close - 59, close + 1) if s in index]
    return round(sum(xs) / len(xs), 2) if len(xs) >= 57 else None


def our_chance(index: dict[int, float], strike: float, sigma: float, close: int) -> float | None:
    """The bot's chance of UP with LEFT seconds to go, from what was known then and nothing later."""
    known = close - LEFT - INDEX_AGE
    xs = [index[s] for s in range(close - 59, known + 1) if s in index]
    if len(xs) < 0.9 * (known - close + 60) or known not in index:
        return None
    return fair_prob_yes(index[known], strike, sigma, LEFT, sum(xs) / len(xs))


def kalshi_chance(trades: dict[str, dict[int, tuple]], t: int) -> float | None:
    """Kalshi's price at second `t`: the middle of the last trade on each side, or the only one there is."""
    def last(side):
        s = max((s for s in trades.get(side, {}) if t - QUOTE_AGE <= s < t), default=None)
        return None if s is None else trades[side][s][1]
    up, down = last("YES"), last("NO")
    seen = [x for x in (up, None if down is None else 1 - down) if x is not None]
    return sum(seen) / len(seen) if seen else None


def buy(trades: dict[str, dict[int, tuple]], p: float, t: int, delay: int = DELAY) -> dict | None:
    """The call, if any: the first real trade on a side after the delay, if it still leaves MIN_EDGE after the fee."""
    best = None
    for side, chance in (("YES", p), ("NO", 1 - p)):
        s = min((s for s in trades.get(side, {}) if t + delay <= s <= t + BUY_WITHIN), default=None)
        if s is None:
            continue
        px = trades[side][s][0]
        if not 0 < px < 1:
            continue
        fee = taker_fee_per_contract(px, config.FEE_CONTRACTS, config.FEE_RATE)
        e = chance - px - fee
        if e >= MIN_EDGE - 1e-9 and (best is None or e > best["edge"]):
            best = {"side": side, "price": px, "fee": fee, "edge": e, "wait": s - t}
    return best


def rows(db) -> tuple[list[dict], dict]:
    """One row per usable round, and why the others were left out."""
    index = _index(db)
    btc = {r[0]: r[1] for r in db.execute("SELECT t, c FROM btc_1m WHERE t >= ?", [SINCE - 7200])}
    tape: dict[str, dict] = {}
    for tk, side, s, a, b in db.execute("SELECT ticker, side, s, first, last FROM late_trades"):
        tape.setdefault(tk, {}).setdefault(side, {})[s] = (a, b)
    out, skip = [], {"no start price": 0, "no index values": 0, "no trades": 0, "no price history": 0}
    for w in windows(db):
        close, tr = int(round(w["close_ts"])), tape.get(w["ticker"])
        strike = w["strike"] or settled_value(index, close - 900)      # a round starts where the one before it settled
        if not strike:
            skip["no start price"] += 1
            continue
        settled = settled_value(index, close)
        if settled is None:
            skip["no index values"] += 1
            continue
        closes = [btc[t] for t in range(close - 120 - 3600, close - 119, 60) if t in btc]   # finished minutes only
        if len(closes) < 30:
            skip["no price history"] += 1
            continue
        t = close - LEFT
        k = kalshi_chance(tr, t) if tr else None
        p = our_chance(index, strike, max(sigma_from_closes(closes) or 0, config.SIGMA_FLOOR), close)
        if k is None or p is None:
            skip["no trades" if k is None else "no index values"] += 1
            continue
        up = 1 if w["result"] == "yes" else 0
        r = {"ticker": w["ticker"], "close_ts": close, "up": up, "p": p, "kalshi": k,
             "match": (settled >= strike) == bool(up), "calls": {}}
        for d in SHOW_DELAYS:
            c = buy(tr, p, t, d)
            if c:
                r["calls"][d] = {**c, "pnl": (up if c["side"] == "YES" else 1 - up) - c["price"] - c["fee"]}
        out.append(r)
    return out, skip


def _score(xs: list[float]) -> dict:
    lo, hi = blend._ci(xs)
    return {"n": len(xs), "avg": blend._mean(xs), "low": lo, "high": hi}


def judge(rs: list[dict]) -> dict:
    diff = [(r["p"] - r["up"]) ** 2 - (r["kalshi"] - r["up"]) ** 2 for r in rs]     # below zero = we are more accurate
    calls = [{"t": r["close_ts"], **r["calls"][DELAY]} for r in rs if DELAY in r["calls"]]
    middle = rs[len(rs) // 2]["close_ts"] if rs else 0          # half the rounds before it, half after
    out = {"rounds": len(rs), "first": rs[0]["close_ts"] if rs else None, "last": rs[-1]["close_ts"] if rs else None,
           "match": blend._mean([1.0 if r["match"] else 0.0 for r in rs]),
           "ours": blend._mean([(r["p"] - r["up"]) ** 2 for r in rs]),
           "kalshi": blend._mean([(r["kalshi"] - r["up"]) ** 2 for r in rs]), "accuracy": _score(diff),
           "calls": _score([c["pnl"] for c in calls]), "won": blend._mean([1.0 if c["pnl"] > 0 else 0.0 for c in calls]),
           "price": blend._mean([c["price"] for c in calls]), "hoped": blend._mean([c["edge"] for c in calls]),
           "halves": [_score([c["pnl"] for c in calls if (c["t"] >= middle) == h]) for h in (False, True)],
           "delays": {str(d): _score([r["calls"][d]["pnl"] for r in rs if d in r["calls"]]) for d in SHOW_DELAYS}}
    out["verdict"] = verdict(out)
    return out


def verdict(r: dict) -> str:
    c = r["calls"]
    if r["rounds"] < MIN_ROUNDS:
        return f"NOT ENOUGH: {r['rounds']:,} usable rounds, needs {MIN_ROUNDS:,}."
    if r["match"] < MATCH:
        return (f"DATA PROBLEM: our index average picks Kalshi's winner in only {r['match']:.1%} of rounds (needs {MATCH:.0%}). "
                "Nothing below can be trusted until that's fixed.")
    if r["accuracy"]["avg"] >= 0:
        return "NO: at 30 seconds left Kalshi's price is already at least as accurate as the settlement math. Drop it, don't retune it."
    if c["n"] < MIN_CALLS:
        return f"NO: it only finds {c['n']} calls in the whole period (needs {MIN_CALLS}). Too rare to use. Don't lower the 3¢."
    if c["avg"] > TOO_GOOD:
        return "TOO GOOD TO BE TRUE: more than 8¢ each in a market this sharp is almost surely a bug or a clock problem. Find it first."
    if c["low"] > 0 and all(h["n"] and h["avg"] > 0 for h in r["halves"]):
        return "PASSED. Not a reason to trade: next, repeat it live without money on rounds after Dec 28."
    return "NO: the calls don't clearly make money after fees. Drop it, don't retune it."


def run(coin: str = "btc", fetch: bool = True, transport=None, now: float | None = None) -> dict:
    config.use_coin(coin)
    db = history.connect()
    db.executescript(SCHEMA)
    note = ""
    if fetch:
        try:
            auth = KalshiAuth.from_env()
        except Exception as e:  # noqa: BLE001
            auth, note = None, f"Your Kalshi key couldn't be read ({type(e).__name__})."
        note = asyncio.run(download(db, auth, transport, now)) or note
    rs, skip = rows(db)
    db.close()
    rep = {"coin": coin, "when": time.time(), "note": note, "skipped": skip, **judge(rs)}
    out = config.DB_PATH.parent / "late_report.json"
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(rep, indent=1))
    os.replace(tmp, out)
    return rep


def show(r: dict) -> str:
    c = lambda v: "–" if v is None else f"{v * 100:+.1f}¢"  # noqa: E731
    s = lambda b: f"{b['n']:>6,} calls  {c(b['avg']):>7}  (95% range {c(b['low'])} to {c(b['high'])})"  # noqa: E731
    day = lambda t: time.strftime("%b %d", time.gmtime(t)) if t else "–"  # noqa: E731
    lines = [f"\n{r['coin'].upper()} · the last {LEFT} seconds · {r['rounds']:,} rounds, {day(r['first'])} to {day(r['last'])}"]
    if r["note"]:
        lines.append(f"  Note: {r['note']}")
    left_out = ", ".join(f"{n:,} {k}" for k, n in r["skipped"].items() if n)
    if left_out:
        lines.append(f"  Left out: {left_out}")
    if r["rounds"]:
        a = r["accuracy"]
        rng = "" if a["low"] is None else f" (range {a['low'] * 1e4:+.1f} to {a['high'] * 1e4:+.1f})"
        lines += [f"  Data check: our index average picks Kalshi's winner in {r['match']:.2%} of rounds",
                  f"  Accuracy (error, lower is better): ours {r['ours']:.4f}, Kalshi {r['kalshi']:.4f}",
                  f"    difference in points, below 0 = ours is better: {a['avg'] * 1e4:+.1f}{rng}",
                  f"  Buying {DELAY}+ seconds later:  {s(r['calls'])}"]
        if r["calls"]["n"]:
            lines += [f"    won {r['won']:.0%} at an average price of {r['price'] * 100:.0f}¢, hoped for {c(r['hoped'])} each",
                      f"    first half   {s(r['halves'][0])}", f"    second half  {s(r['halves'][1])}",
                      "  Only to look at, not to pick from. Seconds waited before buying (a gain that's gone by 9 s is a race, or a clock problem):"]
            lines += [f"    {d:>2} s         {s(b)}" for d, b in r["delays"].items()]
    return "\n".join(lines + ["  " + r["verdict"], ""])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--coin", default="btc", choices=list(config.COINS))
    ap.add_argument("--no-download", action="store_true", help="use only what's already saved")
    a = ap.parse_args()
    print(show(run(a.coin, not a.no_download)))


if __name__ == "__main__":
    main()
