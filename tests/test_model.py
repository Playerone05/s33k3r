import math

from s33k3r.feeds import market_view
from s33k3r.model import edge, fair_prob_yes, sigma_from_closes, taker_fee_per_contract

SIG = 9e-5  # ~50% annual BTC vol, per second


def test_at_the_money_is_half():
    assert abs(fair_prob_yes(100_000, 100_000, SIG, 600) - 0.5) < 1e-9


def test_above_strike_more_likely_yes_and_grows_as_time_runs_out():
    early = fair_prob_yes(100_050, 100_000, SIG, 800)
    late = fair_prob_yes(100_050, 100_000, SIG, 90)
    assert 0.5 < early < late < 1


def test_below_strike_symmetric():
    up = fair_prob_yes(100_050, 100_000, SIG, 300)
    down = fair_prob_yes(100_000 * 100_000 / 100_050, 100_000, SIG, 300)
    assert abs(up + down - 1) < 1e-6


def test_final_minute_uses_observed_average():
    # Spot is now above strike, but most of the final minute averaged well below.
    p = fair_prob_yes(100_010, 100_000, SIG, 5, obs_avg=99_900)
    assert p < 0.01


def test_settled():
    assert fair_prob_yes(1, 2, SIG, 0, obs_avg=2.5) == 1.0
    assert fair_prob_yes(1, 2, SIG, 0, obs_avg=1.5) == 0.0


def test_fee_matches_kalshi_table():
    # 100 contracts at 50c = $1.75 taker, $0.44 maker (published examples)
    assert math.isclose(taker_fee_per_contract(0.5, 100) * 100, 1.75)
    assert math.isclose(taker_fee_per_contract(0.5, 100, 0.0175) * 100, 0.44)
    # one contract at 50c rounds up to 2c
    assert math.isclose(taker_fee_per_contract(0.5, 1), 0.02)


def test_edge():
    assert edge(0.60, 0.50, 100) == 0.60 - 0.50 - 0.0175
    assert edge(0.6, None) is None


def test_sigma_from_flat_series_is_zero():
    assert sigma_from_closes([100.0] * 30) == 0.0
    assert sigma_from_closes([100.0, 101.0]) is None


def test_market_view_dollar_and_cent_fields():
    a = market_view({"ticker": "X", "yes_bid_dollars": "0.4500", "yes_ask_dollars": "0.4700",
                     "no_bid_dollars": "0.5300", "no_ask_dollars": "0.5500",
                     "open_time": "2026-12-11T02:30:00Z", "close_time": "2026-12-11T02:45:00Z",
                     "floor_strike": 92000.5})
    assert a["yes_ask"] == 0.47 and a["floor_strike"] == 92000.5
    assert a["close_ts"] - a["open_ts"] == 900
    b = market_view({"ticker": "Y", "yes_bid": 45, "yes_ask": 0})
    assert b["yes_bid"] == 0.45 and b["yes_ask"] is None
