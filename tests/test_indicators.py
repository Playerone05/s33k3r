import time

from s33k3r import indicators as ind
from s33k3r.summary import build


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


def test_summary_waiting_and_live():
    assert build({"market": None, "tick": {}})["headline"] == "Waiting for data"
    now = time.time()
    cs = candles([100_000 + i for i in range(60)])
    i = ind.compute(cs, 100_150, now - 300, 100_000, 9e-5, 600)
    s = build({"market": {"open_ts": now - 300, "close_ts": now + 600}, "mid": 0.6,
               "tick": {"btc": 100_150, "strike": 100_000, "secs_left": 600, "p_fair": 0.7,
                        "signal": "YES", "edge_yes": 0.05, "edge_no": -0.2, "ind": i}})
    assert s["bias"] == "up"
    titles = [p["title"] for p in s["points"]]
    assert "Price vs the line" in titles and "Bot's call" in titles
