import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch, AsyncMock

from s33k3r import precision_archive as archive


class ArchiveTests(unittest.IsolatedAsyncioTestCase):
    async def test_refuse_live_path(self):
        with self.assertRaises(ValueError):
            await archive.download(archive.config.DB_PATH)

    async def test_resume(self):
        t = archive.epoch(5, 8)
        ticker = "KXBTC15M-TEST"
        w = dict(ticker=ticker, open_ts=t, close_ts=t+900, floor_strike=60000, result='yes')
        c = AsyncMock()
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(archive.history, 'Client', return_value=c), \
                patch.object(archive.history, '_page_markets', return_value=[w]), \
                patch.object(archive.history, 'market_view', side_effect=lambda x:x), \
                patch.object(archive.history, 'fetch_btc', return_value=[]), \
                patch.object(archive, 'MONTHS', (5,)), \
                patch.object(archive.history, 'fetch_quotes',
                             return_value=[(ticker, 300, .5, .51, .5, 20)]) as fetch:
            path = Path(folder)/'study.db'
            for _ in range(2):
                await archive.download(path)
            self.assertEqual(fetch.await_count, 1)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute('select count(*) from hist_quotes').fetchone()[0], 1)
