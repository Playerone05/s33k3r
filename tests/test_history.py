"""End-to-end: downloader + report card against a fake Kalshi and Coinbase."""
import asyncio
import json
import math
import random
from datetime import datetime, timezone

import httpx

from s33k3r import history, report
from s33k3r.model import fair_prob_yes

NOW = 1_796_000_400.0                      # a 15-minute boundary
CUTOFF = NOW - 2 * 86400                   # older windows live in the archive
SIG = 9e-5


def btc_price(t: int) -> float:
    """Deterministic random walk by minute."""
    rnd = random.Random(t // 60)
    base = 92_000 * math.exp(0.002 * math.sin(t / 5000))
    return base * (1 + rnd.gauss(0, 0.0006))


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


def make_windows(days):
    out = []
    close = NOW
    while close > NOW - days * 86400:
        open_ = close - 900
        strike = btc_price(int(open_ - 60))
        final = btc_price(int(close - 60))
        out.append({"ticker": f"KXBTC15M-{int(close)}", "open_time": iso(open_), "close_time": iso(close),
                    "status": "finalized", "result": "yes" if final >= strike else "no",
                    "floor_strike": strike, "yes_bid_dollars": "0", "yes_ask_dollars": "0"})
        close -= 900
    return out


WINDOWS = make_windows(4)
calls = {"hist_400": 0, "live_pages": 0}


def handler(req: httpx.Request) -> httpx.Response:
    u, q = req.url, dict(req.url.params)
    path = u.path
    if u.host == "api.exchange.coinbase.com":
        s = int(datetime.fromisoformat(q["start"]).timestamp())
        e = int(datetime.fromisoformat(q["end"]).timestamp())
        rows = []
        for t in range(s, e + 1, 60):
            c = btc_price(t)
            rows.append([t, c * 0.9998, c * 1.0002, btc_price(t - 60), c, 3.0])
        return httpx.Response(200, json=list(reversed(rows)))
    if path.endswith("/historical/cutoff"):
        return httpx.Response(200, json={"market_settled_ts": iso(CUTOFF)})
    if path.endswith("/historical/markets"):
        if "min_close_ts" in q:            # pretend the archive rejects this filter
            calls["hist_400"] += 1
            return httpx.Response(400, json={"error": "bad filter"})
        ms = [m for m in WINDOWS if datetime.fromisoformat(m["close_time"].replace("Z", "+00:00")).timestamp() < CUTOFF]
        return httpx.Response(200, json={"markets": ms, "cursor": ""})
    if path.endswith("/markets"):
        ms = [m for m in WINDOWS if datetime.fromisoformat(m["close_time"].replace("Z", "+00:00")).timestamp() >= CUTOFF]
        page = int(q.get("cursor") or 0)
        calls["live_pages"] += 1
        chunk = ms[page * 100:(page + 1) * 100]
        nxt = str(page + 1) if (page + 1) * 100 < len(ms) else ""
        return httpx.Response(200, json={"markets": chunk, "cursor": nxt})
    if path.endswith("/markets/candlesticks"):           # batch: many tickers at once
        calls["batch"] = calls.get("batch", 0) + 1
        tks = q["market_tickers"].split(",")
        assert len(tks) <= 15
        out = []
        for tk in tks:
            close = int(tk.rsplit("-", 1)[1])
            sub = httpx.Request("GET", f"https://x/series/S/markets/{tk}/candlesticks",
                                params={"start_ts": close - 900, "end_ts": close}, headers={"x-sub": "1"})
            out.append({"market_ticker": tk, "candlesticks": json.loads(handler(sub).content)["candlesticks"]})
        return httpx.Response(200, json={"markets": out})
    if path.endswith("/candlesticks"):
        if "x-sub" not in req.headers:
            calls["single"] = calls.get("single", 0) + 1
        s, e = int(q["start_ts"]), int(q["end_ts"])
        close, strike = e, btc_price(int(s - 60))
        cs = []
        for end in range(s + 60, e + 1, 60):
            spot = btc_price(end - 60)
            p = fair_prob_yes(spot, strike, SIG, close - end)
            mid = min(max(p + random.Random(end).gauss(0, 0.05), 0.02), 0.98)
            cs.append({"end_period_ts": end,
                       "yes_bid": {"close_dollars": f"{mid - 0.01:.4f}"},
                       "yes_ask": {"close_dollars": f"{mid + 0.01:.4f}"},
                       "price": {"close_dollars": f"{mid:.4f}"}, "volume_fp": "12.00"})
        return httpx.Response(200, json={"ticker": path.split("/")[-2], "candlesticks": cs})
    return httpx.Response(404)


def test_download_and_report(tmp_path, monkeypatch):
    calls.clear(); calls.update(hist_400=0, live_pages=0)          # other test files reuse this fake server
    db_path = tmp_path / "h.db"
    monkeypatch.setattr(report.config, "DB_PATH", db_path)
    res = asyncio.run(history.run(days=3, transport=httpx.MockTransport(handler), db_path=db_path, now=NOW))
    assert res["windows"] == 288 - 1 or res["windows"] == 288      # 3 days of 15-min windows
    assert res["quoted"] == res["windows"]
    assert calls["hist_400"] >= 1 and calls["live_pages"] >= 2     # archive fallback + paging used
    assert calls["batch"] >= 3                                     # recent windows use bounded batches
    assert calls["single"] <= 100                                  # only the ~96 archived ones one by one

    # re-running fills nothing new and doesn't duplicate
    res2 = asyncio.run(history.run(days=3, transport=httpx.MockTransport(handler), db_path=db_path, now=NOW))
    assert res2 == res

    db = history.connect(db_path)
    per = db.execute("SELECT COUNT(*) FROM hist_quotes WHERE ticker=(SELECT MAX(ticker) FROM hist_quotes)").fetchone()[0]
    assert per == 14                                                # every minute, 14 to 1 min left
    rows = report.build_rows(db)
    rep = report.summarize(rows)
    assert rep["windows"] > 250
    cp = {c["left"]: c for c in rep["checkpoints"]}
    assert cp[60]["n_quoted"] > 250 and cp[60]["ours_h2h"] < 0.25   # better than a coin flip late
    assert rep["trades"]["all"]["n"] > 0 and rep["verdict"]
    json.dumps(rep)  # serializable
    report.print_report(rep)


def test_long_range_only_fetches_prices_where_windows_exist(tmp_path):
    db_path = tmp_path / "long.db"
    asked = []

    def spy(req):
        if req.url.host == "api.exchange.coinbase.com":
            asked.append(datetime.fromisoformat(req.url.params["start"]).timestamp())
        return handler(req)

    asyncio.run(history.run(days=3650, transport=httpx.MockTransport(spy), db_path=db_path, now=NOW))
    first_open = min(datetime.fromisoformat(m["open_time"].replace("Z", "+00:00")).timestamp() for m in WINDOWS)
    assert asked and min(asked) >= first_open - 7200 - 60      # not 10 years of prices


def test_batch_refused_falls_back_to_one_by_one(tmp_path):
    def no_batch(req):
        if req.url.path.endswith("/markets/candlesticks"):
            return httpx.Response(403, json={"error": "nope"})
        return handler(req)
    db_path = tmp_path / "nb.db"
    res = asyncio.run(history.run(days=1, transport=httpx.MockTransport(no_batch), db_path=db_path, now=NOW))
    assert res["windows"] >= 95 and res["quoted"] == res["windows"]


def test_price_scale_dollars_vs_cents():
    assert history._close_of({"close_dollars": "0.5600"}, "close") == 0.56
    assert history._close_of({"close": 56}, "close") == 0.56                  # cents
    assert history._close_of({"close": 0.56}, "close") == 0.56                # archive: already dollars
    assert history._close_of({"close": "0.56"}, "close") == 0.56
    assert history._close_of({"close": 1}, "close") == 0.01


def test_repair_rounds_saved_too_small(tmp_path):
    db = history.connect(tmp_path / "r.db")
    db.executemany("INSERT INTO hist_quotes VALUES (?,?,?,?,?,?)", [
        ("BAD", 300, 0.0055, 0.0057, 0.0056, 5), ("BAD", 120, 0.0080, 0.0082, None, 5),
        ("OK", 300, 0.55, 0.57, 0.56, 5), ("LATE", 60, 0.0, 0.01, 0.01, 5), ("LATE", 300, 0.40, 0.42, None, 1),
        ("BAD1", 300, 0.0060, 0.0062, None, 3), ("BAD1", 60, 0.0099, 0.01, 0.01, 3)])   # $1.00 broke into exactly 1¢
    assert history.fix_price_scale(db) == 2
    got = {(r[0], r[1]): (round(r[2], 4), round(r[3], 4)) for r in db.execute("SELECT * FROM hist_quotes")}
    assert got[("BAD", 300)] == (0.55, 0.57) and got[("OK", 300)] == (0.55, 0.57)
    assert got[("BAD1", 60)] == (0.99, 1.0)
    assert got[("LATE", 60)] == (0.0, 0.01)                                     # a real 1¢ quote is left alone
    assert history.fix_price_scale(db) == 0                                     # running again changes nothing
