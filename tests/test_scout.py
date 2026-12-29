import asyncio
import random
import sqlite3
import time

import httpx
import pytest

from s33k3r import scout


def t(side, yes, n=10):
    return {"ts": 0, "yes_price": yes, "count": n, "side": side, "id": "x"}


def test_scores_the_resting_side():
    r = scout.score([t("yes", .40)], "no", 0, .07)                  # taker bought YES at 40, the order bought NO at 60
    assert (r["maker_n"], r["maker_each"]) == (1, pytest.approx(.40))
    assert r["taker_each"] == pytest.approx(-.40 - .017)
    assert scout.score([t("no", .70)], "no", 0, .07)["maker_each"] == pytest.approx(-.70)   # the order bought YES at 70 and lost
    assert scout.score([t("yes", .70), t("no", .99)], "yes", 0, .07)["maker_n"] == 0        # 30c and 99c are outside the rule


def test_no_money_appears_from_nowhere():
    rnd = random.Random(1)
    for _ in range(200):
        r = scout.score([t(rnd.choice(("yes", "no")), round(rnd.uniform(.03, .97), 2))], rnd.choice(("yes", "no")), 0, 0)
        if r["maker_n"]:
            assert r["maker_each"] + r["taker_each"] == pytest.approx(0)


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


def test_download_then_report_counts_an_event_once():
    now, seen = time.time(), []
    iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 86400))

    def reply(req):
        p, q = req.url.path, req.url.params
        seen.append(p)
        if p.endswith("/historical/cutoff"):
            return httpx.Response(200, json={"market_settled_ts": "2026-01-01T00:00:00Z"})
        if p.endswith("/series"):
            return httpx.Response(200, json={"series": [
                {"ticker": "KXSONG", "category": "Entertainment", "fee_type": "quadratic", "fee_multiplier": 1, "volume_fp": "9"},
                {"ticker": "KXFLAT", "category": "Entertainment", "fee_type": "flat", "fee_multiplier": 1, "volume_fp": "99"}]})
        if p.endswith("/markets"):
            assert q["series_ticker"] == "KXSONG" and q["status"] == "settled"
            return httpx.Response(200, json={"markets": [
                {"ticker": f"S-{i}", "event_ticker": "S", "result": "no", "volume_fp": "5", "settlement_ts": iso} for i in range(3)]
                + [{"ticker": "EMPTY", "event_ticker": "E", "result": "no", "volume_fp": "0"}]})
        return httpx.Response(200, json={"trades": [
            {"created_time": iso, "yes_price_dollars": "0.30", "count_fp": "5", "taker_outcome_side": "yes", "trade_id": "1"},
            {"created_time": iso, "yes_price_dollars": "0.10", "count_fp": "5", "taker_outcome_side": "yes", "trade_id": "2", "is_block_trade": True}]})

    db = sqlite3.connect(":memory:")
    db.executescript(scout.SCHEMA)
    asyncio.run(scout.download(db, httpx.MockTransport(reply), now))
    rep = scout.report(db)
    assert [(r["category"], r["events"], r["markets"]) for r in rep["rows"]] == [("Entertainment", 1, 2)]
    assert rep["rows"][0]["each"] == pytest.approx(.30)
    n = len(seen)
    asyncio.run(scout.download(db, httpx.MockTransport(reply), now))              # a second run doesn't read them again
    assert not any(p.endswith("/trades") for p in seen[n:])
    assert "Entertainment" in scout.show(rep) and "Nothing passed" in scout.show(rep)
