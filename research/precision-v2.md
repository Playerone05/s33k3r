# S33K3R Precision V2 • BTC 15-minute study

**Keep the production settings unchanged.** Delaying entries to the last 2–7 minutes improved on the Strong Momentum default in this sample. Outside the selection period, that rule lost $8.04 across 35 entries. The evidence supports further testing, not a claim of repeatable profit.

## 48 days ending December 30, 2026

The continuous replay covered 4,560 settled BTC rounds and 63,840 minute quotes. Of those rounds, 4,548 had at least one eligible data snapshot. These are simulations at ten contracts per entry with estimated taker costs and 1¢ adverse slippage per contract.

| Rule | Wins / entries | Net | Maximum drawdown | 2¢ slippage | 60s delayed entry |
|---|---:|---:|---:|---:|---:|
| Strong Momentum | 411 / 535 | −$68.86 | $105.13 | −$120.38 | −$87.18 |
| Late | 80 / 95 | +$35.12 | $24.13 | +$26.09 | +$25.62 |

The delayed scenario skipped 2 Strong Momentum entries and 2 Late entries with no qualifying delayed price. The continuous Late result includes the dates used to choose it. The 95% daily bootstrap interval for total net was −$43.01 to +$109.65. For the paired improvement over Strong Momentum it was −$65.60 to +$295.37. Both include zero.

## What changed outside selection

| Period | Role | Strong Momentum | Late | Late wins / entries |
|---|---|---:|---:|---:|
| Nov 13–Dec 2 | Earlier check | −$50.39 | −$10.63 | 13 / 17 |
| Dec 3–16 | Selection | −$14.70 | +$43.16 | 52 / 60 |
| Dec 17–30 | Later check | −$10.00 | +$2.59 | 15 / 18 |

The 35 entries outside selection cost $288.04 including modeled fees for $280 in payouts. They won 80% and needed 82.30% to break even. With zero added slippage they still lost $4.68. In the later check, removing the best day yielded −$5.34 and a one-minute delay yielded −$0.81. Public trades provided a separate +$4.14 price diagnostic for all 18 later entries. The corresponding one-contract simulations with cent rounding lost $1.27 in the earlier check and made $0.83 in the later one.

## Which filters helped

| Selection variant | Entries | Net at 1¢ | Net at 2¢ |
|---|---:|---:|---:|
| Strong Momentum | 251 | −$14.70 | −$38.93 |
| Tight spread | 251 | −$14.70 | −$38.93 |
| Flow | 172 | −$11.96 | −$28.48 |
| Tight spread + flow | 172 | −$11.96 | −$28.48 |
| Price cap | 150 | −$32.00 | −$46.66 |
| Late | 60 | +$43.16 | +$37.43 |
| Persistent momentum | 223 | −$2.76 | −$24.25 |
| V2 combined filters | 88 | −$27.56 | −$36.16 |

The flow and spread filters did not establish a profitable edge. The next clean test should freeze Late and evaluate new settled dates without tuning on them. Record both per-entry results and total earnings so a lower trade count cannot masquerade as a profitable strategy. Require positive net after realistic costs and a credible advantage over the default before replacing it.

[Full numerical results](precision-results.json)

## What the replay measures

I tested each strategy at the close of each minute with 12 through 2 minutes left. The reference strategy is the repository's Strong Momentum preset. It requires the price to be at least 0.12% away from the strike in log terms, with three-minute momentum in the same direction, estimated edge of at least 3¢ after the preset's fee estimate, an ask of 20–85¢, a spread no wider than 5¢ and a recent-side balance check. The Late variant only accepts an entry with 7 through 2 minutes left. It can wait for a later signal if an earlier one fails. All variants take at most one entry per round, buy at the directional ask plus simulated slippage and hold to settlement. NO uses one minus the YES bid.

The study uses 10 contracts as the primary unit, matching the repository's default fee sizing. Each simulated fill pays a 7% quadratic fee on quantity times price times one minus price. I rounded up the model fee to six decimal places and rounded the total cash debit up to cents. The direct-member sensitivity uses a $0.0001 grid. The selector uses the existing preset's cent-rounded signal fee. The separate one-contract run recomputes eligibility for its smaller size. Net figures include estimated fees. They omit missed fills, queue priority, partial execution, infrastructure costs and taxes.

The input is Kalshi KXBTC15M settled outcomes and strikes, minute closing bids and asks, and 61 completed Coinbase BTC-USD candles for the volatility and direction estimate. Coinbase is a proxy. The actual contract compares 60-second BRTI averages at close and open, with equality resolving YES. A completed candle is assumed available at its boundary. The one-minute delay test moves the execution price, without changing the original signal. No future low or best entry enters a decision. Gaps invalidate individual readings, not earlier signals. The coverage denominator is settled markets returned by Kalshi, including markets with no usable reading.

I checked the SHA-256 digest on 49 Binance BTCUSDT daily archives. Flow requires over half of taker volume in the trade direction over both the last completed minute and the last five completed minutes. It measures spot activity on one exchange. Persistent requires the last one- and five-minute BTC price changes to agree with the side. Tight caps the spread at 2¢. Price cap limits the ask to 75¢. V2 combines Tight, Flow and Price cap.

## Selection and uncertainty

The development period was December 3–16. I selected the highest net result under 2¢ slippage among challengers making at least 50 entries, breaking ties by 1¢ results. I froze that choice before the later check on December 17–30. An earlier replay had already shown aggregate results for the default strategies on overlapping December dates, so the later comparison is retrospective. November 13–December 2 provides an additional check before the selection period. Each segment resets the recent-side history. Continuous results carry history through all 48 days and include the selection period. Dates refer to round starts in UTC.

The interval columns in the JSON use 20,000 resamples of whole days with replacement, paired by day for differences. They describe sampling uncertainty under independent days. Correlated regimes, reuse of dates and strategy selection may make these estimates too optimistic. The single best day removal test checks profit concentration. The delay and slippage tests change one condition at a time.

For the later Late entries I also examined Kalshi public trades from one second after each decision up to, but excluding, eleven seconds after. The calculation uses the first ten contracts of same-direction taker volume, ignores block trades and prorates the last print. A single fee is applied at their volume-weighted price. This diagnostic cannot establish that a new order could have obtained the same price.

## Reproduction

From the project root with the normal BTC defaults and dependencies installed, use a fresh folder. Historical access may require many public requests, and providers can revise or remove data. This run used the repository history functions in batches and checked the new download helper against a daily archive. Exact coverage may change on refresh.

```bash
python -m unittest discover -s tests -p 'test_*study.py'
python -m unittest discover -s tests -p 'test_precision_v2.py'
python -m s33k3r.precision_data --folder data/v2-study --end 2026-12-31
python -m s33k3r.precision_v2 --db data/v2-study/research.db --flow data/v2-study --end 2026-12-31 --phase all
python -m s33k3r.precision_prints --db data/v2-study/research.db --flow data/v2-study --end 2026-12-31
```

## Sources

- [Series metadata](https://api.elections.kalshi.com/trade-api/v2/series/KXBTC15M) and [settled market rules](https://api.elections.kalshi.com/trade-api/v2/markets?series_ticker=KXBTC15M&status=settled&limit=1)
- [Kalshi fee schedule](https://kalshi.com/fee-schedule) and [fee rounding](https://docs.kalshi.com/getting_started/fee_rounding)
- [Kalshi candles](https://docs.kalshi.com/api-reference/market/get-market-candlesticks) and [trade prints](https://docs.kalshi.com/api-reference/market/get-trades)
- [Binance archive schema](https://github.com/binance/binance-public-data) and [Coinbase BTC-USD candles](https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=60)
- [Bailey and colleagues on overfitting](https://www.davidhbailey.com/dhbpapers/overfit-tools-at.pdf)
