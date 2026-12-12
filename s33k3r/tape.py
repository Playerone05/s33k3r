"""Download Kalshi's public trade tape for downloaded windows (for the maker backtest).

    python -m s33k3r.tape --days 30            # BTC, last 30 days of downloaded windows
    python -m s33k3r.tape --coin sol --days 14

Run `python -m s33k3r.history` first: this fills in trades for windows already saved.
Safe to re-run; finished windows are skipped. Busy markets have many trades per
window, so this takes a while: start with 7–30 days.
"""
from __future__ import annotations

import argparse
import asyncio
import time

from . import config
from .feeds import _num, parse_ts
from .history import Client, connect, fetch_cutoff, progress

SCHEMA = """
CREATE TABLE IF NOT EXISTS hist_trades (
    ticker TEXT, ts REAL, yes_price REAL, count REAL,
    taker TEXT                 -- 'yes' = taker bought YES / sold NO; 'no' = bought NO / sold YES
);
CREATE INDEX IF NOT EXISTS hist_trades_ticker ON hist_trades(ticker, ts);
CREATE TABLE IF NOT EXISTS hist_tape_done (ticker TEXT PRIMARY KEY, n INTEGER);
"""


def parse_trade(t: dict) -> tuple | None:
    ts = parse_ts(t.get("created_time"))
    yp = _num(t.get("yes_price_dollars"))
    if yp is None and t.get("yes_price") is not None:
        yp = _num(t.get("yes_price")) / 100
    n = _num(t.get("count_fp") if t.get("count_fp") is not None else t.get("count"))
    side = (t.get("taker_outcome_side") or t.get("taker_side") or "").lower()
    if ts is None or yp is None or not n or side not in ("yes", "no"):
        return None
    return ts, yp, n, side


async def fetch_trades(c: Client, ticker: str, archived: bool) -> list[tuple]:
    paths = ["/historical/trades", "/markets/trades"] if archived else ["/markets/trades", "/historical/trades"]
    for path in paths:
        out, cursor = [], None
        try:
            while True:
                p = {"ticker": ticker, "limit": 1000}
                if cursor:
                    p["cursor"] = cursor
                j = await c.get(f"{config.KALSHI_API}{path}", p, ok404=True) or {}
                for t in j.get("trades") or []:
                    r = parse_trade(t)
                    if r:
                        out.append((ticker, *r))
                cursor = j.get("cursor")
                if not cursor or not j.get("trades"):
                    break
        except ValueError:
            continue
        if out:
            return out
    return []


async def run(days: float, transport=None, db_path=None, now: float | None = None) -> dict:
    now = now or time.time()
    db = connect(db_path)
    db.executescript(SCHEMA)
    c = Client(transport)
    try:
        cutoff = await fetch_cutoff(c)
        todo = [dict(r) for r in db.execute(
            """SELECT ticker, close_ts FROM hist_windows
               WHERE close_ts >= ? AND ticker NOT IN (SELECT ticker FROM hist_tape_done)
               ORDER BY close_ts DESC""", [now - days * 86400])]
        print(f"Kalshi trades for {len(todo)} {config.SERIES} windows…")
        for i in range(0, len(todo), 10):
            batch = todo[i:i + 10]
            res = await asyncio.gather(*(fetch_trades(c, w["ticker"], bool(cutoff and w["close_ts"] < cutoff))
                                         for w in batch), return_exceptions=True)
            for w, rows in zip(batch, res):
                if isinstance(rows, Exception):
                    continue
                db.execute("DELETE FROM hist_trades WHERE ticker=?", [w["ticker"]])
                db.executemany("INSERT INTO hist_trades VALUES (?,?,?,?,?)", rows)
                db.execute("INSERT OR REPLACE INTO hist_tape_done VALUES (?,?)", [w["ticker"], len(rows)])
            db.commit()
            progress("windows", min(i + 10, len(todo)), len(todo))
        n_w = db.execute("SELECT COUNT(*) FROM hist_tape_done").fetchone()[0]
        n_t = db.execute("SELECT COUNT(*) FROM hist_trades").fetchone()[0]
        print(f"Done. Trades for {n_w} windows ({n_t:,} trades). Next: python -m s33k3r.maker --coin {config.COIN}")
        return {"windows": n_w, "trades": n_t}
    finally:
        await c.close()
        db.close()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--coin", default=config.COIN, choices=list(config.COINS))
    ap.add_argument("--days", type=float, default=30)
    a = ap.parse_args()
    config.use_coin(a.coin)
    asyncio.run(run(a.days))


if __name__ == "__main__":
    main()
