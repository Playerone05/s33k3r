"""Public trade diagnostics for the later test. Prints cannot establish executable depth."""
import argparse
import asyncio
import json
from datetime import datetime
from pathlib import Path

from . import config, history, replay
from .precision_v2 import DAY, cost, date, pressure, simulate


def same_side(rows, ticker, when, side, size):
    qty = total = 0.
    for r in sorted(rows, key=lambda x: datetime.fromisoformat(x["created_time"].replace("Z", "+00:00"))):
        t = datetime.fromisoformat(r["created_time"].replace("Z", "+00:00")).timestamp()
        if r["ticker"] != ticker or not when+1 <= t < when+11 or r.get("is_block_trade"):
            continue
        if (r.get("taker_outcome_side") or r.get("taker_side")) != side.lower():
            continue
        price = float(r[side.lower()+"_price_dollars"])
        amount = min(float(r["count_fp"]), size-qty)
        if not 0 < price < 1 or amount <= 0:
            continue
        total += price*amount
        qty += amount
        if qty >= size-1e-8:
            return total/qty
    return None


async def audit(trades, size=10):
    client = history.Client(concurrency=3)
    try:
        cutoff = history._ts((await client.get(config.KALSHI_API + "/historical/cutoff"))["trades_created_ts"])
    except Exception:
        await client.close()
        raise
    async def check(row):
        day, win, ask, later, side, left, ticker, when = row
        endpoint = "/historical/trades" if cutoff and when < cutoff else "/markets/trades"
        params = dict(ticker=ticker, min_ts=when, max_ts=when+12, limit=1000)
        rows = []
        for _ in range(10):
            response = await client.get(config.KALSHI_API + endpoint, params)
            rows.extend(response["trades"])
            if not response.get("cursor"):
                break
            params["cursor"] = response["cursor"]
        else:
            raise ValueError("Incomplete public trade history")
        price = same_side(rows, ticker, when, side, size)
        return dict(ticker=ticker, decision=when, side=side, ask=round(ask, 5), win=win,
                    vwap=price, net=None if price is None else round(size*win-cost(price, size), 2))
    try:
        return await asyncio.gather(*(check(t) for t in trades))
    finally:
        await client.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", type=Path, default=config.DB_PATH)
    ap.add_argument("--flow", type=Path, required=True)
    ap.add_argument("--end", type=date.fromisoformat, required=True)
    args = ap.parse_args()
    end = (args.end-date(1970, 1, 1)).days*DAY
    start, _, windows, bars, quotes = replay.load(args.db, 14, end)
    data = pressure(args.flow, start, end)
    trades, _ = simulate(windows, bars, quotes, data, start, end, 10)
    print(json.dumps(asyncio.run(audit(trades["Late"])), indent=2))
