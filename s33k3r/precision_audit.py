"""Diagnostic report for incomplete archives and frozen Favorite replication.

Excluded weeks are reported explicitly. No deployment decisions are made here.
"""
import argparse
import asyncio
import json
from pathlib import Path

import numpy as np

from . import precision_validate as check, replay
from .precision_prints import audit
from .precision_v3 import DAY, BASE, LATE, features, metrics, run_block, epoch


def eligible(w, bars):
    """Necessary condition for the Favorite rule, independent of outcome and quotes."""
    valid = False
    for left in range(420, 119, -60):
        r = features(w, bars, left)
        if r is None:
            continue
        valid = True
        sign = 1 if r['move'] > 0 else -1
        # Ask > .85 and net modeled edge >= .025 imply every probability > .875.
        probs = [r[k] if sign == 1 else 1-r[k] for k in ('p', 'anchor', 'stress')]
        if sign*r['confirm'] > 0 and min(probs) >= .875:
            return True, True
    return valid, False


def replication(path, month):
    start = epoch(month, 8)
    _, _, windows, bars, quotes = replay.load(path, 7, start+7*DAY)
    coverage = dict(settled=0, usable=0, screened_in=0, missing_books=0)
    for w in windows:
        if w['close_ts'] <= start or not w['ticker'].startswith('KXBTC15M-'):
            continue
        coverage['settled'] += 1
        good, can_trade = eligible(w, bars)
        coverage['usable'] += good
        coverage['screened_in'] += can_trade
        coverage['missing_books'] += int(can_trade and not quotes.get(w['ticker']))
    result = dict(coverage=coverage, sufficient=coverage['usable'] >= .95*672
                  and coverage['missing_books'] == 0)
    for size in (1, 10):
        rows, _ = run_block(path, start, 7, ['Favorite'], size)
        result[str(size)] = metrics(rows['Favorite'], 7, size)
    return result


def diagnostic(path, size):
    merged = {k: [] for k in check.ALL}
    coverage = {}
    for j, month in enumerate(check.MONTHS):
        raw, counts = run_block(path, epoch(month, 8), 7, check.ALL, size)
        coverage[month] = counts
        for key, trades in raw.items():
            merged[key].extend((r[0]+j*7, *r[1:]) for r in trades)
    results = {k: metrics(rows, 42, size) for k, rows in merged.items()}
    for row in results.values():
        net = np.asarray(row['weekly'])
        row.update(block_interval=check.bounds(net), positive_blocks=int(sum(net>0)),
                   without_best_week=round(float(sum(net)-max(net)), 2))
        for other in (BASE, LATE):
            row['difference_vs_'+other] = check.bounds(net-results[other]['weekly'])
    return dict(coverage=coverage, results=results,
                below_threshold=[m for m, c in coverage.items() if c.get('usable',0) < .95*672])


async def trade_checks(path, months):
    report = {}
    for month in months:
        rows, _ = run_block(path, epoch(month, 8), 7, ['Favorite'])
        prints = await audit(rows['Favorite'])
        report[month] = dict(entries=len(prints), missing=sum(p['net'] is None for p in prints),
                             net=round(sum(p['net'] or 0 for p in prints), 2))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', required=True, type=Path)
    parser.add_argument('--replication', required=True, type=Path)
    parser.add_argument('--prints', action='store_true', help='Also request public trades from Kalshi')
    args = parser.parse_args()
    report = dict(archive=diagnostic(args.archive, 10), single=diagnostic(args.archive, 1),
                  calibrated_archive=check.calibrated(args.archive, [(epoch(m, 8), 7) for m in check.MONTHS]),
                  replication={m: replication(args.replication, m) for m in (3, 4)})
    if args.prints:
        report['prints'] = asyncio.run(trade_checks(args.archive, check.MONTHS))
    print(json.dumps(report, indent=2))
