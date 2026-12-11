"""Watch-mode engine: polls prices and Kalshi, prices the live window,
records everything, and keeps a state snapshot for the dashboard."""
from __future__ import annotations

import asyncio
import statistics
import time
from collections import deque

from . import config
from .feeds import make_feeds
from . import indicators
from .model import edge, fair_prob_yes, sigma_from_closes
from .store import Store


class Engine:
    def __init__(self) -> None:
        self.feeds = make_feeds()
        self.store = Store(config.DB_PATH)
        self.samples: deque[tuple[float, float]] = deque(maxlen=3000)  # (ts, btc)
        self.sources: dict[str, float] = {}
        self.price_ts = 0.0
        self.kalshi_ts = 0.0
        self.sigma: float | None = None
        self.candles: list[dict] = []
        self.market: dict | None = None
        self.strike: float | None = None
        self.strike_source = ""
        self.series: list[list[float | None]] = []  # [secs_in, p_fair, kalshi_mid, btc]
        self.last_tick: dict = {}
        self.errors: dict[str, str] = {}
        self._tasks: list[asyncio.Task] = []
        self._last_signal = ""

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        loops = (self._price_loop, self._candle_loop, self._kalshi_loop, self._settle_loop)
        self._tasks = [asyncio.create_task(self._guard(f)) for f in loops]

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await self.feeds.close()

    async def _guard(self, fn) -> None:
        """Keep a loop alive through network errors."""
        name = fn.__name__.strip("_")
        while True:
            try:
                await fn()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self.errors[name] = f"{type(e).__name__}: {e}"[:200]
                await asyncio.sleep(3)

    # ---------------------------------------------------------------------- loops
    async def _price_loop(self) -> None:
        while True:
            prices = await self.feeds.btc_prices()
            if prices:
                self.sources = prices
                self.samples.append((time.time(), statistics.median(prices.values())))
                self.price_ts = time.time()
                self.errors.pop("price_loop", None)
            else:
                self.errors["price_loop"] = "no exchange answered"
            await asyncio.sleep(config.PRICE_POLL_SECS)

    async def _candle_loop(self) -> None:
        """1-minute candles for volatility and chart indicators."""
        while True:
            candles = await self.feeds.minute_candles(120)
            if candles:
                self.candles = candles
                s = sigma_from_closes([c["c"] for c in candles[:-1]][-60:])  # finished bars
                if s:
                    self.sigma = max(s, config.SIGMA_FLOOR)
                self.errors.pop("candle_loop", None)
            await asyncio.sleep(15)

    async def _kalshi_loop(self) -> None:
        while True:
            markets = await self.feeds.open_markets()
            now = time.time()
            live = [m for m in markets
                    if m["open_ts"] and m["close_ts"] and m["open_ts"] <= now < m["close_ts"]]
            live.sort(key=lambda m: m["close_ts"])
            if live:
                await self._on_market(live[0])
                self.kalshi_ts = now
                self.errors.pop("kalshi_loop", None)
            else:
                self.market = None
                self.errors["kalshi_loop"] = "no open KXBTC15M window right now"
            await asyncio.sleep(config.KALSHI_POLL_SECS)

    async def _settle_loop(self) -> None:
        while True:
            for ticker in self.store.unsettled(time.time() - 5):
                m = await self.feeds.market(ticker)
                if m and m.get("result") in ("yes", "no"):
                    self.store.set_window(ticker, result=m["result"])
            await asyncio.sleep(30)

    # -------------------------------------------------------------------- pricing
    def _avg_between(self, a: float, b: float) -> float | None:
        xs = [p for t, p in self.samples if a <= t < b]
        return statistics.fmean(xs) if xs else None

    async def _resolve_strike(self, m: dict) -> None:
        if m["floor_strike"]:
            self.strike, self.strike_source = m["floor_strike"], "kalshi"
            return
        own = self._avg_between(m["open_ts"] - 60, m["open_ts"])
        if own:
            self.strike, self.strike_source = own, "recorded avg"
            return
        try:
            cb = await self.feeds.minute_close_at(m["open_ts"] - 60)
        except Exception:  # noqa: BLE001
            cb = None
        if cb:
            self.strike, self.strike_source = cb, "coinbase 1m (approx)"

    async def _on_market(self, m: dict) -> None:
        new = self.market is None or self.market["ticker"] != m["ticker"]
        self.market = m
        if new:
            self.strike, self.strike_source, self.series = None, "", []
            self._last_signal = ""
        before = (self.strike, self.strike_source)
        if self.strike is None or (m["floor_strike"] and self.strike_source != "kalshi"):
            await self._resolve_strike(m)
        if new or (self.strike, self.strike_source) != before:
            self.store.upsert_window({**m, "strike": self.strike, "strike_source": self.strike_source})
        self._tick()

    def _tick(self) -> None:
        m, now = self.market, time.time()
        if not m:
            return
        secs_left = m["close_ts"] - now
        btc = self.samples[-1][1] if self.samples else None
        obs = self._avg_between(m["close_ts"] - 60, now) if secs_left < 60 else None

        p = None
        if btc and self.strike and self.sigma:
            p = fair_prob_yes(btc, self.strike, self.sigma, secs_left, obs)

        mid = None
        if m["yes_bid"] is not None and m["yes_ask"] is not None:
            mid = (m["yes_bid"] + m["yes_ask"]) / 2
        e_yes = edge(p, m["yes_ask"], config.FEE_CONTRACTS, config.FEE_RATE) if p is not None else None
        e_no = edge(1 - p, m["no_ask"], config.FEE_CONTRACTS, config.FEE_RATE) if p is not None else None

        stale = (now - self.price_ts > config.STALE_SECS) or p is None
        if stale:
            signal = "STALE"
        elif not (config.MIN_SECS_LEFT <= secs_left <= config.MAX_SECS_LEFT):
            signal = "WAIT"
        elif e_yes is not None and e_yes >= config.MIN_EDGE and (e_no is None or e_yes >= e_no):
            signal = "YES"
        elif e_no is not None and e_no >= config.MIN_EDGE:
            signal = "NO"
        else:
            signal = "NO TRADE"

        if signal in ("YES", "NO") and signal != self._last_signal:
            self.store.bump_signals(m["ticker"])
        self._last_signal = signal

        # checkpoints for the scoreboard (first tick at/after 5m and 1m left)
        if p is not None and mid is not None:
            row = next((w for w in self.store.recent_windows(3) if w["ticker"] == m["ticker"]), None)
            if row:
                if secs_left <= 300 and row["p_5m"] is None:
                    self.store.set_window(m["ticker"], p_5m=p, mkt_5m=mid)
                if secs_left <= 60 and row["p_1m"] is None:
                    self.store.set_window(m["ticker"], p_1m=p, mkt_1m=mid)

        ind = indicators.compute(self.candles, btc, m["open_ts"], self.strike, self.sigma, secs_left)
        self.series.append([round(900 - secs_left, 1), p, mid, btc])
        self.last_tick = {
            "ts": now, "ticker": m["ticker"], "secs_left": secs_left, "btc": btc,
            "btc_sources": self.sources, "strike": self.strike, "sigma": self.sigma,
            "p_fair": p, "yes_bid": m["yes_bid"], "yes_ask": m["yes_ask"],
            "no_bid": m["no_bid"], "no_ask": m["no_ask"],
            "yes_ask_size": m["yes_ask_size"], "no_ask_size": m["no_ask_size"],
            "edge_yes": e_yes, "edge_no": e_no, "signal": signal, "ind": ind,
        }
        self.store.add_tick(self.last_tick)

    # ---------------------------------------------------------------------- views
    def state(self) -> dict:
        now = time.time()
        m = self.market
        t = dict(self.last_tick) if m else {}
        if m:
            t["secs_left"] = max(m["close_ts"] - now, 0)
        return {
            "mode": "SIM" if config.SIM else "WATCH",
            "now": now,
            "market": m,
            "tick": t,
            "strike_source": self.strike_source,
            "mid": ((m["yes_bid"] + m["yes_ask"]) / 2) if m and m["yes_bid"] is not None
                   and m["yes_ask"] is not None else None,
            "series": self.series[-500:],
            "price_age": now - self.price_ts if self.price_ts else None,
            "kalshi_age": now - self.kalshi_ts if self.kalshi_ts else None,
            "errors": self.errors,
            "settings": {"min_edge": config.MIN_EDGE, "fee_rate": config.FEE_RATE,
                         "min_secs_left": config.MIN_SECS_LEFT,
                         "max_secs_left": config.MAX_SECS_LEFT},
        }

    def chart(self) -> dict:
        m = self.market
        out = indicators.chart_payload(
            self.candles, list(self.samples)[-200:],
            m["open_ts"] if m else None, m["close_ts"] if m else None, self.strike)
        since = out["bars"][0]["time"] if out["bars"] else time.time() - 7200
        out["odds"] = self.store.minute_odds(since)
        return out

    def history(self) -> dict:
        return {"windows": self.store.recent_windows(12), "score": self.store.scoreboard()}
