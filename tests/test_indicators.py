import time

from s33k3r import indicators as ind


def candles(closes, start=0.0):
    return [{"t": start + i * 60, "o": c, "h": c + 5, "l": c - 5, "c": c, "v": 10.0}
            for i, c in enumerate(closes)]


def test_rsi_extremes_and_neutral():
    assert ind.rsi([float(i) for i in range(30)]) == 100.0
    assert ind.rsi([float(30 - i) for i in range(30)]) == 0.0
    assert ind.rsi([100.0, 101.0] * 15) is not None
    assert 40 < ind.rsi([100.0, 101.0] * 15) < 60
    assert ind.rsi([1.0, 2.0]) is None


def test_ema_tracks_trend():
    up = [100 + i for i in range(40)]
    assert ind.ema(up, 9)[-1] > ind.ema(up, 21)[-1]


def test_bollinger_pct_b():
    flat = [100.0] * 19 + [100.0]
    assert ind.bollinger_pct_b(flat)[0] == 0.5
    spike = [100.0, 101.0] * 10 + [110.0]
    assert ind.bollinger_pct_b(spike)[0] > 1


def test_vwap_window_only():
    cs = candles([100, 200, 300], start=0)
    assert ind.vwap(cs, since_ts=60) == 250


def test_compute_uses_live_price_and_z():
    cs = candles([100_000 + i for i in range(60)])
    out = ind.compute(cs, live=100_200, window_open_ts=cs[50]["t"], strike=100_000,
                      sigma=9e-5, secs_left=300)
    assert out["trend"] == "up"
    assert out["mom_1m"] == 100_200 - 100_058
    assert out["z"] > 0 and out["typical_move"] > 0
    assert out["vwap"] is not None


def test_rsi_series_matches_rsi():
    closes = [100 + ((i * 7) % 5) - i * 0.3 for i in range(40)]
    assert abs(ind.rsi_series(closes)[-1] - ind.rsi(closes)) < 1e-9


def test_merge_live_updates_and_appends():
    cs = candles([100.0, 101.0], start=600)          # bars at 600 and 660
    merged = ind.merge_live(cs, [(665, 103.0), (670, 99.0)])
    assert merged[-1]["c"] == 99.0 and merged[-1]["h"] == 106.0 and merged[-1]["l"] == 96.0
    merged = ind.merge_live(cs, [(725, 102.0)])       # new minute not in Coinbase yet
    assert len(merged) == 3 and merged[-1]["t"] == 720


def test_chart_payload_shapes():
    cs = candles([100_000 + i for i in range(60)])
    out = ind.chart_payload(cs, [], cs[50]["t"], cs[50]["t"] + 900, 100_010)
    assert len(out["bars"]) == 60 and len(out["ema9"]) == 60
    assert len(out["bb_upper"]) == 41 and len(out["vwap"]) == 10
    assert out["rsi"] and out["strike"] == 100_010


def test_minute_odds_last_value_per_minute(tmp_path):
    from s33k3r.store import Store
    st = Store(tmp_path / "t.db")
    base = {"ticker": "A", "secs_left": 1, "btc": 1, "btc_sources": {}, "strike": 1, "sigma": 1,
            "no_bid": None, "no_ask": None, "yes_ask_size": None, "no_ask_size": None,
            "edge_yes": None, "edge_no": None, "signal": "", "ind": {}}
    st.add_tick({**base, "ts": 120.0, "yes_bid": 0.40, "yes_ask": 0.42, "p_fair": 0.5})
    st.add_tick({**base, "ts": 150.0, "yes_bid": 0.50, "yes_ask": 0.52, "p_fair": 0.6})
    st.add_tick({**base, "ts": 185.0, "yes_bid": None, "yes_ask": None, "p_fair": None})
    out = st.minute_odds(0)
    assert [o["time"] for o in out] == [120, 180]
    assert abs(out[0]["mid"] - 0.51) < 1e-9 and out[0]["p"] == 0.6
    assert out[1]["mid"] is None


def test_trend_of_up_down_flat():
    from s33k3r.indicators import trend_of
    assert trend_of([100 + i for i in range(40)]) == "up"
    assert trend_of([100 - i * 0.5 for i in range(40)]) == "down"
    assert trend_of([100.0] * 40) == "flat"
    assert trend_of([1, 2, 3]) is None
