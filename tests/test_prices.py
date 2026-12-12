"""Price sources for coins that aren't on Coinbase (BNB, HYPE), and the fallback order."""
import asyncio

import httpx

from s33k3r import config, prices

T0 = 1_796_000_400  # minute-aligned


def fake(req: httpx.Request) -> httpx.Response:
    u, q = req.url, dict(req.url.params)
    if u.host == "api.binance.us" and u.path.endswith("/klines"):
        s = int(q["startTime"]) // 1000
        return httpx.Response(200, json=[[(s + 60 * i) * 1000, "600", "601", "599", str(600 + i), "5",
                                          0, 0, 0, 0, 0, 0] for i in range(3)])
    if u.host == "api.binance.us":
        return httpx.Response(200, json={"price": "601.5"})
    if u.host == "api.kucoin.com" and "candles" in u.path:
        s = int(q["startAt"])        # newest first: time, open, close, high, low, volume, turnover
        return httpx.Response(200, json={"data": [[str(s + 60 * i), "30", str(30 + i), "31", "29", "7", "1"]
                                                  for i in reversed(range(3))]})
    if u.host == "api.kucoin.com":
        return httpx.Response(200, json={"data": {"price": "30.10"}})
    if u.host == "api.hyperliquid.xyz":
        import json
        body = json.loads(req.content)
        if body["type"] == "allMids":
            return httpx.Response(200, json={"HYPE": "30.2", "BTC": "92000"})
        s = body["req"]["startTime"]
        return httpx.Response(200, json=[{"t": s + 60_000 * i, "o": "30", "h": "31", "l": "29",
                                          "c": str(30 + i), "v": "3"} for i in range(3)])
    return httpx.Response(503)          # kraken etc. "down": should just be skipped


def run(coro):
    return asyncio.run(coro)


def test_bnb_uses_binance_us_candles_and_spot():
    config.use_coin("bnb")
    try:
        async def go():
            async with httpx.AsyncClient(transport=httpx.MockTransport(fake)) as h:
                name, bars = await prices.candles_range(h, T0, T0 + 120)
                spot = await prices.spot(h)
                return name, bars, spot
        name, bars, spot = run(go())
        assert name == "binanceus" and [b["c"] for b in bars] == [600, 601, 602]
        assert spot["binanceus"] == 601.5 and "kraken" not in spot      # failing source skipped
    finally:
        config.use_coin("btc")


def test_hype_kucoin_order_and_hyperliquid_spot():
    config.use_coin("hype")
    try:
        async def go():
            async with httpx.AsyncClient(transport=httpx.MockTransport(fake)) as h:
                return await prices.candles_range(h, T0, T0 + 120), await prices.spot(h)
        (name, bars), spot = run(go())
        assert name == "kucoin"
        assert [b["t"] for b in bars] == [T0, T0 + 60, T0 + 120]        # re-sorted oldest first
        assert bars[1]["c"] == 31 and bars[1]["h"] == 31 and bars[1]["l"] == 29
        assert spot["hyperliquid"] == 30.2 and spot["kucoin"] == 30.10
    finally:
        config.use_coin("btc")


def test_falls_back_when_first_source_fails():
    def kucoin_down(req):
        if req.url.host in ("api.kucoin.com", "www.okx.com"):
            return httpx.Response(403)
        return fake(req)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(kucoin_down)) as h:
            return await prices.candles_range(h, T0, T0 + 120, [("kucoin", "HYPE-USDT"), ("okx", "HYPE-USDT"),
                                                                  ("hyperliquid", "HYPE")])
    name, bars = run(go())
    assert name == "hyperliquid" and len(bars) == 3


def test_retries_rate_limit_then_succeeds():
    calls = {"n": 0}

    def flaky(req):
        calls["n"] += 1
        return httpx.Response(429) if calls["n"] < 3 else fake(req)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(flaky)) as h:
            return await prices.candles_range(h, T0, T0 + 120, [("binanceus", "BNBUSD")])
    name, bars = run(go())
    assert name == "binanceus" and len(bars) == 3 and calls["n"] == 3


def test_aggregate_to_5m():
    ones = [{"t": T0 + 60 * i, "o": i, "h": i + 1, "l": i - 1, "c": i, "v": 1} for i in range(10)]
    fives = prices.aggregate(ones, 300)
    assert len(fives) == 2 and fives[0]["o"] == 0 and fives[0]["c"] == 4 and fives[0]["h"] == 5
    assert fives[0]["v"] == 5
