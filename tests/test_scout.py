import asyncio
import math
import random
import sqlite3
from datetime import datetime, timezone

import httpx
import pytest

from s33k3r import scout


def t(side, yes, n=10):
    return {"ts": 0, "yes_price": yes, "count": n, "side": side, "id": "x"}


def test_scores_the_resting_side():
    assert scout.resting(t("yes", .40)) == ("no", pytest.approx(.60))           # taker bought YES at 40, the order bought NO at 60
    assert scout.resting(t("no", .70)) == ("yes", pytest.approx(.70))
    assert scout.resting(t("yes", .70)) is None and scout.resting(t("no", .99)) is None       # 30c and 99c are outside the rule
    assert scout.score("no", .60, 0, 0, .07) == (pytest.approx(.40), pytest.approx(-.40 - .017))
    assert scout.score("yes", .70, 0, 0, .07)[0] == pytest.approx(-.70)
    assert scout.score("no", .60, .50, 0, 0)[0] == pytest.approx(-.10)           # not finished: YES is worth 50 today, so NO is too


def test_unfinished_markets_count_at_todays_price():
    assert scout.yes_worth({"result": "yes"}) == (1, False) and scout.yes_worth({"result": "no"}) == (0, False)
    assert scout.yes_worth({"result": "", "yes_bid_dollars": "0.40", "yes_ask_dollars": "0.44"}) == (pytest.approx(.42), True)
    assert scout.yes_worth({"result": "", "yes_bid_dollars": "0", "yes_ask_dollars": "1", "last_price_dollars": "0.3"}) == (.3, True)
    assert scout.yes_worth({"result": "scalar", "settlement_value_dollars": "0.25"}) == (.25, False)
    assert scout.yes_worth({"result": ""}) is None


def test_maker_fee_only_where_the_series_has_one():
    assert scout.fee(.5, 0, 10) == 0 and scout.fee(.5, .0175, 10) == pytest.approx(.005)


def noise(edge, n, seed=0):
    r = random.Random(seed)
    return [(i, edge + r.choice((.4, -.4))) for i in range(n)]


def test_verdicts():
    assert scout.summary(noise(.03, 100))["verdict"] == "too few"
    assert scout.summary(noise(.04, 20000))["verdict"] == "PASS"
    assert scout.summary(noise(.20, 20000))["verdict"] == "check for a bug"
    assert scout.summary(noise(-.05, 20000))["verdict"] == "fail"
    assert sum(scout.summary(noise(0, 400, s))["verdict"] == "PASS" for s in range(500)) <= 4       # luck hardly ever passes
    old_only = [(i, .1 + (i % 2) * .01) for i in range(300)] + [(300 + i, -.02) for i in range(300)]
    assert scout.summary(old_only)["verdict"] != "PASS"


DAY, NOW = 86400, 1_800_000_000
iso = lambda ts: datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")      # noqa: E731


class FairKalshi:
    """A made-up Kalshi where every price is exactly the true chance, so nobody can have an edge (unless `gift` is set:
    then resting orders really do get a better price). Three kinds of markets, each a way the scout could fool itself:
      GAME   closes at a set time, with far more trading while it's undecided
      EARLY  closes as soon as it's nearly decided
      BYDATE "will it happen by...": ends early only with a YES, and many are still open today"""

    def __init__(self, seed, events=500, gift=0.0, page=1000):
        r, self.ms, self.tr, self.page, self.calls = random.Random(seed), {}, {}, page, 0
        for kind in ("GAME", "EARLY", "BYDATE"):
            for i in range(events):
                o = NOW - r.uniform(0, 60) * DAY
                life = (40 if kind == "BYDATE" else 4) * DAY
                n, end, x, trades, res, p = 120, None, r.gauss(0, .5), [], "", .5
                rate = r.uniform(.3, 2)
                for k in range(n):
                    left, ts = 1 - k / n, o + life * k / n
                    p = 1 - math.exp(-rate * left) if kind == "BYDATE" else .5 * (1 + math.erf(x / math.sqrt(2 * left)))
                    if ts > NOW:
                        break
                    if kind == "EARLY" and not .02 < p < .98:
                        end, res = ts, "yes" if r.random() < p else "no"
                        break
                    for _ in range(1 + int(24 * p * (1 - p) * r.random()) if kind == "GAME" else 2):
                        side = r.choice(("yes", "no"))
                        yp = p + (gift if side == "yes" else -gift)
                        if .001 < yp < .999:
                            trades.append((ts + r.uniform(0, life / n * .5), yp, side))
                    if kind == "BYDATE" and r.random() < 1 - math.exp(-rate / n):
                        end, res = ts + life / n * .9, "yes"
                        break
                    x += r.gauss(0, 1 / math.sqrt(n))
                else:
                    end, res = o + life, "no" if kind == "BYDATE" else "yes" if x > 0 else "no"
                if end is None or end > NOW:
                    end, res = o + life, ""
                    trades = [q for q in trades if q[0] <= NOW]
                tk = f"{kind}-{i:04d}"
                self.tr[tk] = sorted(trades, reverse=True)
                self.ms[tk] = {"ticker": tk, "event_ticker": tk, "series": kind, "result": res, "open_time": iso(o), "close_time": iso(end), "end": end,
                               "volume_fp": str(len(trades)), "yes_bid_dollars": str(max(.0001, p - .005)), "yes_ask_dollars": str(min(.9999, p + .005))}

    def __call__(self, req):
        path, q = req.url.path, req.url.params
        self.calls += 1
        if path.endswith("/cutoff"):
            return httpx.Response(200, json={"market_settled_ts": iso(NOW - 45 * DAY), "trades_created_ts": iso(NOW - 40 * DAY)})
        if path.endswith("/series"):
            return httpx.Response(200, json={"series": [{"ticker": k, "category": k, "fee_type": "quadratic", "volume_fp": "1"}
                                                        for k in ("GAME", "EARLY", "BYDATE")]})
        if path.endswith("/markets"):
            want = q["status"]
            rows = [m for m in self.ms.values() if m["series"] == q["series_ticker"] and ("settled" if m["result"] else "open") == want
                    and (want != "settled" or int(q["min_settled_ts"]) <= m["end"] <= int(q["max_settled_ts"]))]
            key = "markets"
        else:
            assert int(q["min_ts"]) >= NOW - 40 * DAY - 2                         # never asks for trades Kalshi has archived
            rows = [{"created_time": iso(a), "yes_price_dollars": f"{b:.6f}", "count_fp": "5", "taker_outcome_side": c, "trade_id": f"{a}{b}"}
                    for a, b, c in self.tr[q["ticker"]] if int(q["min_ts"]) <= a <= int(q["max_ts"])]
            key = "trades"
        at = int(q.get("cursor") or 0)
        return httpx.Response(200, json={key: rows[at:at + self.page], "cursor": str(at + self.page) if len(rows) > at + self.page else ""})


def run(fake):
    db = sqlite3.connect(":memory:")
    db.executescript(scout.SCHEMA)
    asyncio.run(scout.download(db, httpx.MockTransport(fake), NOW))
    return db, {r["category"]: r for r in scout.report(db)["rows"]}


def test_fair_markets_show_no_edge(monkeypatch):
    """The first version was never tested like this, and it saw +3 to +8c in fair markets."""
    monkeypatch.setattr(scout, "fee", lambda *a: 0.0)
    _, rows = run(FairKalshi(1))
    assert set(rows) == {"GAME", "EARLY", "BYDATE"} and rows["BYDATE"]["open"] > 20
    for r in rows.values():
        assert r["events"] > 100 and r["low"] < 0 < r["high"] and r["verdict"] != "PASS", r


def test_a_real_edge_still_shows(monkeypatch):
    monkeypatch.setattr(scout, "fee", lambda *a: 0.0)
    _, rows = run(FairKalshi(2, gift=.10))
    assert sum(r["each"] * r["events"] for r in rows.values()) / sum(r["events"] for r in rows.values()) == pytest.approx(.10, abs=.03)


def test_finds_the_very_first_fill_even_when_pages_are_full():
    """Kalshi lists the newest trades first and cuts off the oldest, so a full page must not be trusted."""
    fake = FairKalshi(3, events=40, page=7)
    c = scout.Client(httpx.MockTransport(fake))

    async def go():
        for tk, m in fake.ms.items():
            at = max(m["end"] - 3.5 * DAY, NOW - 39 * DAY)
            want = next((q for q in reversed(fake.tr[tk]) if q[0] >= at and scout.resting(t(q[2], round(q[1], 6)))), None)
            got = await scout.first_fill(c, tk, at, min(m["end"], NOW))
            assert (got and got[0]) == (want and pytest.approx(want[0], abs=.001)), tk
        await c.close()
    asyncio.run(go())


def test_a_second_run_does_not_ask_again():
    fake = FairKalshi(4, events=30)
    db, _ = run(fake)
    before, rows = fake.calls, db.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    asyncio.run(scout.download(db, httpx.MockTransport(fake), NOW))
    assert fake.calls - before == 2 + 3 * 3 and db.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == rows > 0


def test_a_series_with_too_many_markets_gets_a_shorter_window(monkeypatch):
    monkeypatch.setattr(scout, "PAGES", 3)
    fake = FairKalshi(5, events=300, page=60)
    c = scout.Client(httpx.MockTransport(fake))
    ms, since = asyncio.run(scout.list_markets(c, "GAME", NOW - 40 * DAY, NOW))
    assert since > NOW - 40 * DAY and ms
    assert all(at >= since for _, at in scout.plan(ms, "GAME", since, NOW))
    monkeypatch.setattr(scout, "PAGES", 1)
    assert asyncio.run(scout.list_markets(c, "BYDATE", NOW - 40 * DAY, NOW)) is None


def test_the_table_reads_well():
    db, _ = run(FairKalshi(6, events=60))
    text = scout.show(scout.report(db))
    assert "GAME" in text and "Nothing passed" in text and "Open" in text


def test_markets_that_move_together_are_not_extra_proof():
    """40 lucky or unlucky days with 100 markets each are 40 results, not 4,000."""
    r = random.Random(3)
    luck = [r.choice((.4, -.4)) for _ in range(40)]
    s = scout.summary([(d * 86400 + 50000 + i, luck[d]) for d in range(40) for i in range(100)])
    assert (s["high"] - s["low"]) / 2 > .15
    apart = scout.summary([(i * 86400 + 50000, r.choice((.4, -.4))) for i in range(4000)])
    assert (apart["high"] - apart["low"]) / 2 < .025
