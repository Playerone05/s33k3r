import sqlite3
import time
from types import SimpleNamespace

import pytest

from s33k3r import config, proof, shadow
from s33k3r.calls import CallLog


@pytest.fixture
def bot(monkeypatch):
    monkeypatch.setattr(config, "WATCH_COINS", [config.COIN])
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    st = {"id": "test", "name": "Example", "active": True, "rules": {}}
    signal = {"signal": "YES", "edge_yes": .12}
    m = {"ticker": "T", "close_ts": time.time()+500, "yes_ask": .50, "yes_bid": .49, "yes_ask_size": 100}
    bars = [{"c": 100+i, "l": 99+i, "h": 100+i} for i in range(30)]
    return SimpleNamespace(store=SimpleNamespace(db=db), calls=CallLog(db), strategies=[st],
                           market=m, strat_state={"test": signal}, tf_candles={60: bars},
                           _condition=lambda now: {"label": "Uptrend"},
                           _trends=lambda: {"1m": "up", "5m": "up"})


def add(bot, ticker="T"):
    now = time.time()
    bot.market["ticker"] = ticker
    bot.calls.add(ticker, now+500, "YES", {"yes_ask": .50, "edge_yes": .12,
                  "rules_sig": proof.rules_sig(bot.strategies[0]["rules"])}, strategy="test")
    shadow.observe(bot, now, False, 130, {"vs_vwap": 1})
    return now


def test_scale_and_failed_breakouts():
    assert [shadow.grade(x) for x in (95, 90, 85, 80, 75, 65, 64)] == ["S","A+","A","B+","B","C","D"]
    prior = [{"h": 11, "l": 9, "c": 10}] * 10
    assert shadow.reversal(prior + [{"h": 12, "l": 10, "c": 10}], "YES", 10)
    assert shadow.reversal(prior + [{"h": 10, "l": 8, "c": 10}], "NO", 10)
    assert not shadow.reversal(prior + [{"h": 12, "l": 10, "c": 12}], "YES", 12)


def test_paired_entry_once_and_expiry(bot):
    now = add(bot)
    db = bot.store.db
    assert not shadow.report(db)["board"]
    view = shadow.report(db)["scan"][0]["best"]
    assert view["score"] == sum(view["points"].values()) == 100
    assert shadow.scanner(db, now+config.STALE_SECS+1)[0]["status"] == "Offline"
    bot.market.update(yes_ask=.42, yes_bid=.41)
    shadow.observe(bot, now+1, False, 130, {"vs_vwap": 1})
    bot.calls.settle("T", "yes")
    result = shadow.report(db)
    assert result["recent"][0]["pick"]["price"] == .50
    assert result["board"][0]["delta"] == pytest.approx(0)
    assert result["board"][0]["paper"]["n"] == 1


def test_wait_needs_better_price_and_same_side(bot):
    bot.market["yes_ask_size"] = 0
    now = add(bot)
    bot.market["yes_ask_size"] = 100
    shadow.observe(bot, now+1, False, 130, {"vs_vwap": 1})
    assert shadow.report(bot.store.db)["recent"][0]["pick"] is None
    bot.market.update(yes_ask=.45, yes_bid=.44)
    bot.strat_state["test"]["signal"] = "NO"
    shadow.observe(bot, now+2, False, 130, {"vs_vwap": 1})
    assert shadow.report(bot.store.db)["recent"][0]["pick"] is None
    bot.strat_state["test"]["signal"] = "YES"
    shadow.observe(bot, now+3, False, 130, {"vs_vwap": 1})
    bot.calls.settle("T", "no")
    assert shadow.report(bot.store.db)["board"][0]["delta"] > 0


def test_blocked_and_review(bot):
    bot._condition = lambda now: {"label": "Sideways"}
    for i in range(30):
        add(bot, str(i))
        bot.calls.settle(str(i), "no" if i else "yes")
        if i == 28:
            assert not shadow.report(bot.store.db)["reviews"]
    result = shadow.report(bot.store.db)
    assert result["board"][0]["avoided"] == 29
    assert result["board"][0]["missed"] == 1
    assert result["board"][0]["paper"]["n"] == 0
    assert len(result["reviews"]) == 1
    assert len(result["recent"]) == 12


def test_validation_and_stale(bot):
    bot.strategies[0]["rules"] = {"model": "blend"}
    now = add(bot)
    assert shadow.report(bot.store.db)["recent"][0]["first"]["decision"] == "Skip"
    shadow.observe(bot, now+1, True, 130, {})
    assert shadow.scanner(bot.store.db, now+2)[0]["status"] == "Offline"


def test_learning_requires_support_and_later_confirmation():
    train = [(80, -.3), (90, .2)] * 20
    assert shadow.learn_cut(train) is None
    assert shadow.learn_cut(train + [(80, .1), (90, .1)] * 10) is None
    assert shadow.learn_cut(train + [(90, .1)] * 20) is None
    assert shadow.learn_cut(train + [(80, -.1), (90, .1)] * 10)["newer"] == pytest.approx(1)


def test_other_coins_are_read_only_and_expire(bot, tmp_path, monkeypatch):
    now = add(bot)
    monkeypatch.setattr(config, "COIN", "btc")
    monkeypatch.setattr(config, "SIM", False)
    monkeypatch.setattr(config, "WATCH_COINS", ["btc", "eth", "sol"])
    monkeypatch.setattr(proof, "coin_dir", lambda coin: tmp_path / coin)
    (tmp_path / "eth").mkdir()
    other = sqlite3.connect(tmp_path / "eth" / "s33k3r.db")
    bot.store.db.backup(other)
    other.close()
    assert shadow.read_report(tmp_path / "eth" / "s33k3r.db")["recent"][0]["pick"]
    shadow.observe(bot, now+1, True, 130, {})
    scan = shadow.scanner(bot.store.db, now+2)
    assert scan[0]["coin"] == "ETH" and scan[0]["status"] == "Paper entry"
    assert not (tmp_path / "sol").exists()
    assert all(r["status"] == "Offline" for r in shadow.scanner(bot.store.db, now+100))
