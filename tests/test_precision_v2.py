from collections import defaultdict
import unittest

from s33k3r import precision_v2 as v
from s33k3r.precision_prints import same_side


class PrecisionTests(unittest.TestCase):
    row = dict(ask=.70, bid=.69, p=.92, move=.003, confirm=.002,
               flow=(.1, .1), one=2, five=4, left=420)

    def test_cost(self):
        self.assertEqual(v.cost(.5, 10), 5.18)
        self.assertAlmostEqual(v.cost(.5, 10, .0001), 5.175)
        self.assertAlmostEqual(v.cost(.055, 1), .06)

    def test_pressure_uses_completed_bars(self):
        flow = {0: (100, 60), 60: (10, 0), 120: (5000, 0)}
        self.assertAlmostEqual(v.imbalance(flow, 120, 2), 120/110-1)
        self.assertIsNone(v.imbalance(flow, 120, 3))
        self.assertIsNone(v.imbalance({0: (0, 0)}, 60, 1))

    def test_first_signal_and_late(self):
        rows = [dict(self.row, left=i) for i in (720, 480, 420, 300, 120)]
        calls = list(v.signals(rows, defaultdict(list), 10))
        self.assertEqual(len(calls), len(v.FILTERS))
        self.assertIn(("Late", "YES", 420), calls)
        self.assertIn((v.BASE, "YES", 720), calls)

    def test_flow_abstains_without_data(self):
        self.assertFalse(v.allowed("Flow", dict(self.row, flow=(None, .1)), "YES"))
        self.assertTrue(v.allowed("Flow", dict(self.row, flow=(-.1, -.1)), "NO"))

    def test_no_entry_price_and_outcome_isolation(self):
        close = 7200
        bars = {i: dict(c=50000+i/60) for i in range(2700, close, 60)}
        book = {"KXBTC15M-X": {420: (.30, .31), 360: (.20, .21)}}
        w = dict(close_ts=close, ticker="KXBTC15M-X", strike=51000, result="yes")
        def run():
            return v.simulate([w], bars, book, {}, 0, 7200, 10)[0]["Late"][0]
        for t in bars:
            bars[t]["c"] = 50000-t/60
        first = run()
        self.assertAlmostEqual(first[2], .70)
        self.assertAlmostEqual(first[3], .80)
        w["result"] = "no"
        bars[close-420]["c"] = 1
        self.assertEqual(run()[2:], first[2:])
        self.assertNotEqual(run()[1], first[1])

    def test_delay_and_drawdown(self):
        trades = [(0, False, .6, None, "YES", 120, "x", 0),
                  (1, True, .7, .8, "NO", 120, "y", 0)]
        s, daily = v.stats(trades, 2, 10)
        self.assertAlmostEqual(s["drawdown"], v.cost(.61, 10))
        self.assertAlmostEqual(sum(daily), s["net"])
        self.assertEqual(v.stats(trades, 2, 10, delay=True)[0]["skipped"], 1)

    def test_selection(self):
        results = {name: dict(n=49, two=100, net=500) for name in v.FILTERS}
        self.assertIsNone(v.select(results))
        results["Late"]["n"] = 50
        self.assertEqual(v.select(results), "Late")

    def test_print_filters_and_partial_volume(self):
        def row(t, price, **kw):
            return dict(dict(ticker="a", created_time=f"1970-01-01T00:00:{t:02}Z",
                        count_fp="6", taker_outcome_side="yes", yes_price_dollars=price), **kw)
        rows = [row(0,.01), row(2,.6), row(1,.5), row(1,.01,taker_outcome_side="no"),
                row(1,.01,is_block_trade=True), row(11,.02)]
        self.assertAlmostEqual(same_side(rows, "a", 0, "YES", 10), .54)
        self.assertIsNone(same_side(rows, "a", 0, "YES", 13))
