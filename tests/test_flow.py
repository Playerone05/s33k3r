"""Trade-flow recorder: parsing, the store table, and the live loop (dedup + accumulate)."""
import asyncio
import time

from s33k3r import config, engine as E
from s33k3r.feeds import parse_trade
from s33k3r.store import Store


def test_parse_trade_dollars_cents_and_bad():
    d = parse_trade({"created_time": "2026-12-01T00:00:05Z", "yes_price_dollars": "0.44",
                     "count_fp": "3", "taker_outcome_side": "yes", "trade_id": "abc"})
    assert d == {"ts": d["ts"], "yes_price": 0.44, "count": 3.0, "side": "yes", "id": "abc"}
    c = parse_trade({"created_time": "2026-12-01T00:00:05Z", "yes_price": 44, "count": 3, "taker_side": "no"})
    assert c["yes_price"] == 0.44 and c["side"] == "no" and c["id"]   # id falls back to a composite key
    assert parse_trade({"yes_price_dollars": "0.5"}) is None          # no timestamp / side


def test_store_flow_table(tmp_path):
    st = Store(tmp_path / "f.db")
    assert st.flow_rows() == 0
    st.add_flow(time.time(), "T1", 300.0, 12.0, 5.0, 4, 0.61)
    st.add_flow(time.time(), "T1", 295.0, 20.0, 5.0, 6, 0.62)
    assert st.flow_rows() == 2


def test_flow_loop_accumulates_and_dedups(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "e.db")
    monkeypatch.setattr(config, "SIM", False)
    monkeypatch.setattr(config, "FLOW_POLL_SECS", 0.01)
    eng = E.Engine()
    now = time.time()
    eng.market = {"ticker": "T1", "close_ts": now + 300.0, "open_ts": now - 600.0}

    trades = [{"ts": now - 2, "yes_price": 0.60, "count": 10.0, "side": "yes", "id": "a"},
              {"ts": now - 1, "yes_price": 0.61, "count": 4.0, "side": "no", "id": "b"},
              {"ts": now, "yes_price": 0.62, "count": 6.0, "side": "yes", "id": "c"}]

    async def fake_trades(ticker, since_ts=0.0, limit=1000):
        return list(trades)          # same trades every poll — dedup must stop double counting

    eng.feeds.trades = fake_trades

    async def run():
        task = asyncio.create_task(eng._flow_loop())
        await asyncio.sleep(0.05)    # several polls
        task.cancel()
        await eng.feeds.close()

    asyncio.run(run())
    assert eng.flow["yes_vol"] == 16.0 and eng.flow["no_vol"] == 4.0     # 10+6 YES, 4 NO — counted once
    assert eng.flow["trades"] == 3
    assert abs(eng.flow["yes_share"] - 0.8) < 1e-9
    assert eng.store.flow_rows() >= 1                                    # at least one snapshot saved


def test_flow_loop_resets_on_new_window(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "e2.db")
    monkeypatch.setattr(config, "SIM", False)
    monkeypatch.setattr(config, "FLOW_POLL_SECS", 0.01)
    eng = E.Engine()
    now = time.time()
    eng.market = {"ticker": "W1", "close_ts": now + 100.0, "open_ts": now - 800.0}
    seq = {"W1": [{"ts": now, "yes_price": 0.5, "count": 9.0, "side": "yes", "id": "w1a"}],
           "W2": [{"ts": now, "yes_price": 0.5, "count": 3.0, "side": "no", "id": "w2a"}]}

    async def fake_trades(ticker, since_ts=0.0, limit=1000):
        return list(seq[ticker])

    eng.feeds.trades = fake_trades

    async def run():
        task = asyncio.create_task(eng._flow_loop())
        await asyncio.sleep(0.03)
        eng.market = {"ticker": "W2", "close_ts": now + 900.0, "open_ts": now}   # window turns over
        await asyncio.sleep(0.03)
        task.cancel()
        await eng.feeds.close()

    asyncio.run(run())
    assert eng.flow["ticker"] == "W2"
    assert eng.flow["no_vol"] == 3.0 and eng.flow["yes_vol"] == 0.0    # W1's tally didn't carry over
