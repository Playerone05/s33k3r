"""Public strategies as presets (leader, late favorite, fade, streak) and the CF Benchmarks
settlement index read through Kalshi."""
import json

from s33k3r import config, rules as R, strategies as S
from s33k3r.feeds import parse_index
from s33k3r.store import Store


def ctx(**kw):
    c = {"p": 0.70, "secs_left": 400, "yes_bid": 0.66, "yes_ask": 0.68, "no_ask": 0.34,
         "edge_yes": -0.01, "edge_no": -0.02, "ind": {}, "move": 0.001, "confirm": 0.0005,
         "strike_est": True, "recent_sides": [], "prev_results": []}
    c.update(kw)
    return c


def test_leader_buys_the_favorite_without_needing_edge():
    r = S.preset_rules("leader")
    assert R.evaluate(r, ctx())[0] == "YES"
    assert R.evaluate(r, ctx(yes_bid=0.30, yes_ask=0.32, no_ask=0.70))[0] == "NO"


def test_leader_respects_price_band_and_time():
    r = S.preset_rules("leader")
    sig, notes = R.evaluate(r, ctx(yes_bid=0.92, yes_ask=0.93, no_ask=0.08))
    assert sig == "NO TRADE" and "outside 55–85¢" in notes[0]
    assert R.evaluate(r, ctx(secs_left=800))[0] == "WAIT"


def test_late_favorite():
    r = S.preset_rules("late_favorite")
    assert R.evaluate(r, ctx(secs_left=120, yes_bid=0.93, yes_ask=0.94, no_ask=0.07))[0] == "YES"
    assert R.evaluate(r, ctx(secs_left=120))[0] == "NO TRADE"          # 68¢ is not a 90¢+ favorite
    assert R.evaluate(r, ctx(secs_left=400, yes_bid=0.93, yes_ask=0.94))[0] == "WAIT"


def test_fade_buys_the_cheap_side():
    r = S.preset_rules("fade")
    assert R.evaluate(r, ctx())[0] == "NO"                             # YES leads at 67¢ → buy NO at 34¢


def test_streak_needs_agreeing_results():
    r = S.preset_rules("streak")
    sig, notes = R.evaluate(r, ctx(secs_left=800, yes_bid=0.49, yes_ask=0.51, no_ask=0.51,
                                   prev_results=["no", "yes", "yes"]))
    assert sig == "YES"
    sig, notes = R.evaluate(r, ctx(secs_left=800, yes_bid=0.49, yes_ask=0.51, no_ask=0.51,
                                   prev_results=["yes", "no"]))
    assert sig == "NO TRADE" and "same way" in notes[0]
    assert "need the last 2" in R.evaluate(r, ctx(secs_left=800, prev_results=["yes"]))[1][0]


def test_edge_entry_unchanged():
    r = S.preset_rules("math")
    assert r["entry"] == "edge"
    assert R.evaluate(r, ctx())[0] == "NO TRADE"                       # no edge → no trade
    assert R.evaluate(r, ctx(edge_yes=0.08, strike_est=False))[0] == "YES"


def test_bad_entry_value_falls_back():
    assert R.clean({"entry": "yolo"}, dict(R.DEFAULTS))["entry"] == "edge"


def test_new_presets_appear_once_for_existing_users(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "s.db")
    old = [{"id": "math", "name": "Math edge", "preset": "math", "active": True, "rules": {}},
           {"id": "strong_momentum", "name": "SM", "preset": "strong_momentum", "active": True, "rules": {}}]
    (tmp_path / "strategies.json").write_text(json.dumps({"strategies": old}))
    items = S.load()
    ids = [s["id"] for s in items]
    assert ids[:2] == ["math", "strong_momentum"] and "blend" not in ids   # user had deleted blend: stays gone
    assert not any(x in ids for x in ("leader", "fade", "streak", "joovier", "icc"))   # losers retired, off the roster
    for sid in ("sr_break", "sr_bounce", "breakout", "mean_reversion"):   # new candle ideas show up, switched off
        s = S.get(items, sid)
        assert s and not s["active"]
    assert S.get(items, "early_blend")["active"]                        # the one positive lead starts on
    S.delete("breakout")
    assert S.get(S.load(), "breakout") is None                         # deleting a new one sticks too


def test_parse_index_payload_shapes():
    j = {"data": {"serverTime": "x", "payload": [{"time": 1_700_000_001_000, "value": "65000.5"},
                                                  {"time": 1_700_000_000_000, "value": "64999.5"}]}}
    assert parse_index(j) == [(1_700_000_000.0, 64999.5), (1_700_000_001.0, 65000.5)]
    assert parse_index({"data": json.dumps({"payload": [{"time": 5, "value": "1"}]})}) == [(5.0, 1.0)]
    assert parse_index({"data": {"payload": [{"time": 1, "value": "bad"}]}}) == []


def test_prev_results_stop_at_gaps(tmp_path):
    st = Store(tmp_path / "x.db")
    t0 = 1_700_000_100.0 // 900 * 900
    for k, res in enumerate(["yes", "no", "no"]):            # three windows in a row ending at t0
        close = t0 - 900 * (2 - k)
        st.upsert_window({"ticker": f"W{k}", "open_ts": close - 900, "close_ts": close,
                          "strike": 1.0, "strike_source": "kalshi"})
        st.set_window(f"W{k}", result=res)
    assert st.prev_results(t0) == ["yes", "no", "no"]
    assert st.prev_results(t0 + 900) == []                     # the window right before is missing


def test_engine_prices_off_the_index(tmp_path, monkeypatch):
    import asyncio
    import time
    from s33k3r import engine as E

    monkeypatch.setattr(config, "DB_PATH", tmp_path / "e.db")
    monkeypatch.setattr(config, "SIM", False)
    monkeypatch.setattr(config, "INDEX_POLL_SECS", 0.01)
    eng = E.Engine()
    now = time.time()
    open_ts = now // 900 * 900
    pts = [(t, 100.0 if t < open_ts else 101.0) for t in range(int(open_ts) - 120, int(now) + 1)]

    async def fake(auth, idx):
        assert idx == "BRTI"
        return pts
    eng.feeds.cf_index = fake
    eng.auth = object()
    eng.samples.append((now, 999.0))                       # exchange median, should lose to the index

    async def run():
        task = asyncio.create_task(eng._index_loop())
        await asyncio.sleep(0.05)
        task.cancel()
        await eng._resolve_strike({"floor_strike": None, "open_ts": open_ts})
        await eng.feeds.close()
    asyncio.run(run())
    assert eng.index_status == "live"
    assert eng._spot(now) == (101.0, "cf index")
    assert eng.strike == 100.0 and eng.strike_source == "cf index avg"
    saved = eng.store.index_between(0, now + 1)                  # every value Kalshi sent is in the database
    assert len(saved) == len(pts) and saved[-1] == (float(pts[-1][0]), 101.0)
    assert eng.store.add_index(pts[-5:]) == 0                     # repeats are skipped
