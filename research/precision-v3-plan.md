# BTC 15-minute strategy validation plan

## Decision

The 48 days from November 13 through December 30, 2026 are development data. Candidate search and model changes used those dates. For a separate retrospective check use the 8th through the 14th UTC in each month of May through October 2026. These dates were specified before scoring the archive. They predate the development period. This is a check on generalization across market environments, not prospective performance.

Keep Late as the primary rule because none of the new variants had at least 20 entries and a positive result at 2¢ adverse slippage in **each** half of development. Strong Momentum remains the comparator. Consistent had the least negative weaker half of eligible challengers. All challengers and the learned model are exploratory. Do not switch the production bot on the strength of the best-looking retrospective row.

Consider the primary strategy for replacement only if aggregate net is positive at 1¢ and 2¢ slippage, after a 60-second delay and after removing the best week. Require a positive lower bound on both net and the paired difference against Strong Momentum under resampling whole week blocks. With only six weeks these bounds are rough diagnostics. Failing any check keeps production unchanged.

## Simulation

Use the same Kalshi and Coinbase inputs as the [V2 study](precision-v2.md), without the optional Binance data. Check each minute from 12 minutes remaining through 2. Each strategy gets at most one entry per round. Reset the last 10 signals at each separated week. Ignore incomplete 61-bar BTC histories and missing or extreme quotes. Require at least 95% of scheduled 15-minute slots to have a usable observation each week. Use actual Kalshi outcomes and the directional ask. Charge the repository's standard 7% quadratic fee on quantity times price times one minus price plus modeled rounding. Primary size is 10 contracts. Test one contract separately. No depth or fill guarantee.

## Variants

- Strong Momentum uses the repository default settings. Late accepts only 2–7 minutes remaining.
- Quiet limits recent volatility to the hourly level. No jump caps the last absolute change at 1.5 estimated standard deviations.
- Anchor checks for a 3¢ estimated edge using the previous minute's Coinbase average of open, high, low and close as a second reference. Adaptive checks 3¢ using the higher of 15- and 60-minute volatility.
- Discount requires 6¢ estimated edge. Consistent requires the latest move to agree with the side. Reversion looks for the opposite last move. Range limits the standardized gap to 0.8–1.6.
- Favorite tests asks above 85¢ through 95¢ with a 2.5¢ edge under all three estimates. Aligned tests 55–85¢, a standardized move of at least one and 4¢ estimated edge under all three. Breakout and Pullback split Aligned by latest move. These four alternatives use 2–7 minutes, a spread of at most 2¢ and three-minute momentum agreement in place of the original preset.
- Calibrated adjusts market log odds by ridge logistic regression on signed price and momentum features. Refit on the preceding one to three sampled blocks only. Exclude settlements within an hour of the test block. The first block trains only. Require 2¢ estimated edge after 1¢ slippage and fees. Limit entries to 10–90¢ and spreads up to 3¢. This model has its own entry logic.
- Exit experiments on development data compare holding, taking profit at a 95¢ directional bid, selling when bid falls 15¢ below quoted entry and combining the exits. Apply costs to each leg. No intraminute fills are assumed.
