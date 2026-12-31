"""Build or resume a separate KXBTC15M research database with public endpoints."""
import argparse
import asyncio
from contextlib import closing
from pathlib import Path
import time

from . import history, config
from .precision_validate import MONTHS, epoch, DAY


async def download(path):
    if config.SERIES != "KXBTC15M" or config.COIN != "btc":
        raise ValueError("Use BTC defaults")
    if path.resolve() == config.DB_PATH.resolve():
        raise ValueError("Choose a separate archive database")
    c = history.Client(concurrency=5)
    try:
        with closing(history.connect(path)) as db:
            raw = await history._page_markets(c, '/historical/markets',
                                              dict(series_ticker=config.SERIES), 0)
            markets = [history.market_view(m) for m in raw]
            for month in MONTHS:
                start = epoch(month, 8)
                end = start + 7*DAY
                rows = [(w['ticker'], w['open_ts'], w['close_ts'], w['floor_strike'], w['result'])
                        for w in markets if w['result'] in ('yes','no') and w['floor_strike']
                        and start < w['close_ts'] <= end]
                db.executemany('''INSERT OR IGNORE INTO hist_windows
                    (ticker,open_ts,close_ts,strike,result) VALUES (?,?,?,?,?)''', rows)
                db.commit()
                have = {r[0] for r in db.execute("SELECT t FROM btc_1m WHERE t BETWEEN ? AND ?",
                                                  (start-DAY, end))}
                bars = await history.fetch_btc(c, start-DAY, end, have)
                db.executemany("INSERT OR REPLACE INTO btc_1m VALUES (?,?,?,?,?,?)", bars)
                db.commit()
                queue = asyncio.Queue()
                for w in db.execute('''SELECT * FROM hist_windows
                        WHERE quotes_done=0 AND close_ts>? AND close_ts<=? ORDER BY close_ts''',
                                    (start, end)):
                    queue.put_nowait(dict(w))
                print(month, len(rows), "settlements,", queue.qsize(), "quotes to fetch", flush=True)
                lock = asyncio.Lock()
                last = 0.

                async def worker():
                    nonlocal last
                    while not queue.empty():
                        w = queue.get_nowait()
                        async with lock:
                            await asyncio.sleep(max(0., last+.35-time.monotonic()))
                            last = time.monotonic()
                        candles = await history.fetch_quotes(c, w, float('inf'))
                        if candles:
                            db.executemany('INSERT OR REPLACE INTO hist_quotes VALUES (?,?,?,?,?,?)', candles)
                            db.execute('UPDATE hist_windows SET quotes_done=1 WHERE ticker=?', (w['ticker'],))
                            db.commit()

                tasks = [asyncio.create_task(worker()) for _ in range(5)]
                try:
                    await asyncio.gather(*tasks)
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        await c.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True)
    asyncio.run(download(parser.parse_args().archive))
