"""The limit-order test must find makers who really earn, and find nothing when fills only come from being run over."""
import random

import httpx
import pytest

from s33k3r import config, history, limit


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


def world(kind, n=2200, seed=2, late=0):
    """fair: the price is right and every fill is somebody knowing better. sloppy: big trades push the price 3¢ past where it
    belongs and it comes straight back, so waiting orders earn."""
    rnd, db = random.Random(seed), history.connect()
    db.executescript(limit.SCHEMA)
    picks = [c for c in range(limit.SINCE + 900, limit.UNTIL, 900) if limit.picked(c)]
    for i, close in enumerate(picks[::len(picks) // n][:n]):
        tk, p, path = f"K{i}", .5, {}
        for left in range(900, -1, -1):
            if kind == "fair":
                p = min(.97, max(.03, p + rnd.choice((-.01, .01)) * (rnd.random() < .12)))
            path[left] = p
        db.execute("INSERT INTO hist_windows VALUES (?,?,?,90000,?,1)",
                   [tk, close - 900, close, "yes" if rnd.random() < path[0] else "no"])
        for left in history.MINUTES:
            m = path[min(900, left + late)]
            db.execute("INSERT INTO hist_quotes VALUES (?,?,?,?,NULL,1)", [tk, left, round(m - .005, 4), round(m + .005, 4)])
        out = {}
        for m in limit.MOMENTS:
            for s in range(65):
                mid, side = path[m - s], rnd.choice(("yes", "no"))
                px = mid + (.005 if side == "yes" else -.005)
                if kind == "sloppy" and s > 5 and rnd.random() < .05:
                    px += .03 if side == "yes" else -.03
                out[(close - m + s, side)] = px = round(px, 4)
        db.executemany("INSERT INTO limit_trades VALUES (?,?,?,?,?,?)", [(tk, s, side, x, x, x) for (s, side), x in out.items()])
        db.execute("INSERT INTO limit_done VALUES (?,1)", [tk])
    db.commit()
    db.close()


def test_a_fair_market_gives_nothing_away(home):
    world("fair")
    r = limit.run(fetch=False)
    assert r["rounds"] == 2200 and r["later"]["n"] >= limit.MIN_FILLS and r["off"] < .02
    assert r["later"]["high"] < 0 and r["verdict"].startswith("NO:")


def test_makers_who_really_earn_are_found(home):
    world("sloppy")
    r = limit.run(fetch=False)
    assert r["later"]["low"] > 0 and r["verdict"].startswith("PASSED")
    assert .4 < r["sides"]["YES"] / r["later"]["n"] < .6            # neither side is favoured
    assert "Held to the end" in limit.show(r)


def test_late_prices_are_caught_before_anything_else(home):
    world("fair", late=60)
    db = history.connect()                                        # a price a minute old, in a market that moves
    db.execute("UPDATE hist_quotes SET yes_bid = yes_bid + .04, yes_ask = yes_ask + .04")
    db.commit()
    db.close()
    assert limit.run(fetch=False)["verdict"].startswith("DATA PROBLEM")


def one(*trades):
    return sorted([(s, side, p, p, p) for s, side, p in trades])


def test_filled_only_when_traded_past_us_and_after_the_order_arrives():
    o = limit.order(one((104, "no", .49), (106, "no", .50), (120, "no", .49)), "YES", .50, .51, 100)
    assert o is None                                              # already past us at 104, before we got there: refused
    o = limit.order(one((103, "yes", .51), (106, "no", .50), (120, "no", .49)), "YES", .50, .51, 100)
    assert o["touch"] == 106 and o["past"] == 120 and o["price"] == .50
    assert limit.order(one((165, "no", .40)), "YES", .50, .51, 100)["past"] is None      # cancelled by then
    assert limit.order(one((110, "yes", .40)), "YES", .50, .51, 100)["past"] is None     # a buyer can't fill a buyer


def test_down_is_the_mirror_of_up():
    rnd = random.Random(5)
    for _ in range(300):
        tr = [(100 + rnd.randrange(70), rnd.choice(("yes", "no")), round(rnd.uniform(.4, .6), 2)) for _ in range(6)]
        flip = [(s, "no" if t == "yes" else "yes", round(1 - p, 2)) for s, t, p in tr]
        tr, flip = {(a, b): c for a, b, c in tr}, {(a, b): c for a, b, c in flip}
        a = limit.order(one(*((s, t, p) for (s, t), p in tr.items())), "YES", .50, .51, 100)
        b = limit.order(one(*((s, t, p) for (s, t), p in flip.items())), "NO", .49, .50, 100)
        assert (a is None) == (b is None)
        if a:
            assert (a["past"], a["touch"], a["price"]) == (b["past"], b["touch"], b["price"])


def test_the_price_a_minute_later_is_never_early():
    q = {left: (.4, .42) for left in history.MINUTES}
    close = 9000
    assert limit.later_mid({540: (.6, .62)}, close, close - 601) == pytest.approx(.61)    # filled by 600 left: 540 is 60 s on
    assert limit.later_mid({540: (.6, .62)}, close, close - 600) is None                  # filled by 599 left: too soon
    for left in limit.MOMENTS:
        assert all(limit.later_mid(q, close, close - left + s) for s in range(limit.DELAY, limit.DELAY + limit.REST))


def test_fills_in_one_round_count_as_one_piece_of_evidence():
    xs = [[.1] * 10, [-.1] * 10, [.1] * 10, [-.1] * 10]
    assert limit.score(xs)["high"] > 3 * limit.score([[x] for r in xs for x in r])["high"]


def test_download_saves_only_the_pieces_needed_and_picks_up_where_it_stopped(home):
    calls, c0 = [], limit.SINCE + 900
    ends = [c for c in range(c0, limit.UNTIL + 900, 900)]

    def handler(req):
        q, path = dict(req.url.params), req.url.path
        calls.append(path.split("/trade-api/v2")[-1])
        if path.endswith("/cutoff"):
            return httpx.Response(200, json={"market_settled_ts": 0})
        if "/series/" in path and "candlesticks" not in path:
            return httpx.Response(200, json={"series": {"fee_type": "quadratic"}})
        if "candlesticks" in path:
            ks = [{"end_period_ts": e, "yes_bid": {"close_dollars": "0.50"}, "yes_ask": {"close_dollars": "0.51"}}
                  for e in range(int(q["start_ts"]) + 60, int(q["end_ts"]) + 1, 60)]
            return httpx.Response(200, json={"candlesticks": ks})
        if path.endswith("/trades"):
            t = int(q["min_ts"]) + 1
            return httpx.Response(200, json={"trades": [
                {"trade_id": f"{t}{i}", "ticker": q["ticker"], "taker_side": "no", "count_fp": "5.00", "yes_price_dollars": p,
                 "no_price_dollars": "0.5", "created_time": f"{limit.time.strftime('%Y-%m-%dT%H:%M:%S', limit.time.gmtime(t + s))}Z"}
                for i, (s, p) in enumerate(((1, "0.50"), (30, "0.49")))]})
        return httpx.Response(404, json={})

    db = history.connect()
    db.executescript(limit.SCHEMA)
    db.executemany("INSERT INTO hist_windows VALUES (?,?,?,90000,'yes',0)", [(f"K{c}", c - 900, c) for c in (*ends[:6], ends[-2])])
    db.commit()
    want = len(limit.windows(db))
    r = limit.run(transport=httpx.MockTransport(handler), now=limit.UNTIL + 1, per_second=1000)
    assert r["rounds"] == want >= 3 and r["fee_type"] == "quadratic" and r["maker_rate"] == 0
    assert r["later"]["n"] == want * 4 and r["sides"] == {"YES": want * 4, "NO": 0} and r["verdict"].startswith("NOT ENOUGH")
    assert sum(p.endswith("/trades") for p in calls) == want * 4
    calls.clear()
    limit.run(transport=httpx.MockTransport(handler), now=limit.UNTIL + 1, per_second=1000)
    assert not any(p.endswith("/trades") for p in calls)
