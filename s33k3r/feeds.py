"""Data sources: coin spot price from several exchanges, and Kalshi 15-minute quotes.

All endpoints here are public and need no API keys.
The CF Benchmarks index that settles KXBTC15M is built from several
exchanges, so we take the median of the ones we can reach as a stand-in.
"""
from __future__ import annotations

import asyncio
import math
import random
import statistics
import time
from datetime import datetime, timezone

import httpx

from . import config

UA = {"User-Agent": "s33k3r/0.1 (watch mode)"}


def parse_ts(s: str | None) -> float | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def _num(x) -> float | None:
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _price(m: dict, key: str) -> float | None:
    """Kalshi prices: prefer the `<key>_dollars` string field, fall back to cents."""
    v = _num(m.get(f"{key}_dollars"))
    if v is not None:
        return v
    c = _num(m.get(key))
    return c / 100 if c is not None else None


def market_view(m: dict) -> dict:
    """Trim a Kalshi market object down to what the bot uses."""
    yb, ya, nb, na = (_price(m, k) for k in ("yes_bid", "yes_ask", "no_bid", "no_ask"))
    # A zero ask means nobody is offering; treat as missing.
    ya = ya if ya and ya > 0 else None
    na = na if na and na > 0 else None
    return {
        "ticker": m.get("ticker"),
        "title": m.get("title") or m.get("yes_sub_title") or "",
        "open_ts": parse_ts(m.get("open_time")),
        "close_ts": parse_ts(m.get("close_time")),
        "status": m.get("status"),
        "result": m.get("result") or "",
        "floor_strike": _num(m.get("floor_strike")),
        "yes_bid": yb, "yes_ask": ya, "no_bid": nb, "no_ask": na,
        "yes_ask_size": _num(m.get("yes_ask_size_fp")),
        "no_ask_size": _num(m.get("no_ask_size_fp")),
        "volume": _num(m.get("volume_fp") or m.get("volume")),
    }


# --------------------------------------------------------------------------- real
class LiveFeeds:
    @staticmethod
    def exchanges() -> dict:
        y = config.SYMBOLS
        return {
            "coinbase": (f"https://api.exchange.coinbase.com/products/{y['coinbase']}/ticker",
                         lambda j: j["price"]),
            "kraken": (f"https://api.kraken.com/0/public/Ticker?pair={y['kraken']}",
                       lambda j: next(iter(j["result"].values()))["c"][0]),
            "bitstamp": (f"https://www.bitstamp.net/api/v2/ticker/{y['bitstamp']}/", lambda j: j["last"]),
            "gemini": (f"https://api.gemini.com/v1/pubticker/{y['gemini']}", lambda j: j["last"]),
        }

    def __init__(self) -> None:
        self.http = httpx.AsyncClient(timeout=5.0, headers=UA)
        self.EXCHANGES = self.exchanges()

    async def close(self) -> None:
        await self.http.aclose()

    async def _one(self, name: str) -> tuple[str, float | None]:
        url, pick = self.EXCHANGES[name]
        try:
            r = await self.http.get(url)
            r.raise_for_status()
            return name, _num(pick(r.json()))
        except Exception:
            return name, None

    async def btc_prices(self) -> dict[str, float]:
        res = await asyncio.gather(*(self._one(n) for n in self.EXCHANGES))
        return {n: p for n, p in res if p}

    async def candles(self, granularity: int = 60, n: int = 300) -> list[dict]:
        """Recent Coinbase candles (60 / 300 / 900 s), oldest first. The last one is still forming."""
        r = await self.http.get(
            f"https://api.exchange.coinbase.com/products/{config.SYMBOLS['coinbase']}/candles",
            params={"granularity": granularity})
        r.raise_for_status()
        rows = sorted(r.json(), key=lambda row: row[0])[-n:]
        return [{"t": float(t), "l": float(lo), "h": float(hi), "o": float(o),
                 "c": float(c), "v": float(v)} for t, lo, hi, o, c, v in rows]

    async def minute_close_at(self, ts: float) -> float | None:
        """Coinbase 1-minute close for the minute starting at `ts` (fallback strike)."""
        start = datetime.fromtimestamp(ts, timezone.utc).isoformat()
        end = datetime.fromtimestamp(ts + 60, timezone.utc).isoformat()
        r = await self.http.get(
            f"https://api.exchange.coinbase.com/products/{config.SYMBOLS['coinbase']}/candles",
            params={"granularity": 60, "start": start, "end": end})
        r.raise_for_status()
        rows = r.json()
        return float(rows[0][4]) if rows else None

    async def open_markets(self) -> list[dict]:
        r = await self.http.get(f"{config.KALSHI_API}/markets",
                                params={"series_ticker": config.SERIES, "status": "open",
                                        "limit": 20})
        r.raise_for_status()
        return [market_view(m) for m in r.json().get("markets", [])]

    async def market(self, ticker: str) -> dict | None:
        r = await self.http.get(f"{config.KALSHI_API}/markets/{ticker}")
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return market_view(r.json().get("market", {}))


# ---------------------------------------------------------------------------- sim
class SimFeeds:
    """Fake BTC + fake Kalshi windows on the real 15-minute clock.

    Lets you check the dashboard without network access: S33K3R_SIM=1.
    """

    def __init__(self) -> None:
        self.px = {"btc": 92_000.0, "eth": 3_200.0, "sol": 140.0, "xrp": 2.1, "doge": 0.15}.get(config.COIN, 100.0)
        self.last = time.time()
        self.sigma = 9e-5
        self.hist: list[tuple[float, float]] = []
        self.results: dict[str, str] = {}

    async def close(self) -> None:
        pass

    def _step(self) -> None:
        now = time.time()
        dt = max(now - self.last, 0.0)
        self.px *= math.exp(random.gauss(0, self.sigma * math.sqrt(dt)))
        self.last = now
        self.hist.append((now, self.px))
        self.hist = [h for h in self.hist if h[0] > now - 3600]

    async def btc_prices(self) -> dict[str, float]:
        self._step()
        return {n: self.px * (1 + random.gauss(0, 2e-5)) for n in ("coinbase", "kraken", "bitstamp")}

    async def candles(self, granularity: int = 60, n: int = 300) -> list[dict]:
        ones = await self._minute_candles(max(n * granularity // 60, 300))
        if granularity == 60:
            return ones[-n:]
        out: list[dict] = []
        for c in ones:
            t = c["t"] // granularity * granularity
            if out and out[-1]["t"] == t:
                b = out[-1]
                b["h"], b["l"], b["c"], b["v"] = max(b["h"], c["h"]), min(b["l"], c["l"]), c["c"], b["v"] + c["v"]
            else:
                out.append({**c, "t": t})
        return out[-n:]

    async def _minute_candles(self, minutes: int = 300) -> list[dict]:
        """Fake history ending at the current price, plus real sim ticks per minute."""
        now_min = time.time() // 60 * 60
        if not hasattr(self, "_back"):
            px, back = self.px, []
            for _ in range(900):
                back.append(px)
                px *= math.exp(random.gauss(0, self.sigma * math.sqrt(60)))
            self._back = list(reversed(back))  # oldest first, ends near start price
            self._back_end = now_min
        out = []
        for i, c in enumerate(self._back):
            t = self._back_end - (len(self._back) - i) * 60
            prev = self._back[i - 1] if i else c
            hi, lo = max(c, prev), min(c, prev)
            out.append({"t": t, "o": prev, "h": hi * (1 + random.uniform(0, 3e-4)),
                        "l": lo * (1 - random.uniform(0, 3e-4)), "c": c, "v": random.uniform(5, 40)})
        by_min: dict[float, list[float]] = {}
        for t, p in self.hist:
            by_min.setdefault(t // 60 * 60, []).append(p)
        for t in sorted(by_min):
            ps = by_min[t]
            out.append({"t": t, "o": ps[0], "h": max(ps), "l": min(ps), "c": ps[-1],
                        "v": random.uniform(5, 40)})
        return out[-minutes:]

    async def minute_close_at(self, ts: float) -> float | None:
        before = [p for t, p in self.hist if ts <= t < ts + 60]
        return statistics.fmean(before) if before else None

    def _ticker(self, close_ts: float) -> str:
        d = datetime.fromtimestamp(close_ts, timezone.utc)
        return f"SIM-{d:%y%b%d%H%M}".upper()

    async def open_markets(self) -> list[dict]:
        now = time.time()
        close_ts = (now // 900 + 1) * 900
        open_ts = close_ts - 900
        from .model import fair_prob_yes  # local import to avoid a cycle
        strike = getattr(self, "_strike", {}).get(close_ts)
        if strike is None:
            self._strike = {close_ts: self.px}
            strike = self.px
        p = fair_prob_yes(self.px, strike, self.sigma, close_ts - now)
        mid = min(max(p + random.gauss(0, 0.04), 0.02), 0.98)
        ya, na = round(mid + 0.01, 2), round(1 - mid + 0.01, 2)
        return [{
            "ticker": self._ticker(close_ts), "title": "SIM: BTC up in next 15 mins?",
            "open_ts": open_ts, "close_ts": close_ts, "status": "active", "result": "",
            "floor_strike": strike, "yes_bid": round(1 - na, 2), "yes_ask": ya,
            "no_bid": round(1 - ya, 2), "no_ask": na, "yes_ask_size": 250.0,
            "no_ask_size": 250.0, "volume": 1000.0,
        }]

    async def market(self, ticker: str) -> dict | None:
        for close_ts, strike in getattr(self, "_strike", {}).items():
            if self._ticker(close_ts) == ticker and time.time() > close_ts:
                last = [p for t, p in self.hist if close_ts - 60 <= t < close_ts]
                res = "yes" if (statistics.fmean(last) if last else self.px) >= strike else "no"
                return {"ticker": ticker, "result": res, "status": "finalized"}
        return {"ticker": ticker, "result": "", "status": "closed"}


def make_feeds():
    return SimFeeds() if config.SIM else LiveFeeds()
