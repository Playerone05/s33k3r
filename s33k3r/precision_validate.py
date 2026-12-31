"""Separate development from fixed cross-month tests, with no order entry."""
import argparse
import json
from pathlib import Path

import numpy as np

from . import precision_fit as fit, replay
from .precision_v2 import DAY, cost
from .precision_v3 import (BASE, LATE, CANDIDATES, EXTRA, development, epoch,
                           metrics, run_block)

ALL = (BASE, LATE, *CANDIDATES, *EXTRA)
MONTHS = (5, 6, 7, 8, 9, 10)


def check_exit(trades, books, mode, size=10):
    """At most one exit after entry, with 1 cent slippage on each leg."""
    total = count = 0
    for day, won, price, _, side, left, ticker, when in trades:
        total -= cost(price+.01, size)
        for i in range(left-60, 59, -60):
            quote = books[ticker].get(i)
            if quote is None:
                continue
            b = quote[0] if side == 'YES' else 1-quote[1]
            if b <= .01:
                continue
            stop = mode in ('stop', 'both') and b <= price-.15
            target = mode in ('target', 'both') and b >= .95
            if stop or target:
                # A YES sale at b has the same net cash as $1 minus a NO buy at 1-b.
                total += size - cost(1-b+.01, size)
                count += 1
                break
        else:
            total += size * won
    return dict(exits=count, net=round(total, 2))


def exits(path):
    start = epoch(11, 13)
    book, _ = run_block(path, start, 48, [BASE, LATE, 'Consistent', 'Favorite'])
    q = replay.load(path, 48, start+48*DAY)[4]
    return {name: {mode: check_exit(trades, q, mode) for mode in ('hold', 'target', 'stop', 'both')}
            for name, trades in book.items()}


def calibrated(path, blocks):
    past = []
    report = []
    for start, days in blocks:
        obs = fit.observations(path, start, days)
        if past:
            trades, diagnostics = fit.apply(sum(past[-3:], []), obs, start)
            report.append(dict(start=start, **diagnostics, **metrics(trades, days, 10)))
        past.append(obs)
    return report


def bounds(weekly):
    """Empirical interval under resampling entire weeks, a weak check with just six blocks."""
    weekly = np.array(weekly)
    ix = np.random.default_rng(158).integers(0, len(weekly), (20000, len(weekly)))
    totals = weekly[ix].sum(axis=1)
    return np.quantile(totals, [.025, .975]).round(2).tolist()


def cross_month(path, size):
    merged = {key: [] for key in ALL}
    coverage = {}
    for j, month in enumerate(MONTHS):
        raw, counts = run_block(path, epoch(month, 8), 7, ALL, size)
        if counts.get('usable', 0) < .95 * 672:
            raise ValueError(f"Insufficient archive coverage for month {month}: {counts}")
        coverage[month] = counts
        for name, trades in raw.items():
            merged[name].extend((r[0]+j*7, *r[1:]) for r in trades)
    results = {name: metrics(trades, 42, size) for name, trades in merged.items()}
    for name, result in results.items():
        net = np.asarray(result['weekly'])
        result.update(block_interval=bounds(net), positive_blocks=int(sum(net>0)),
                      without_best_week=round(float(sum(net)-max(net)), 2))
        for other in (BASE, LATE):
            result['difference_vs_'+other] = bounds(net-results[other]['weekly'])
    return dict(coverage=coverage, results=results)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--development', type=Path, required=True)
    ap.add_argument('--archive', type=Path)
    args = ap.parse_args()
    study = development(args.development)
    study['exits'] = exits(args.development)
    study['calibrated'] = calibrated(args.development,
        [(epoch(11, 13)+i*DAY, min(7, 48-i)) for i in range(0, 48, 7)])
    report = {'development': study}
    if args.archive:
        report['archive'] = cross_month(args.archive, 10)
        report['single'] = cross_month(args.archive, 1)
        report['calibrated_archive'] = calibrated(args.archive, [(epoch(m,8), 7) for m in MONTHS])
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
