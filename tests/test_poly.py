import asyncio
import sqlite3
import time

import httpx
import pytest

from s33k3r import config, engine as E, feeds, poly

OPEN, CLOSE = 1798561800.0 - 900, 1798561800.0
# trimmed from the real answer, Dec 29, 2026
MARKET = {"slug": "cpc-btc-updown-15m", "endDate": "x", "assetPriceTerms": {
    "marketType": "ASSET_PRICE_MARKET_TYPE_UP_DOWN", "asset": {"assetClass": "ASSET_CLASS_CRYPTO", "symbol": "btc"},
    "indexSymbol": "BRTI", "horizon": "15m", "windowStart": poly.iso(OPEN), "windowEnd": poly.iso(CLOSE),
    "priceToBeat": {"value": "47977.53", "currency": "USD"}}}


def lv(p, q):
    return {"px": {"value": p, "currency": "USD"}, "qty": q}


BOOK = {"marketData": {"state": "MARKET_STATE_OPEN", "bids": [lv("0.8200", "792.8"), lv("0.8300", "70.59")],
                       "offers": [lv("0.8400", "1650.33"), lv("0.8500", "1073.15")]}}


def terms(**k):
    return {**MARKET, "assetPriceTerms": {**MARKET["assetPriceTerms"], **k}}


def test_match_takes_only_this_coin_and_exactly_this_round():
    assert poly.match([MARKET], "btc", OPEN, CLOSE) == {"slug": "cpc-btc-updown-15m", "beat": 47977.53, "index": "BRTI"}
    for other in (terms(asset={"symbol": "eth"}), terms(windowStart=poly.iso(CLOSE - 300)),
                  terms(marketType="ASSET_PRICE_MARKET_TYPE_RANGE"), {"slug": "x", "assetPriceTerms": None}):
        assert poly.match([other], "btc", OPEN, CLOSE) is None
    assert poly.match([terms(priceToBeat=None)], "btc", OPEN, CLOSE)["beat"] is None


def test_book_is_best_first_and_closed_markets_have_no_price():
    b = poly.parse_book(BOOK)
    assert b["bids"][0] == [0.83, 70.59] and b["asks"][0] == [0.84, 1650.33]
    assert poly.parse_book({"marketData": {**BOOK["marketData"], "state": "MARKET_STATE_HALTED"}}) == {"bids": [], "asks": []}
    assert poly.parse_book({}) == {"bids": [], "asks": []}


def row(**k):
    return {"ts": 100.0, "ticker": "T", "beat": 100.0, "strike": 100.0, "up_bid": .50, "up_ask": .51, "up_bid_size": 20,
            "up_ask_size": 30, "k_yes_bid": .50, "k_yes_ask": .51, "k_yes_ask_size": 40, "k_no_ask_size": 10, "k_age": 1.0,
            "slug": "s", "secs_left": 500, "book": "{}", **k}


def test_pair_cost_includes_both_fees_and_the_smaller_size():
    best = poly.pairs(row(k_yes_bid=.60))[0]              # UP at 51 there, DOWN at 40 here
    assert best["way"] == "UP Polymarket, DOWN Kalshi" and best["size"] == 10
    assert best["cost"] == pytest.approx(.51 + .017 + .40 + .017, abs=1e-6)
    assert all(p["cost"] > 1 for p in poly.pairs(row()))
    assert poly.pairs(row(up_bid=None, up_ask=None)) == []


def test_report_only_trusts_gaps_that_last_and_rounds_that_match():
    db = sqlite3.connect(":memory:")
    db.executescript(poly.SCHEMA)
    gap = {"k_yes_bid": .60, "k_yes_ask": .61}
    for r in (row(ts=100, **gap), row(ts=105, **gap), row(ts=110),        # lasted once, then gone
              row(ts=200, ticker="U", strike=101.0, **gap),                 # different start price: left out
              row(ts=300, ticker="V", k_age=30.0, **gap)):                 # Kalshi's price was old: left out
        db.execute(f"INSERT INTO poly VALUES ({','.join('?' * len(poly.COLS))})", [r[c] for c in poly.COLS])
    rep = poly.report(db)
    assert (rep["gaps"], rep["gaps_held"], rep["used"], rep["different_start"]) == (2, 1, 3, 1)
    assert "Too early to judge" in poly.show(rep)
    assert "Nothing recorded" in poly.show({"readings": 0})


def test_live_feed_reads_and_the_recorder_saves_beside_kalshi(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "SIM", True)
    eng = E.Engine()
    now = time.time()
    m = {"ticker": "T1", "open_ts": OPEN, "close_ts": CLOSE, "yes_bid": .80, "yes_ask": .81, "yes_ask_size": 5, "no_ask_size": 6}
    asked = []

    def reply(req):
        asked.append(req.url)
        if req.url.path.endswith("/book"):
            return httpx.Response(200, json=BOOK)
        return httpx.Response(200, json={"markets": [MARKET]})

    live = feeds.LiveFeeds()
    live.http = httpx.AsyncClient(transport=httpx.MockTransport(reply))

    async def go():
        await eng.poly.step(live, m, 47977.53, now)
        return await eng.poly.step(live, m, 47977.53, now)

    r = asyncio.run(go())
    assert (r["up_ask"], r["k_yes_ask"], r["beat"]) == (.84, .81, 47977.53) and poly.same_round(r)
    assert eng.store.db.execute("SELECT COUNT(*) FROM poly").fetchone()[0] == 2
    assert sum(not u.path.endswith("/book") for u in asked) == 1          # the big market list is read once a round
    assert all(u.host == "gateway.polymarket.us" for u in asked)


def test_no_match_looks_wider_only_once_a_round(tmp_path):
    asked = []

    class F:
        async def poly_markets(self, close_ts, wide=False):
            asked.append(wide)
            return []

    db = sqlite3.connect(":memory:")
    rec = poly.Recorder(db)
    m = {"ticker": "T", "open_ts": OPEN, "close_ts": CLOSE}
    for _ in range(3):
        rec.looked = 0
        assert asyncio.run(rec.step(F(), m, None, 0)) is None
    assert asked == [False, True, False, False] and rec.status == "no matching round found"


def test_no_call_or_grade_reads_polymarket():
    from pathlib import Path
    for f in ("rules", "calls", "proof", "blend", "strategies", "model", "grading"):
        assert "poly" not in (Path(E.__file__).parent / f"{f}.py").read_text().lower().replace("polynomial", ""), f
