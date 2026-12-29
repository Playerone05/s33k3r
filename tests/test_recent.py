"""90-day training test: it must see a market that changed, shrug at one that didn't, and never look ahead."""
import random

import pytest

from s33k3r import blend, recent, strategies

DAY = 86400.0


def market(change, days=260, per_day=40, seed=5):
    """Rounds where input 1 predicts the result. With `change`, it flips meaning before the judged period."""
    rnd, rows = random.Random(seed), []
    t0 = recent.SINCE - 180 * DAY
    k = len(blend.FEATURES)
    for i in range(days * per_day):
        t = t0 + i * DAY / per_day
        x = [rnd.gauss(0, 1) for _ in range(k)]
        sign = -1 if change and t > recent.SINCE - 95 * DAY else 1
        p = blend.sigmoid(sign * 0.8 * x[1])
        rows.append({"ticker": f"K{i}", "close_ts": t, "left": blend.CHECKPOINTS[0], "x": x, "p": .5, "mid": .5,
                     "yes_bid": .495, "yes_ask": .505, "outcome": int(rnd.random() < p),
                     "ind": {"trend": "up", "rsi": 50}})
    return rows


@pytest.fixture(scope="module")
def rules():
    return strategies.preset_rules("early_blend")


def test_a_market_that_changed_favours_recent_data(rules):
    r = recent.compare(recent.predictions(market(True)), rules)
    assert r["vs_current"]["high"] < 0 and recent.verdict(r).startswith("BETTER, and")


def test_a_steady_market_does_not(rules):
    r = recent.compare(recent.predictions(market(False)), rules)
    assert recent.verdict(r).startswith("DROP IT")


def test_judged_only_from_september_and_never_on_the_future():
    rows = market(False, days=230)
    out = recent.predictions(rows)
    assert min(r["close_ts"] for r in out) >= recent.SINCE
    cut = recent.SINCE + 20 * DAY
    flipped = [{**r, "outcome": 1 - r["outcome"]} if r["close_ts"] > cut else r for r in rows]
    a = {r["ticker"]: (r["q"], r["q90"]) for r in out if r["close_ts"] < cut}
    b = {r["ticker"]: (r["q"], r["q90"]) for r in recent.predictions(flipped) if r["close_ts"] < cut}
    assert a == b                                                          # changing later results changes nothing before


def test_the_current_model_matches_the_main_backtest():
    rows = market(False, days=215)
    main = {r["ticker"]: r["q"] for r in blend.walk_forward(rows)}
    assert all(r["q"] == main[r["ticker"]] for r in recent.predictions(rows))


def test_too_few_rounds_is_not_an_answer(rules):
    assert recent.verdict(recent.compare([], rules)).startswith("NOT ENOUGH")
