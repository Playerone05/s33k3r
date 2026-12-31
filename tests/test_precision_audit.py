import unittest
from unittest.mock import patch

from s33k3r import precision_audit as a
from s33k3r.precision_v3 import choices


class AuditTests(unittest.TestCase):
    def test_screen_preserves_entries_for_both_sides(self):
        for sign in (1, -1):
            q = (.87, .88) if sign == 1 else (.12, .13)
            p = .95 if sign == 1 else .05
            r = dict(p=p, stress=p, anchor=p, move=.003*sign, last=.0003*sign,
                     confirm=.001*sign, left=420, ratio=1, jump=0, z=1.5)
            for size in (1, 10):
                self.assertTrue(choices(r, *q, size)[2]['Favorite'])
            with patch.object(a, 'features', return_value=r):
                self.assertEqual(a.eligible({}, {}), (True, True))

    def test_no_candles(self):
        with patch.object(a, 'features', return_value=None):
            self.assertEqual(a.eligible({}, {}), (False, False))

    def test_weak_probability_or_opposite_move(self):
        row = dict(p=.85, stress=.96, anchor=.99, move=.004, confirm=.002)
        for r in (row, dict(row, p=.99, confirm=-.001)):
            with patch.object(a, 'features', return_value=r):
                self.assertEqual(a.eligible({}, {}), (True, False))
