import sqlite3
import unittest
from s33k3r.precision_v4 import depth, filters, saved_depth, select, summary


class BookTests(unittest.TestCase):
    book = {'yes': [[.8, 2]], 'no': [[.10, 4], [.09, 6]]}

    def test_average_across_levels(self):
        self.assertAlmostEqual(depth(self.book, 'YES', 10, .91, 1), .906)
        self.assertAlmostEqual(depth(self.book, 'NO', 2, .2, 1), .2)

    def test_never_count_partial_or_stale(self):
        for size,limit,age in [(10,.9,1),(11,.91,1),(1,.91,6),(1,.91,-1)]:
            self.assertIsNone(depth(self.book, 'YES', size, limit, age))

    def test_ticker_isolation_and_no_future(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE orderbook(ticker, ts, yes, no);
            INSERT INTO orderbook VALUES ('x', 99, '[]', '[[0.10,5]]'),
            ('x', 101, '[]', '[[0.30,100]]'), ('y', 100, '[]', '[[0.50,100]]');
        """)
        self.assertEqual(saved_depth(db, 'x', 100, 'YES', 5, .91), .90)
        self.assertIsNone(saved_depth(db, 'x', 100, 'YES', 10, .91))
        self.assertIsNone(saved_depth(db, 'x', 107, 'YES', 1, .91))


class RuleTests(unittest.TestCase):
    f = dict(confirm=.003, last=-.001, ratio=1.25, jump=1.5)

    def test_thresholds(self):
        self.assertTrue(all(filters(self.f, 'YES', .92, .01).values()))
        for k in ['ratio', 'jump']:
            flags = filters(dict(self.f, **{k:1.51}), 'YES', .93, .02)
            self.assertTrue(flags['Favorite'])
            for rule in ('Spike', 'Spread', 'Ceiling', 'Combined'):
                self.assertFalse(flags[rule])

    def test_symmetry(self):
        self.assertFalse(filters(dict(self.f,last=-.002),'YES',.9,.01)['Reversal'])
        self.assertFalse(filters(dict(self.f,last=.002,confirm=-.003),'NO',.9,.01)['Reversal'])

    def test_delay_missing(self):
        v = summary([dict(win=False,ask=.9,delayed=None)],10)
        self.assertEqual(v['skipped'],1)
        self.assertAlmostEqual(v['drawdown'], -v['net'])
        self.assertLess(v['two'], v['net'])

    def test_selection_guards(self):
        x = {1:{'a':dict(net=-.01)},10:{'a':dict(n=100,two=2.)}}
        self.assertIsNone(select(dict(results=x)))
        x[1]['a']['net']=1.
        self.assertEqual(select(dict(results=x)), 'a')
