"""Download the nine extra days into a separate research database."""
import argparse
import asyncio
from contextlib import closing
from pathlib import Path

from . import config, history
from .precision_v3 import DAY, epoch


async def collect(path):
    if path.resolve() == config.DB_PATH.resolve() or config.SERIES != 'KXBTC15M':
        raise ValueError('Use BTC settings and a separate research file')
    c = history.Client()
    try:
        raw = await history._page_markets(c, '/historical/markets', dict(series_ticker='KXBTC15M'), 0)
        markets = [history.market_view(m) for m in raw]
        with closing(history.connect(path)) as db:
            for month in range(3, 12):
                start = epoch(month,4)
                end = start+DAY
                windows = [(w['ticker'],w['open_ts'],w['close_ts'],w['floor_strike'],w['result'])
                           for w in markets if w['result'] in ('yes','no') and w['floor_strike']
                           and start < w['close_ts'] <= end]
                db.executemany('''INSERT OR IGNORE INTO hist_windows
                    (ticker,open_ts,close_ts,strike,result) VALUES (?,?,?,?,?)''', windows)
                have = {r[0] for r in db.execute('SELECT t FROM btc_1m WHERE t BETWEEN ? AND ?', [start-DAY,end])}
                bars = await history.fetch_btc(c,start-DAY,end,have)
                db.executemany('INSERT OR REPLACE INTO btc_1m VALUES (?,?,?,?,?,?)', bars)
                db.commit()
                rows = db.execute('''SELECT * FROM hist_windows WHERE close_ts>? AND close_ts<=?
                        AND quotes_done=0 ORDER BY close_ts''', [start,end]).fetchall()
                for i in range(0,len(rows),4):
                    batch = rows[i:i+4]
                    candles = await asyncio.gather(*(history.fetch_quotes(c,dict(w),float('inf')) for w in batch))
                    for w, prices in zip(batch, candles):
                        if prices:
                            db.executemany('INSERT OR REPLACE INTO hist_quotes VALUES (?,?,?,?,?,?)',prices)
                            db.execute('UPDATE hist_windows SET quotes_done=1 WHERE ticker=?',[w['ticker']])
                    db.commit()
                    await asyncio.sleep(1.5)
    finally:
        await c.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db',type=Path,required=True)
    asyncio.run(collect(parser.parse_args().db))
