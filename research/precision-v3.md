# S33K3R • BTC 15-minute research results

**Keep the current bot unchanged.** Favorite made $44.78 across 325 historical entries at 10 contracts each, including fees and 1¢ slippage. It lost $1.35 in the last independent check. This exploratory result does not establish a repeatable advantage. The original Late rule failed the validation test.

[Entry ledger](favorite-entries.csv) · [Full results](precision-v3-results.json) · [Test plan](precision-v3-plan.md) · [Prior study](precision-v2.md)

## Favorite

Only consider remaining times of 7, 6, 5, 4, 3 or 2 minutes. The direction relative to the Kalshi strike must agree with the three-minute BTC move. The directional ask must exceed 85¢ and be at most 95¢, with spread at most 2¢. Require estimated edge after signal fees of at least 2.5¢ under each of three probability estimates.

1. Use the Kalshi strike, Coinbase spot proxy and one hour of volatility.
2. Substitute the average of the pre-opening Coinbase minute's open, high, low and close as a second strike estimate.
3. Use the Kalshi strike and the larger of 15-minute and hourly volatility.

Use S33K3R's existing settlement probability function, take the first qualifying entry per round, and skip a direction already accounting for eight or more of the last ten entries. Reset this history for each isolated week. Score against the actual Kalshi settlement. The [research on favorite–longshot bias](https://www.ifo.de/en/cesifo/publications/2026/working-paper/makers-and-takers-economics-kalshi-prediction-market) motivated the experiment. That market-wide observation cannot establish a BTC-specific edge.

## Timing and selection

All dates are UTC in 2026. The development sample was November 13 through December 30. Separate archive and replication samples cover the 8th through the 14th of each specified month. They are earlier in calendar time. No results are prospective. Data spans 104 sampled days, with large gaps between weeks.

| Sample | Wins / entries | 1¢ slippage | 2¢ | 3¢ |
|---|---:|---:|---:|---:|
| Development | 148 / 161 | +$2.39 | −$12.84 | −$27.99 |
| May–October archive | 144 / 151 | +$43.74 | +$29.40 | +$15.30 |
| March replication | 11 / 12 | −$1.72 | −$2.86 | −$3.99 |
| April replication | 1 / 1 | +$0.37 | +$0.27 | +$0.18 |
| Pooled descriptive result | 304 / 325 | +$44.78 | +$13.97 | −$16.50 |

The archive supplied almost all the gain. Favorite was one of 12 challengers to two benchmarks, selected for a further check after seeing these results. In the six archive weeks Strong Momentum made $13.97 and Late lost $31.54. The whole-week resampling interval for Favorite's advantage over Strong Momentum ran from −$42.28 to +$88.94. It includes zero and does not adjust for selection. Excluding May gives $35.18 for Favorite, $14.25 for Strong Momentum and −$24.26 for Late. Late lost money in each archive week. The best new rule by weaker development half, Consistent, lost $30.84 in the archive. The weekly probability correction model lost $23.65 during development testing and $20.03 during archive testing.

The two replication weeks produced 12 wins out of 13. They needed a 93.35% hit rate at their average all-in cost, above the observed 92.31%. They lost $0.12 even at the quoted ask before extra slippage, after modeled fees. The small sample leaves substantial uncertainty.

## Costs and execution

The main pooled win rate was 93.54%, with a break-even rate of 92.16%. The average winning entry earned $0.77 and the average losing entry cost $9.06. A change of five winning outcomes to losses would erase the $44.78 gain. Maximum peak-to-trough loss in the ordered sample was $41.36. Net dollars are not a return on an assumed account balance. At one contract, recomputing eligibility with fee rounding yielded $2.53 across 278 entries at 1¢ slippage and −$0.19 at 2¢.

The simulation assumes a single taker fill and charges a quadratic fee at 7% of quantity times price times one minus price, with cent balance precision. Slippage is adverse per contract. See the [fee schedule](https://kalshi.com/fee-schedule) and [rounding rules](https://docs.kalshi.com/getting_started/fee_rounding). A separate check using the first ten contracts of same-side public taker trades from one to eleven seconds after each signal matched all 325 entries. The proxy net was $18.70 in development, $54.27 in the archive and −$0.06 in replication. These were other participants' trades. Queue priority, executable depth and true order latency are unknown. The one-minute delay scenario in the JSON skips unavailable or unfillable prices.

## Coverage and reproducibility

4,548 of 4,560 development rounds and 3,946 of 3,968 archive rounds were usable. May had 636 usable rounds out of 672 scheduled slots, below the 639 required. One Kalshi market returned no candles and Coinbase histories had gaps. March also fell short with 624 usable slots from 638 settled rounds. April had 660 usable rounds. I preserved the strict validation failure and ran a separate diagnostic for these samples. No missing candles were filled with future prices.

For replication the screen only fetched quotes for 873 markets where all three probabilities could support an ask above 85¢ plus at least 2.5¢ of edge and direction agreed. Every screened market returned quotes. This saves requests without consulting outcomes. The implementation below can download the full weeks instead.

With the project dependencies installed, use the BTC defaults and the development database prepared as described in the V2 study. The archive downloader may need many public requests. Use separate research paths.

```bash
python -m s33k3r.precision_archive --archive data/v3-archive.db
python -c "import asyncio, pathlib; from s33k3r import precision_archive as a; a.MONTHS=(3,4); asyncio.run(a.download(pathlib.Path('data/v3-check.db')))"
python -m s33k3r.precision_validate --development data/v2-study/research.db
python -m s33k3r.precision_audit --archive data/v3-archive.db --replication data/v3-check.db --prints
python -m unittest discover -s tests -p 'test_precision*.py'
```

The strict validator with the optional archive argument rejects insufficient weekly coverage. The audit command reports the incomplete samples for diagnosis. The saved JSON combines these summaries and additional single-size and public-trade checks. Raw market data may change on refresh. The next meaningful evidence would be untouched later settlements under these same rules, without further tuning on the archived weeks.
