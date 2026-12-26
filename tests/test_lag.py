"""The 'is Kalshi slow?' test must find a slow Kalshi, and find nothing when Kalshi keeps up."""
import json
import math
import random

import pytest

from s33k3r import config, lag
from s33k3r.model import fair_prob_yes
from s33k3r.store import Store

SIG = 0.00008


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.delenv("S33K3R_DB", raising=False)
    config.use_coin("btc")
    yield
    monkeypatch.undo()
    config.use_coin("btc")


def record(delay, n=420, seed=3, book_delay=None):
    """Rounds read every 2 s. Some have one sharp jump. Kalshi shows the fair price from `delay` readings ago."""
    (config.ROOT / "data").mkdir(exist_ok=True)
    st, rnd, t = Store(config.DB_PATH), random.Random(seed), 1_800_000_000.0
    rows, wins, books = [], [], []
    book_delay = delay if book_delay is None else book_delay
    for i in range(n):
        p = k = 90_000.0
        fair, jump = [], rnd.randrange(60, 380)
        for j in range(449):
            p *= math.exp(rnd.gauss(0, SIG * math.sqrt(2)) + (rnd.choice((-1, 1)) * SIG * 25 if j == jump else 0))
            left = 900 - 2 * j
            fair.append(fair_prob_yes(p, k, SIG, left))
            m = min(.98, max(.02, fair[max(0, j - delay)]))
            b, a = round(m - .005, 3), round(m + .005, 3)
            rows.append((t + 2 * j, f"K{i}", left, p, "{}", k, SIG, fair[-1], b, a, round(1 - a, 3), round(1 - b, 3),
                         100, 100, None, None, "", "{}"))
            if j % 3 == 0:                                                 # the order book is read less often
                f = min(.98, max(.02, fair[max(0, j - book_delay)]))
                books.append((t + 2 * j + 1, f"K{i}", left - 1, json.dumps([[round(f - .005, 3), 50]]),
                              json.dumps([[round(1 - f - .005, 3), 50]]), 50, 50))
        wins.append((f"K{i}", "yes" if p >= k else "no"))
        t += 900
    st.db.executemany(f"INSERT INTO ticks VALUES ({','.join('?' * 18)})", rows)
    st.db.executemany("INSERT INTO orderbook VALUES (?,?,?,?,?,?,?)", books)
    st.db.executemany("INSERT INTO windows (ticker, result) VALUES (?,?)", wins)
    st.db.commit()


def test_finds_a_slow_kalshi(home):
    record(delay=6)                                                        # 12 seconds late
    r = lag.run("btc")
    assert r["score"]["n"] >= lag.MIN_CALLS and r["score"]["low"] > 0.02
    assert r["verdict"].startswith("WORTH") and r["path"][0]["moved"] < r["path"][-1]["moved"]


def test_finds_nothing_when_kalshi_keeps_up(home):
    record(delay=0)
    r = lag.run("btc")
    assert r["score"]["n"] >= lag.MIN_CALLS and r["score"]["high"] < 0
    assert r["verdict"].startswith("NO:")


def test_one_reading_late_is_too_fast_to_catch(home):
    record(delay=1)                                                        # already corrected by the time you can buy
    assert lag.run("btc")["verdict"].startswith("NO:")


def test_too_few_jumps_is_not_an_answer(home):
    record(delay=6, n=40)
    r = lag.run("btc")
    assert r["verdict"].startswith("NOT ENOUGH") and "BTC" in lag.show(r)


def test_gaps_in_the_recording_are_skipped():
    base = dict(sigma=SIG, yes_bid=.5, yes_ask=.51, no_ask=.5, yes_ask_size=50, no_ask_size=50)
    rows = [dict(base, ts=1000.0 + 2 * i, secs_left=800 - 2 * i, btc=100.0) for i in range(10)]
    rows += [dict(base, ts=1300.0 + 2 * i, secs_left=500 - 2 * i, btc=101.0) for i in range(30)]
    assert lag.round_call(rows, "yes") is None                             # the price changed while nobody was looking


def test_a_late_price_feed_is_not_a_slow_kalshi(home):
    record(delay=8, book_delay=0)                                          # our quotes are 16 s old, the order book isn't
    r = lag.run("btc")
    assert r["score"]["low"] > 0 and r["book"]["low"] <= 0
    assert r["verdict"].startswith("OUR PRICES ARE LATE") and "order book" in lag.show(r)
