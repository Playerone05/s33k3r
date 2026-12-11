import sqlite3

from s33k3r import indicators as ind
from s33k3r import rules
from s33k3r.paper import PaperBook, fee_total

BASE = {"p": 0.6, "secs_left": 300, "yes_bid": 0.48, "yes_ask": 0.50, "no_ask": 0.52,
        "edge_yes": 0.08, "edge_no": -0.15, "ind": {"trend": "down", "rsi": 80}}


def test_defaults_and_basic_signal():
    r = dict(rules.DEFAULTS)
    assert rules.evaluate(r, BASE)[0] == "YES"
    assert rules.evaluate(r, {**BASE, "stale": True})[0] == "STALE"
    assert rules.evaluate(r, {**BASE, "secs_left": 890})[0] == "WAIT"
    assert rules.evaluate(r, {**BASE, "edge_yes": 0.01})[0] == "NO TRADE"


def test_filters_block_with_reasons():
    r = {**rules.DEFAULTS, "trend_filter": True}
    sig, notes = rules.evaluate(r, BASE)
    assert sig == "NO TRADE" and "trend is down" in notes[0]
    r = {**rules.DEFAULTS, "rsi_filter": True}
    assert "RSI 80" in rules.evaluate(r, BASE)[1][0]
    r = {**rules.DEFAULTS, "sides": "no"}
    assert "turned off" in rules.evaluate(r, BASE)[1][0]
    r = {**rules.DEFAULTS, "max_price": 0.45}
    assert "outside" in rules.evaluate(r, BASE)[1][0]
    r = {**rules.DEFAULTS, "max_spread": 0.01}
    assert "spread" in rules.evaluate(r, BASE)[1][0]


def test_clean_enforces_types_and_limits():
    r = rules.clean({"min_edge": "0.9", "contracts": 5.7, "sides": "sideways", "paper": 0,
                     "min_price": 0.8, "max_price": 0.2, "junk": 1}, dict(rules.DEFAULTS))
    assert r["min_edge"] == 0.5 and r["contracts"] == 5 and r["sides"] == "both" and r["paper"] is False
    assert r["min_price"] == 0.2 and r["max_price"] == 0.8 and "junk" not in r


def test_paper_open_settle_and_stats():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    book = PaperBook(db)
    r = {**rules.DEFAULTS, "contracts": 10, "max_trades_per_window": 1}
    tick = {"yes_ask": 0.40, "no_ask": 0.62, "p_fair": 0.55, "secs_left": 300,
            "edge_yes": 0.13, "edge_no": -0.2, "btc": 92000}
    assert book.open(r, "W1", 1000, "YES", tick)
    assert book.open(r, "W1", 1000, "YES", tick) is None          # one per window
    assert book.open(r, "W2", 1900, "NO", tick)
    assert book.open({**r, "paper": False}, "W3", 2800, "YES", tick) is None
    s = book.summary(100, {"W1": {"YES": 0.45, "NO": 0.55}})
    assert len(s["open"]) == 2 and s["trades"] == 0
    w1 = next(o for o in s["open"] if o["ticker"] == "W1")
    assert abs(w1["unrealized"] - (10 * 0.05 - fee_total(0.40, 10))) < 1e-9
    book.settle("W1", "yes")
    book.settle("W2", "yes")
    s = book.summary(100)
    win = 10 * 0.60 - fee_total(0.40, 10)
    loss = -10 * 0.62 - fee_total(0.62, 10)
    assert s["trades"] == 2 and s["wins"] == 1
    assert abs(s["realized"] - round(win + loss, 2)) < 1e-9 and abs(s["equity"] - (100 + s["realized"])) < 1e-9


def test_fee_total_matches_table():
    assert fee_total(0.5, 100) == 1.75 and fee_total(0.5, 1) == 0.02


def test_macd_chop_profile_cone():
    closes = [100 + i * 0.5 for i in range(60)]
    line, sig, hist = ind.macd_series(closes)
    assert line[-1] > 0 and line[0] is None
    bars = [{"t": i * 60, "o": c, "h": c + 1, "l": c - 1, "c": c, "v": 1.0} for i, c in enumerate(closes)]
    chop = ind.chop_series(bars)
    assert chop[-1] is not None and chop[-1] < 50                     # steady trend = low chop
    flat = [{"t": i * 60, "o": 100, "h": 101, "l": 99, "c": 100 + (i % 2), "v": 1.0} for i in range(60)]
    assert ind.chop_series(flat)[-1] > 60                              # sideways = high chop
    prof = ind.volume_profile(bars)
    assert prof["val"] <= prof["poc"] <= prof["vah"]
    c = ind.cone(100.0, 1e-4, 1000.0, 1900.0, 60)
    assert c["t"][0] == 960 and c["t"][-1] == 1860 + 0 or c["t"][-1] <= 1900
    assert c["u95"][-1] > c["u68"][-1] > 100 > c["l68"][-1] > c["l95"][-1]


def test_merge_live_higher_timeframe():
    cs = [{"t": 0, "o": 1, "h": 2, "l": 0.5, "c": 1.5, "v": 1}]
    m = ind.merge_live(cs, [(120, 3.0), (200, 1.0)], period=300)
    assert m[-1]["h"] == 3.0 and m[-1]["c"] == 1.0 and len(m) == 1
