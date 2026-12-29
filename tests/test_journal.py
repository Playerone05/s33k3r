import asyncio

import pytest

from s33k3r import config, engine as E, journal
from s33k3r.portfolio import settlement_rows

T0 = 1_798_560_000.0        # Dec 29, 2026, 16:00 UTC = 10:00 AM in Chicago


def row(ts=T0, pnl=1.0, cost=5.0, n=10, side="YES", both=False, fees=.1, ticker="KXBTC15M-X"):
    return {"ts": ts, "pnl": pnl, "cost": cost, "contracts": n, "side": side, "both": both, "fees": fees, "ticker": ticker,
            "revenue": 0, "result": "yes"}


def pick(rows, name):
    return next(r for r in rows if r["name"] == name)


def test_closed_early_counts_in_profit_but_not_in_win_rate():
    d = journal.build([row(pnl=4.9), row(pnl=-5.1), row(pnl=-3, side=None, both=True), row(pnl=2, both=True)])
    assert d["total"]["n"] == 4 and d["total"]["pnl"] == pytest.approx(-1.2)
    assert d["one_sided"] == 2 and d["win"] == .5 and d["need"] == pytest.approx(.51)
    assert pick(d["side"], "Closed early or both sides")["n"] == 2
    assert d["before_fees"] == pytest.approx(-1.2 + .4)


def test_groups_add_up_and_use_your_time_zone():
    d = journal.build([row(), row(cost=9.2), row(cost=2.0, ticker="KXHIGHNY-Y", ts=T0 + 3600 * 5)], "America/Chicago")
    for k in ("hour", "market", "after_loss"):
        assert sum(g["n"] for g in d[k]) == 3, k
    assert pick(d["hour"], "9 AM to 12 PM")["n"] == 2 and pick(d["hour"], "12 to 3 PM")["n"] == 1    # 3:00 PM end = the 2:45 round
    assert pick(d["price"], "90¢ and up")["n"] == 1 and pick(d["price"], "Under 30¢")["n"] == 1
    assert [m["name"] for m in d["market"]] == ["Bitcoin, 15 min", "HIGHNY"]


def test_after_a_loss_only_looks_back_half_an_hour():
    d = journal.build([row(ts=T0, pnl=-5), row(ts=T0 + 900), row(ts=T0 + 7200)])
    assert pick(d["after_loss"], "Within 30 min of a loss")["n"] == 1


def test_no_verdict_without_enough_rounds_and_none_when_it_could_be_luck():
    assert journal.group([row(pnl=-1)] * 19)["verdict"] == "few"
    assert journal.group([row(pnl=-1), row(pnl=-1.1)] * 20)["verdict"] == "bad"
    assert journal.group([row(pnl=5), row(pnl=-5.2)] * 20)["verdict"] == "unclear"
    assert journal.group([])["each"] is None and journal.build([])["lessons"] == []


def test_pure_luck_rarely_gets_called_a_pattern():
    import random
    flagged = 0
    for seed in range(60):
        rnd = random.Random(seed)
        rows = [row(ts=T0 + i * 4000, pnl=rnd.choice((5, -5)), cost=rnd.uniform(2, 9.5)) for i in range(400)]
        d = journal.build(rows)
        flagged += any(g["verdict"] in ("good", "bad") for k in ("price", "hour", "side", "after_loss") for g in d[k])
    assert flagged <= 6


def test_lessons_say_when_fees_ate_the_profit():
    d = journal.build([row(ts=T0 + i * 7200, pnl=-.05, fees=.1) for i in range(30)])
    assert d["lessons"][0].startswith("Fees made the difference")
    assert any("Only 30 rounds" in x for x in d["lessons"])


def test_settlement_rows_flag_both_sides():
    s = {"ticker": "A", "market_result": "yes", "settled_time": "2026-12-01T10:15:00Z", "yes_count": 10, "no_count": 4,
         "yes_total_cost_dollars": "5", "no_total_cost_dollars": "2", "fee_cost": "0.1"}
    assert settlement_rows([s])[0]["both"] is True and settlement_rows([{**s, "no_count": 0}])[0]["both"] is False


def test_engine_says_so_when_no_account_is_connected(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "SIM", True)
    eng = E.Engine()
    assert asyncio.run(eng.journal(30, "UTC"))["sample"] is True
    monkeypatch.setattr(config, "SIM", False)
    assert asyncio.run(eng.journal(30, "UTC")) == {"connected": False}
