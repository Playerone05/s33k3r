"""Weekly walk-forward probability correction for the BTC research replay."""
from collections import defaultdict
import math

import numpy as np

from . import model, replay
from .precision_v2 import DAY
from .precision_v3 import MINUTES, features

NAME = 'Calibrated'


def logit(p):
    clipped = min(.995, max(.005, p))
    return math.log(clipped/(1-clipped))


def vector(r, bid, ask, prior):
    """Midpoint is a prior. Features are signed so YES and NO are symmetric."""
    mid = (bid+ask)/2
    odds = logit(mid)
    scale = max(.0002, abs(r['move']) / max(r['z'], .001))
    return [odds, logit(r['p'])-odds, logit(r['anchor'])-odds, logit(r['stress'])-odds,
            r['confirm']/scale, r['last']/scale, odds-logit(prior),
            odds*(r['left']/720 - .5), odds*(r['ratio']-1)]


def fit(x, y, penalty=30.):
    """Penalize corrections toward zero. Give each 11-point window about one vote."""
    x = np.clip(np.asarray(x, float), -5., 5.)
    y = np.asarray(y, float)
    prior = x[:, 0]
    w = np.zeros(x.shape[1])
    for _ in range(20):
        fit_p = 1/(1+np.exp(-np.clip(prior+x@w, -30, 30)))
        gradient = x.T@(fit_p-y)/len(MINUTES) + penalty*w
        hessian = (x.T*(fit_p*(1-fit_p)))@x/len(MINUTES) + penalty*np.eye(len(w))
        step = np.linalg.solve(hessian, gradient)
        w -= step
        if np.max(abs(step)) < 1e-8:
            break
    return w


def observations(path, start, days):
    _, _, windows, bars, books = replay.load(path, days, start+days*DAY)
    rows = []
    for w in windows:
        close = int(w['close_ts'])
        if not start < close <= start+days*DAY or not w['ticker'].startswith('KXBTC15M-'):
            continue
        book = books.get(w['ticker'], {})
        for left in MINUTES:
            q, prior = book.get(left), book.get(left+60)
            if not all(a and 0 < a[0] <= a[1] < 1 for a in (q, prior)):
                continue
            r = features(w, bars, left)
            if r is None:
                continue
            x = vector(r, *q, sum(prior)/2)
            rows.append((x, int(w['result']=='yes'), w['ticker'], close, left, q, book.get(left-60)))
    return rows


def apply(train, test, start, size=10):
    """Train only on previous blocks. Exclude settlements in the last hour."""
    train = [row for row in train if row[3] <= start-3600]
    n = len({r[2] for r in train})
    if n < 500 or not test or any(r[3]-900 < start for r in test):
        raise ValueError("Need non-overlapping test rounds and 500 older rounds")
    w = fit([r[0] for r in train], [r[1] for r in train])
    x = np.clip(np.array([r[0] for r in test]), -5., 5.)
    predictions = 1/(1+np.exp(-np.clip(x[:, 0]+x@w, -30, 30)))
    seen = set()
    trades = []
    scores = defaultdict(list)
    for p, (_, y, ticker, close, left, q, later) in zip(predictions, test):
        bid, ask = q
        scores[ticker].append(((p-y)**2, (sum(q)/2-y)**2))
        if ticker in seen or ask-bid > .03000001:
            continue
        side = 'YES' if p > sum(q)/2 else 'NO'
        price = ask if side=='YES' else 1-bid
        prob = p if side=='YES' else 1-p
        if not .1 <= price <= .90 or model.edge(prob, price+.01, size) < .02:
            continue
        seen.add(ticker)
        delayed = None
        if later and 0 < later[0] <= later[1] < 1:
            delayed = later[1] if side=='YES' else 1-later[0]
        trades.append(((close-start-1)//DAY, bool(y)==(side=='YES'), price, delayed, side,
                       left, ticker, close-left))
    brier = np.mean([np.mean(s, axis=0) for s in scores.values()], axis=0)
    return trades, dict(training=n, tested=len(scores), model_brier=float(brier[0]),
                        market_brier=float(brier[1]))
