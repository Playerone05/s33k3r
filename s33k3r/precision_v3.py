"""KXBTC15M research only. Date blocks, costs and candidate rules are fixed here."""
import argparse
import json
import math
from collections import Counter
from datetime import date
from pathlib import Path

import numpy as np

from . import model, replay
from .precision_v2 import DAY, stats

LATE = 'Late'
BASE = 'Strong Momentum'
CANDIDATES = ('Quiet', 'No jump', 'Anchor', 'Adaptive', 'Discount', 'Consistent', 'Reversion', 'Range')
EXTRA = ('Favorite', 'Breakout', 'Aligned', 'Pullback')
MINUTES = range(720, 119, -60)
ANCHOR = date(1970, 1, 1)


def epoch(month, day):
    return (date(2026, month, day) - ANCHOR).days * DAY


def features(w, bars, left):
    t = int(w['close_ts']) - left
    strike = w['strike']
    if not strike or not 0 < strike < math.inf:
        return None
    closes = [bars.get(i, {}).get('c') for i in range(t-3660, t, 60)]
    if not all(c and 0 < c < math.inf for c in closes):
        return None
    pre = bars[int(w['open_ts'])-60]
    proxy = sum(pre[k] for k in ('o', 'h', 'l', 'c')) / 4
    if not 0 < proxy < math.inf:
        return None
    spot = closes[-1]
    move = math.log(spot / strike)
    confirm = math.log(spot / closes[-4])
    sigma = max(model.sigma_from_closes(closes), .00003)
    recent = max(model.sigma_from_closes(closes[-16:]), .00003)
    p = model.fair_prob_yes(spot, strike, sigma, left)
    anchor = model.fair_prob_yes(spot, proxy, sigma, left)
    stress = model.fair_prob_yes(spot, strike, max(recent, sigma), left)
    last = math.log(spot / closes[-2])
    return dict(move=move, confirm=confirm, p=p, anchor=anchor, stress=stress,
                ratio=recent/sigma, last=last, jump=abs(last)/(sigma*math.sqrt(60)),
                z=abs(move)/(sigma*math.sqrt(left-40)), left=left)


def choices(r, bid, ask, size):
    """Predicates use only current quotes and completed candles."""
    sign = 1 if r['move'] > 0 else -1
    side = 'YES' if sign == 1 else 'NO'
    price = ask if sign == 1 else 1-bid
    def edge(key):
        prob = r[key] if sign == 1 else 1-r[key]
        return model.edge(prob, price, size)
    base = abs(r['move']) >= .0012 and sign*r['confirm'] > 0 and .2 <= price <= .85
    base = base and ask-bid <= .050000001 and edge('p') >= .03
    late = base and r['left'] <= 420
    flags = {
        BASE: base, LATE: late,
        'Quiet': late and r['ratio'] <= 1,
        'No jump': late and r['jump'] <= 1.5,
        'Anchor': late and edge('anchor') >= .03,
        'Adaptive': late and edge('stress') >= .03,
        'Discount': late and edge('p') >= .06,
        'Consistent': late and sign*r['last'] > 0,
        'Reversion': late and sign*r['last'] < 0,
        'Range': late and .8 <= r['z'] <= 1.6,
    }
    # High-price favorite, with a fee and slippage buffer under three models.
    robust = min(edge('anchor'), edge('stress'), edge('p'))
    favorite = (.85 < price <= .95 and ask-bid <= .020000001 and r['left'] <= 420
                and sign*r['confirm'] > 0 and robust >= .025)
    # A smaller move may matter in a quiet market. Use a volatility threshold instead.
    aligned = (.55 <= price <= .85 and ask-bid <= .020000001 and r['left'] <= 420
               and sign*r['confirm'] > 0 and r['z'] >= 1 and robust >= .04)
    flags.update(Favorite=favorite, Aligned=aligned,
                 Breakout=aligned and sign*r['last'] > 0,
                 Pullback=aligned and sign*r['last'] < 0)
    return side, price, flags


def run_block(path, start, days, names, size=10):
    end = start + days*DAY
    _, _, windows, bars, quotes = replay.load(path, days, end)
    rows = {name: [] for name in names}
    counts = Counter()
    for w in windows:
        close = int(w['close_ts'])
        if not start < close <= end or not w['ticker'].startswith('KXBTC15M-'):
            continue
        counts['settled'] += 1
        book = quotes.get(w['ticker'], {})
        pending = set(names)
        used = False
        for left in MINUTES:
            q = book.get(left)
            if not q or not 0 < q[0] <= q[1] < 1:
                continue
            f = features(w, bars, left)
            if f is None:
                continue
            used = True
            counts['minutes'] += 1
            side, price, flags = choices(f, *q, size)
            for name in tuple(pending):
                if not flags[name]:
                    continue
                recent = rows[name][-10:]
                if len(recent) == 10 and sum(t[4] == side for t in recent) >= 8:
                    continue
                pending.remove(name)
                next_q = book.get(left-60)
                later = None
                if next_q and 0 < next_q[0] <= next_q[1] < 1:
                    later = next_q[1] if side == 'YES' else 1-next_q[0]
                rows[name].append(((close-start-1)//DAY, side.lower() == w['result'],
                                   price, later, side, left, w['ticker'], close-left))
        counts['usable'] += int(used)
    return rows, dict(counts)


def metrics(trades, days, size):
    summary, daily = stats(trades, days, size)
    for key, opts in [('zero', {'slip': 0}), ('two', {'slip': 2}), ('three', {'slip': 3}),
                      ('delay', {'delay': True}), ('direct', {'grid': .0001})]:
        alt = stats(trades, days, size, **opts)[0]
        summary[key] = alt['net']
        if key == 'delay':
            summary['missing_delayed'] = alt['skipped']
    summary['without_best_day'] = round(float(sum(daily)-max(daily)), 2)
    summary['daily'] = daily.round(2).tolist()
    return summary


def development(path):
    books, coverage = run_block(path, epoch(11, 13), 48, (BASE, LATE, *CANDIDATES, *EXTRA))
    if coverage.get('usable', 0) < 4400:
        raise ValueError("Incomplete development data")
    outcomes = {k: metrics(v, 48, 10) for k, v in books.items()}
    # Rank by weakest half after 2c slippage. Require 20 observations in each half.
    scores = {}
    for k in CANDIDATES + EXTRA:
        trades = books[k]
        daily = stats(trades, 48, 10, slip=2)[1]
        if min(sum((r[0] // 24) == h for r in trades) for h in (0, 1)) >= 20:
            scores[k] = round(float(min(sum(daily[:24]), sum(daily[24:]))), 2)
    return dict(coverage=coverage, results=outcomes, scores=scores,
                candidate=max(scores, key=scores.get) if scores else None)
