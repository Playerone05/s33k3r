"""The last-30-seconds test must find a Kalshi that ignores the average, and find nothing when Kalshi gets it right."""
import asyncio
import math
import random
import time

import httpx
import pytest

from s33k3r import config, history, late
from s33k3r.model import fair_prob_yes, norm_cdf

SIG = 0.00007


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    for k in ("S33K3R_DB", "KALSHI_KEY_ID", "KALSHI_PRIVATE_KEY_PATH"):
        monkeypatch.delenv(k, raising=False)
    config.use_coin("btc")
    (tmp_path / "data").mkdir()
    yield
    monkeypatch.undo()
    config.use_coin("btc")


def world(kalshi="right", n=2600, seed=1, flip=0.0, trade_clock=0):
    """Rounds spread over the whole period. Trades print every second on both sides, 1¢ apart, around Kalshi's price."""
    rnd, db = random.Random(seed), history.connect()
    db.executescript(late.SCHEMA)
    step = max(1, int((late.UNTIL - late.SINCE) / 900 // n))
    for i in range(n):
        close = late.SINCE + 900 * (i * step + 1)
        x, strike = 90_000.0, 90_000.0
        for m in range(75):                                              # the hour before, for normal volatility
            db.execute("INSERT OR IGNORE INTO btc_1m VALUES (?,1,1,1,?,1)",
                       [close - 120 - 60 * m, 90_000 * math.exp(rnd.gauss(0, SIG * math.sqrt(60 / 2)))])
        x *= math.exp(rnd.gauss(0, SIG * math.sqrt(840)) * .25)           # most rounds are still open near the end
        idx = {}
        for s in range(close - 60, close + 1):
            x *= math.exp(rnd.gauss(0, SIG))
            idx[s] = x
        win = sum(idx[s] for s in range(close - 59, close + 1)) / 60 >= strike
        db.executemany("INSERT OR REPLACE INTO late_index VALUES (?,?)", idx.items())
        db.execute("INSERT INTO hist_windows VALUES (?,?,?,?,?,1)",
                   [f"K{i}", close - 900, close, strike, "yes" if win != (rnd.random() < flip) else "no"])
        out = []
        for s in range(close - 40, close - 18):
            left = close - s
            if kalshi == "right":
                seen = [idx[k] for k in range(close - 59, s + 1)]
                q = fair_prob_yes(idx[s], strike, SIG, left, sum(seen) / len(seen))
            else:                                                        # only looks at the price now
                q = norm_cdf(math.log(idx[s] / strike) / (SIG * math.sqrt(left)))
            up = min(.99, max(.02, math.ceil(q * 100 + .001) / 100))      # someone buys UP a tick above, DOWN a tick below
            down = round(1 - (up - .01), 4)
            t = s + trade_clock
            out += [(f"K{i}", "YES", t, up, up), (f"K{i}", "NO", t, down, down)]
        db.executemany("INSERT OR REPLACE INTO late_trades VALUES (?,?,?,?,?)", out)
    db.commit()
    db.close()


def test_a_kalshi_that_gets_the_average_right_leaves_nothing(home):
    world("right")
    r = late.run(fetch=False)
    assert r["rounds"] == 2600 and r["match"] == 1.0
    assert r["verdict"].startswith("NO")
    assert r["calls"]["n"] < 100 or r["calls"]["avg"] < 0.01


def test_a_kalshi_that_ignores_the_average_is_found(home):
    world("price now")
    r = late.run(fetch=False)
    assert r["accuracy"]["high"] < 0 and r["calls"]["n"] >= late.MIN_CALLS and r["calls"]["low"] > 0
    assert r["verdict"].startswith(("PASSED", "TOO GOOD"))
    assert "won" in late.show(r)


def test_prices_that_run_late_do_not_pass_quietly(home):
    """If Kalshi's trades were stamped 6 seconds late, a market with no edge would look beatable. The waiting table is what
    gives it away: the gain is gone once you wait longer than the clock is wrong."""
    world("right", trade_clock=6)
    r = late.run(fetch=False)
    fresh = r["calls"]["avg"] or 0
    assert fresh > 0                                                       # the fake edge really appears
    assert r["delays"]["9"]["avg"] < fresh                                 # and fades with waiting, which a clock problem does


def test_a_missing_start_price_comes_from_the_round_before(home):
    db = rounds(2)
    c = late.SINCE + 1800
    db.executemany("INSERT INTO late_index VALUES (?,90000)", [(s,) for s in range(c - 960, c + 1) if late.needed(s)])
    db.executemany("INSERT INTO btc_1m VALUES (?,1,1,1,90000,1)", [(c - 120 - 60 * m,) for m in range(61)])
    db.execute("INSERT INTO late_trades VALUES ('K2','YES',?,.5,.5)", [c - 32])
    db.execute("UPDATE hist_windows SET strike=NULL")
    db.commit()
    out, skip = late.rows(db)
    assert [r["ticker"] for r in out] == ["K2"] and out[0]["match"] and skip["no start price"] == 1


def test_wrong_data_is_caught_first(home):
    world("price now", flip=0.05)
    assert late.run(fetch=False)["verdict"].startswith("DATA PROBLEM")


def test_nothing_after_the_moment_is_used():
    rnd, close, x, idx = random.Random(3), 900_000, 90_000.0, {}
    for s in range(close - 60, close + 1):
        x *= math.exp(rnd.gauss(0, SIG))
        idx[s] = x
    p = late.our_chance(idx, 90_000, SIG, close)
    later = {s: v * (1.01 if s >= close - 30 else 1) for s, v in idx.items()}     # the newest value used is 31 s before the end
    assert late.our_chance(later, 90_000, SIG, close) == p and 0 < p < 1
    assert late.our_chance({s: v for s, v in idx.items() if s % 3}, 90_000, SIG, close) is None      # too many holes
    t = close - 30
    tr = {"YES": {t - 2: (.60, .61), t: (.70, .70)}, "NO": {t - 3: (.41, .41)}}
    assert late.kalshi_chance(tr, t) == pytest.approx((.61 + .59) / 2)            # the trade at t itself is too new


def test_buying_waits_and_never_chases():
    tr = {"YES": {101: (.50, .50), 104: (.60, .55), 106: (.50, .50)}}
    b = late.buy(tr, .70, 100)
    assert b["price"] == .60 and b["wait"] == 4                            # the first trade after 3 s, not the best one
    assert late.buy(tr, .63, 100) is None                                  # already too expensive: no waiting for a better one
    assert late.buy({"YES": {111: (.10, .10)}}, .9, 100) is None           # too late


def test_index_values_never_count_before_they_exist():
    assert late.per_second([(10.0, 1), (10.4, 2), (10.8, 3), (11.0, 4), (11.2, 5)]) == {10: 1, 11: 4, 12: 5}
    pts = late.index_points({"data": {"payload": [{"time": 2000, "value": "7"}, {"time": 1000, "value": "6"}, {"bad": 1}]}})
    assert pts == [(2000, 7), (1000, 6)][::-1]
    assert late.index_points({"data": '{"payload": {"values": [{"time": 1700000000000, "value": "9.5"}]}}'}) == [(1.7e9, 9.5)]


class Key:
    def headers(self, method, url):
        return {"KALSHI-ACCESS-KEY": "k"}


def fake(status=200):
    seen = {"index": [], "trades": []}

    def handler(req):
        q, path = dict(req.url.params), req.url.path
        if path.endswith("/historical/cutoff"):
            return httpx.Response(200, json={"market_settled_ts": late.SINCE + 5400})
        if path.endswith("/cfbenchmarks/history/values"):
            seen["index"].append(q["timestamp"])
            assert req.headers["KALSHI-ACCESS-KEY"] == "k" and q["id"] == "BRTI" and q["timespan"] == "HOUR"
            h = history.parse_ts(q["timestamp"])
            return httpx.Response(status, json={"data": {"payload": [{"time": int((h + s / 5) * 1000), "value": "90000.5"}
                                                                     for s in range(18_000)]}})
        if path.endswith("/trades"):
            seen["trades"].append(path)
            lo = int(q["min_ts"])
            page = int(q.get("cursor") or 0)
            return httpx.Response(200, json={"cursor": "1" if page == 0 else "", "trades": [
                {"trade_id": f"{page}{k}", "created_time": late.time.strftime("%Y-%m-%dT%H:%M:%SZ", late.time.gmtime(lo + 2 + page * 15)),
                 "yes_price_dollars": "0.6000", "count_fp": "5.00", "taker_outcome_side": side} for k, side in enumerate(("yes", "no"))]})
        return httpx.Response(404)
    return httpx.MockTransport(handler), seen


def rounds(n):
    db = history.connect()
    db.executescript(late.SCHEMA)
    for i in range(1, n + 1):
        c = late.SINCE + 900 * i
        db.execute("INSERT INTO hist_windows VALUES (?,?,?,90000,'yes',1)", [f"K{i}", c - 900, c])
    db.commit()
    return db


def test_download_fills_the_gaps_once(home, monkeypatch):
    db = rounds(8)
    net, seen = fake()
    go = lambda auth: asyncio.run(late.download(db, auth, net, now=late.SINCE + 7300))  # noqa: E731
    assert go(Key()) == ""
    assert len(seen["index"]) == 2 and seen["index"][0] == "2026-09-01T00:00:00.000Z"
    assert db.execute("SELECT COUNT(DISTINCT ticker) FROM late_trades").fetchone()[0] == 8
    assert db.execute("SELECT first FROM late_trades WHERE side='NO'").fetchone()[0] == pytest.approx(.4)
    assert {p.split("/")[-2] for p in seen["trades"]} == {"historical", "markets"}       # older rounds sit in the archive
    index = late._index(db)
    assert all(late.settled_value(index, late.SINCE + 900 * i) == 90000.5 for i in range(1, 9))
    assert len(index) < 8 * 70                                             # only the last minute of each round is kept
    before = len(seen["index"]), len(seen["trades"])
    go(Key())
    assert (len(seen["index"]), len(seen["trades"])) == before


def test_no_key_or_a_refused_key_says_so(home):
    db = rounds(2)
    net, seen = fake(403)
    assert "won't give this key" in asyncio.run(late.download(db, Key(), net, now=late.SINCE + 1900)) and len(seen["index"]) == 1
    assert "No Kalshi key" in asyncio.run(late.download(db, None, net, now=late.SINCE + 1900))


def test_too_little_data_is_not_an_answer(home):
    world("price now", n=300)
    r = late.run(fetch=False)
    assert r["verdict"].startswith("NOT ENOUGH") and "300 rounds" in late.show(r)
