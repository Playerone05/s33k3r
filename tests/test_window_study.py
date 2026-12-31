import sqlite3
import tempfile
import unittest
from pathlib import Path

from s33k3r.window_study import assess, observe, study


class StudyTests(unittest.TestCase):
    up = dict(mid=.69, bid=.68, ask=.70, move=.01, confirm=.002, p=.94)

    def test_wait(self):
        for changes, reason in [
            (dict(p=.74), "edge"), (dict(confirm=-.002), "target or momentum"),
            (dict(move=-.01), "target or momentum"), (dict(bid=.65, mid=.675), "spread"),
            (dict(bid=.85, ask=.87, mid=.86), "price"),
            (dict(bid=.49, ask=.51, mid=.50), "unclear"),
        ]:
            d = assess(dict(self.up, **changes))
            self.assertIsNone(d["call"])
            self.assertEqual(d["reason"], reason)

    def test_grades(self):
        for p, grade in [(.94, "A"), (.87, "B"), (.83, "C")]:
            self.assertEqual(assess(dict(self.up, p=p))["grade"], grade)

    def test_no_uses_bid(self):
        d = assess(dict(mid=.31, bid=.30, ask=.32, move=-.01, confirm=-.002, p=.06))
        self.assertEqual(d["call"], "no")
        self.assertAlmostEqual(d["cost"], .73)

    def test_no_future_or_gaps(self):
        w = dict(close_ts=7200, strike=49000)
        bars = {t: dict(c=50000+t/60) for t in range(2940, 6600, 60)}
        def read():
            return observe(w, 600, (.68, .70), bars)
        d = read()
        self.assertEqual(d["call"], "yes")
        bars[6600] = dict(c=1)
        self.assertEqual(read(), d)
        del bars[6480]
        self.assertIsNone(read())

    def test_read_only_one_entry_two_reads(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "sample.db"
            db = sqlite3.connect(path)
            db.executescript("""
                CREATE TABLE hist_windows(ticker, close_ts, strike, result);
                INSERT INTO hist_windows VALUES ('KXBTC15M-X',7200,49000,'no');
                CREATE TABLE hist_quotes(ticker, secs_left, yes_bid, yes_ask);
                INSERT INTO hist_quotes VALUES ('KXBTC15M-X',600,.68,.70),('KXBTC15M-X',300,.59,.60);
                CREATE TABLE btc_1m(t, c);
            """)
            db.executemany("INSERT INTO btc_1m VALUES (?,?)",
                           [(t, 50000+t/60) for t in range(2940, 6900, 60)])
            db.commit()
            db.close()
            before = path.read_bytes()
            result = study(path)
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(result["counts"]["call"], 1)
            self.assertEqual(result["paper_by_grade_and_seconds"]["all"]["net_usd"], -.73)
            self.assertEqual(len(result["direction_by_seconds"]), 2)
