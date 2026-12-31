"""Offline Favorite refinements. No network, live settings or order changes."""
import argparse
import json
import math
import sqlite3
from contextlib import closing
from pathlib import Path

from . import replay
from .precision_v2 import DAY, cost
from .precision_v3 import features, choices, epoch

NAMES = ('Favorite', 'Reversal', 'Spike', 'Spread', 'Ceiling', 'Combined')
SIZES = (1, 2, 5, 10)


def filters(f, side, price, spread):
    sign = 1 if side == 'YES' else -1
    # Decline if the latest completed minute gave back half the three-minute gain.
    stable = sign*f['last'] >= -.5*abs(f['confirm'])
    calm = f['ratio'] <= 1.25 and f['jump'] <= 1.5
    narrow = spread <= .01000001
    cheaper = price <= .92000001
    return dict(zip(NAMES, (True, stable, calm, narrow, cheaper, stable and calm and narrow)))


def depth(book, side, size, limit, age):
    """Displayed depth only. Never assume a fill when depth or freshness is insufficient."""
    if side not in ('YES', 'NO') or not 0 <= age <= 5 or size <= 0 or not 0 < limit < 1:
        return None
    other = 'no' if side == 'YES' else 'yes'
    remaining = size
    paid = 0.
    for bid, qty in sorted(book.get(other, []), reverse=True):
        if not 0 < bid < 1 or not 0 < qty < math.inf:
            return None
        ask = round(1-bid, 4)
        if ask > limit+1e-9:
            break
        amount = min(remaining, qty)
        paid += amount*ask
        remaining -= amount
        if remaining <= 1e-9:
            return round(paid/size, 6)
    return None


def saved_depth(db, ticker, when, side, size, limit):
    row = db.execute('SELECT ts,yes,no FROM orderbook WHERE ticker=? AND ts<=? ORDER BY ts DESC LIMIT 1',
                     (ticker, when)).fetchone()
    if row is None:
        return None
    return depth({'yes':json.loads(row[1]), 'no':json.loads(row[2])}, side, size, limit, when-row[0])


def block(path, start, days, sizes=SIZES, names=NAMES):
    end = start + days*DAY
    _, _, windows, bars, quotes = replay.load(path, days, end)
    books = {(s,n): [] for s in sizes for n in names}
    counts = dict(settled=0, usable=0, possible=0, unavailable=0)
    for w in windows:
        close = int(w['close_ts'])
        if not start < close <= end or not w['ticker'].startswith('KXBTC15M-'):
            continue
        counts['settled'] += 1
        book = quotes.get(w['ticker'], {})
        pending = set(books)
        valid = possible = missing = False
        for left in range(420, 119, -60):
            f = features(w, bars, left)
            if not f:
                continue
            valid = True
            sign = 1 if f['move'] > 0 else -1
            if sign*f['confirm'] <= 0 or min(f[k] if sign==1 else 1-f[k]
                    for k in ('p','anchor','stress')) < .875:
                continue
            possible = True
            q = book.get(left)
            if not q:
                missing = True
                continue
            if not 0 < q[0] <= q[1] < 1:
                continue
            for size in sizes:
                side, price, flags = choices(f, *q, size)
                if not flags['Favorite']:
                    continue
                accept = filters(f, side, price, q[1]-q[0])
                for name in names:
                    key = size, name
                    if key not in pending or not accept[name]:
                        continue
                    recent = books[key][-10:]
                    if len(recent)==10 and sum(t['side']==side for t in recent)>=8:
                        continue
                    pending.remove(key)
                    nxt = book.get(left-60)
                    delayed = None
                    if nxt and 0 < nxt[0] <= nxt[1] < 1:
                        delayed = nxt[1] if side=='YES' else 1-nxt[0]
                    books[key].append(dict(ticker=w['ticker'], when=close-left, side=side,
                        ask=round(price, 5), win=side.lower()==w['result'], delayed=delayed))
        counts['usable'] += int(valid)
        counts['possible'] += int(possible)
        counts['unavailable'] += int(missing)
    return books, counts


def summary(rows, size):
    def net(slip, key='ask'):
        prices = [(r['win'],r[key]+slip/100) for r in rows
                  if r[key] is not None and r[key]+slip/100<1]
        return round(sum(size*int(win)-cost(p,size) for win,p in prices), 2), len(prices)
    high = pnl = dd = 0
    for r in rows:
        pnl += size*int(r['win'])-cost(r['ask']+.01, size)
        high = max(high,pnl)
        dd = max(dd,high-pnl)
    delay, count = net(1, 'delayed')
    return dict(n=len(rows), wins=sum(r['win'] for r in rows), net=net(1)[0],
                two=net(2)[0], three=net(3)[0], delay=delay, skipped=len(rows)-count,
                drawdown=round(dd,2))


def study(paths):
    total = {(s,n):[] for s in SIZES for n in NAMES}
    by_period = {}
    for label,path,start,days in paths:
        books, coverage = block(path,start,days)
        by_period[label] = dict(coverage=coverage,
            results={n:summary(books[10,n],10) for n in NAMES})
        for key in total:
            total[key].extend(books[key])
    return dict(periods=by_period, results={s:{n:summary(total[s,n],s) for n in NAMES} for s in SIZES}), total


def select(result):
    """Largest 2-cent net among rules with at least 100 entries and positive 1-contract net."""
    scores = {k:v['two'] for k,v in result['results'][10].items()
              if v['n']>=100 and result['results'][1][k]['net']>0}
    return max(scores, key=scores.get) if scores else None


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--data', type=Path, required=True)
    ap.add_argument('--extra', action='store_true')
    ap.add_argument('--books', type=Path)
    args = ap.parse_args()
    root = args.data
    prior = [(str(m),root/('holdout.db' if m<=4 else 'archive3.db'),epoch(m,8),7)
             for m in range(3,11)] + [('development',root/'research.db',epoch(11,13),48)]
    report, ledger = study(prior)
    picked = select(report)
    report['selected'] = picked
    if args.extra:
        extra, trades = study([(str(m),root/'extra.db',epoch(m,4),1) for m in range(3,12)])
        report['extra'] = extra
        for key in ledger:
            ledger[key].extend(trades[key])
    if args.books and picked:
        with closing(sqlite3.connect(args.books.resolve().as_uri()+'?mode=ro', uri=True)) as db:
            report['depth'] = {}
            for s in SIZES:
                rows = ledger[s,picked]
                matched = [saved_depth(db,r['ticker'],r['when'],r['side'],s,r['ask']+.01) for r in rows]
                report['depth'][s] = dict(n=len(rows), enough=sum(x is not None for x in matched))
    print(json.dumps(report, indent=2))
