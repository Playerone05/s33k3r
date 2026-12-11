"""Pricing math for Kalshi 15-minute BTC up/down windows (KXBTC15M).

Settlement (per Kalshi's rules for this series): YES if the BTC index averaged
over the LAST 60 seconds of the window is at least the reference ("strike"),
which is the index averaged over the 60 seconds before the window opened.

We model BTC as a driftless random walk in log-price with per-second
volatility `sigma`. Averaging over the final minute lowers the variance a bit
compared with a single closing print, which this module accounts for.
"""
from __future__ import annotations

import math


def norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def fair_prob_yes(
    spot: float,
    strike: float,
    sigma_per_sec: float,
    secs_left: float,
    obs_avg: float | None = None,
) -> float:
    """Chance the window settles YES.

    spot          current BTC index estimate
    strike        reference price the final-minute average must reach
    sigma_per_sec volatility of log price per sqrt(second)
    secs_left     seconds until the window closes
    obs_avg       average of the index so far inside the final minute
                  (only used when secs_left < 60)
    """
    if spot <= 0 or strike <= 0:
        return 0.5
    sigma = max(sigma_per_sec, 1e-7)

    if secs_left <= 0:
        final = obs_avg if obs_avg is not None else spot
        return 1.0 if final >= strike else 0.0

    if secs_left >= 60:
        # Average of a random walk over the last 60s: variance of the path up
        # to the start of that minute, plus 60/3 seconds for the averaged part.
        var = sigma * sigma * (secs_left - 40.0)
        z = math.log(spot / strike) / math.sqrt(var)
    else:
        w = (60.0 - secs_left) / 60.0  # share of the final minute already seen
        seen = obs_avg if obs_avg is not None else spot
        mean = w * seen + (1.0 - w) * spot
        sd = spot * (1.0 - w) * sigma * math.sqrt(secs_left / 3.0)
        if sd <= 0:
            return 1.0 if mean >= strike else 0.0
        z = (mean - strike) / sd

    return min(max(norm_cdf(z), 0.001), 0.999)


def taker_fee_per_contract(price: float, contracts: int = 10, rate: float = 0.07) -> float:
    """Kalshi general trading fee: round_up(rate * C * P * (1-P)) to the cent,
    spread across C contracts. Rate 0.07 = taker; some series use 0.0175 maker."""
    if price <= 0 or price >= 1 or contracts <= 0:
        return 0.0
    total = math.ceil(rate * contracts * price * (1 - price) * 100 - 1e-9) / 100
    return total / contracts


def edge(prob_win: float, ask: float | None, contracts: int = 10, rate: float = 0.07) -> float | None:
    """Expected profit per $1 contract of buying at `ask`, after fees."""
    if ask is None or ask <= 0 or ask >= 1:
        return None
    return prob_win - ask - taker_fee_per_contract(ask, contracts, rate)


def sigma_from_closes(closes: list[float], secs_per_bar: float = 60.0) -> float | None:
    """Per-second volatility from a series of closes (oldest first)."""
    rets = [math.log(b / a) for a, b in zip(closes, closes[1:]) if a > 0 and b > 0]
    if len(rets) < 5:
        return None
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var / secs_per_bar)


def brier(p: float, outcome: int) -> float:
    return (p - outcome) ** 2
