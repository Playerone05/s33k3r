import unittest

import numpy as np

from s33k3r import precision_v3 as v
from s33k3r import precision_fit as fit
from s33k3r.precision_validate import check_exit, bounds


class PriceTests(unittest.TestCase):
    def setUp(self):
        self.w = dict(close_ts=7200, open_ts=6300, strike=50000)
        self.bars = {t: dict.fromkeys("ohlc", 50000+t*.05) for t in range(1800,7200,60)}

    def test_candle_boundary(self):
        r = v.features(self.w, self.bars, 420)
        self.bars[6780]['c'] = 1
        self.w['result'] = 'no'
        self.assertEqual(r, v.features(self.w, self.bars, 420))
        del self.bars[6720]
        self.assertIsNone(v.features(self.w, self.bars, 420))

    def test_price_anchor_precedes_open(self):
        r = v.features(self.w, self.bars, 420)
        self.bars[6300]['h'] = 1
        self.assertEqual(r, v.features(self.w, self.bars, 420))
        self.bars[6240]['h'] = 100000
        self.assertNotEqual(r['anchor'], v.features(self.w, self.bars, 420)['anchor'])

    def test_mirrored_prices(self):
        r = v.features(self.w, self.bars, 420)
        r.update(p=.96, anchor=.95, stress=.94)
        side, price, flags = v.choices(r, .72, .73, 10)
        self.assertEqual(side, 'YES')
        self.assertTrue(flags[v.LATE])
        for k in ('p', 'anchor', 'stress'):
            r[k] = 1-r[k]
        for k in ('move', 'confirm', 'last'):
            r[k] *= -1
        other, opposite, reverse = v.choices(r, .27, .28, 10)
        self.assertEqual(other, 'NO')
        self.assertAlmostEqual(price, opposite)
        self.assertEqual(flags, reverse)

    def test_no_entry_early(self):
        r = v.features(self.w, self.bars, 480)
        flags = v.choices(r, .72, .73, 10)[2]
        self.assertTrue(flags[v.BASE])
        self.assertFalse(flags[v.LATE])

    def test_fee_and_size(self):
        r = v.features(self.w, self.bars, 420)
        r.update(p=.746)
        self.assertTrue(v.choices(r, .69, .70, 10)[2][v.BASE])
        self.assertFalse(v.choices(r, .69, .70, 1)[2][v.BASE])


class CalibrationTests(unittest.TestCase):
    def test_no_matching_training(self):
        row = ([0.]*9, 1, 'a', 10000, 420, (.4,.5), None)
        with self.assertRaises(ValueError):
            fit.apply([row]*1000, [row], 9100)

    def test_no_later_labels(self):
        rows = [([1.]*9, 1, str(i), 8000, 420, (.69, .7), None) for i in range(500)]
        first = ([1.]*9, 1, 'test', 20000, 420, (.69,.7), None)
        a = fit.apply(rows, [first], 19100)
        b = fit.apply(rows+[first]*2000, [first], 19100)
        self.assertEqual(a, b)

    def test_balanced_neutral_features(self):
        w = fit.fit(np.zeros((50,9)), np.arange(50)%2)
        np.testing.assert_allclose(w, np.zeros(9))

    def test_block_interval(self):
        self.assertEqual(bounds([1]*6), [6,6])


class ExitTests(unittest.TestCase):
    def test_stop_uses_next_bid(self):
        trade = (0, True, .8, .7, 'YES', 300, 'x', 0)
        quotes = {'x': {300:(.3,.4), 240:(.62,.72), 180:(.99,1.)}}
        stopped = check_exit([trade], quotes, 'stop')
        self.assertEqual(stopped['exits'], 1)
        self.assertEqual(stopped['net'], -2.28)
        self.assertLess(stopped['net'], check_exit([trade], quotes, 'hold')['net'])

    def test_target_on_no(self):
        trade = (0, False, .7, None, 'NO', 180, 'x', 0)
        result = check_exit([trade], {'x': {120:(.03,.04)}}, 'target')
        self.assertEqual(result['exits'], 1)
        self.assertGreater(result['net'], 0)
