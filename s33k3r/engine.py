"""Watch-mode engine: polls prices and Kalshi, prices the live window,
records everything, and keeps a state snapshot for the dashboard."""
from __future__ import annotations

import asyncio
import statistics
import time
from collections import deque

from . import config
from .feeds import make_feeds
from . import blend, indicators, rules as rules_mod
from .model import edge, fair_prob_yes, sigma_from_closes
from .kalshi_auth import KalshiAuth
from .paper import PaperBook
from .store import Store

TIMEFRAMES = (60, 300, 900)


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
        self.tf_candles: dict[int, list[dict]] = {tf: [] for tf in TIMEFRAMES}
        self.rules = rules_mod.load()
        self.paper = PaperBook(self.store.db, config.FEE_RATE)
        self.book: dict | None = None
        self.book_ts = 0.0
        self.portfolio: dict | None = None
        if config.SIM:  # sample account so the layout can be checked without a real key
            from .portfolio import summarize
            now = time.time()
            iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))  # noqa: E731
            self.portfolio = {**summarize(
                {"balance_dollars": "84.20", "portfolio_value_dollars": "4.40"},
                {"market_positions": [{"ticker": "SIM-SAMPLE", "position_fp": "-10.00",
                                       "market_exposure_dollars": "4.4000"}]},
                [{"ticker": "SIM-SAMPLE", "outcome_side": "no", "count_fp": "10.00", "yes_price_dollars": "0.56",
                  "no_price_dollars": "0.44", "is_taker": False, "fee_cost": "0.0200", "created_time": iso(now - 300)}],
                [{"ticker": "S1", "market_result": "yes", "yes_total_cost_dollars": "4.80", "no_total_cost_dollars": "0",
                  "revenue": 1000, "fee_cost": "0.18", "settled_time": iso(now - 3600)},
                 {"ticker": "S2", "market_result": "no", "yes_total_cost_dollars": "5.10", "no_total_cost_dollars": "0",
                  "revenue": 0, "fee_cost": "0.18", "settled_time": iso(now - 7200)}], now), "sample": True}
        try:
            self.auth = None if config.SIM else KalshiAuth.from_env()
            self.auth_error = None
        except Exception as e:  # noqa: BLE001  bad key file shouldn't stop the watch bot
            self.auth, self.auth_error = None, f"{type(e).__name__}: {e}"[:200]
        self.notes: list[str] = []
        self.blend_model = blend.load_model()
        self._blend_checked = time.time()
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
        loops = (self._price_loop, self._candle_loop, self._kalshi_loop, self._settle_loop,
                 self._book_loop, self._portfolio_loop)
        self._tasks = [asyncio.create_task(self._guard(f), name=f.__name__.strip("_").replace("_loop", ""))
                       for f in loops]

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
                return                       # a loop that finishes on purpose (e.g. no API key) stays done
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self.errors[name] = f"{type(e).__name__}: {e}"[:200]
                await asyncio.sleep(30 if name == "portfolio_loop" else 3)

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
        """Candles for volatility (1m) and the chart's timeframes (1m / 5m / 15m)."""
        while True:
            for tf in TIMEFRAMES:
                try:
                    got = await self.feeds.candles(tf, 300)
                    if got:
                        self.tf_candles[tf] = got
                except Exception as e:  # noqa: BLE001
                    self.errors[f"candles_{tf // 60}m"] = f"{type(e).__name__}: {e}"[:200]
                else:
                    self.errors.pop(f"candles_{tf // 60}m", None)
            candles = self.tf_candles[60]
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
                self.errors["kalshi_loop"] = f"no open {config.SERIES} window right now"
            await asyncio.sleep(config.KALSHI_POLL_SECS)

    async def _settle_loop(self) -> None:
        while True:
            tickers = set(self.store.unsettled(time.time() - 5)) | set(self.paper.unsettled_tickers(time.time() - 5))
            for ticker in tickers:
                m = await self.feeds.market(ticker)
                if m and m.get("result") in ("yes", "no"):
                    self.store.set_window(ticker, result=m["result"])
                    self.paper.settle(ticker, m["result"])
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

        p_math = None
        if btc and self.strike and self.sigma:
            p_math = fair_prob_yes(btc, self.strike, self.sigma, secs_left, obs)

        mid = None
        if m["yes_bid"] is not None and m["yes_ask"] is not None:
            mid = (m["yes_bid"] + m["yes_ask"]) / 2

        # blended model (Kalshi price + our math + momentum…), re-read when retrained
        if now - self._blend_checked > 60:
            self.blend_model, self._blend_checked = blend.load_model(), now
        p_blend = None
        if self.blend_model and p_math is not None and mid is not None and btc:
            closes = [c["c"] for c in self.candles[:-1]][-60:] + [btc]
            p_blend = blend.live_prob(self.blend_model, secs_left, p_math, mid, m["yes_bid"], m["yes_ask"],
                                      closes, self.sigma)
        passed = bool(self.blend_model and self.blend_model.get("gate", {}).get("passed"))
        use_blend = self.rules.get("model") == "blend" and passed and p_blend is not None
        p = p_blend if use_blend else p_math
        e_yes = edge(p, m["yes_ask"], config.FEE_CONTRACTS, config.FEE_RATE) if p is not None else None
        e_no = edge(1 - p, m["no_ask"], config.FEE_CONTRACTS, config.FEE_RATE) if p is not None else None

        ind = indicators.compute(self.candles, btc, m["open_ts"], self.strike, self.sigma, secs_left)
        stale = (now - self.price_ts > config.STALE_SECS) or p is None
        signal, self.notes = rules_mod.evaluate(self.rules, {
            "stale": stale, "p": p, "secs_left": secs_left, "yes_bid": m["yes_bid"], "yes_ask": m["yes_ask"],
            "no_ask": m["no_ask"], "edge_yes": e_yes, "edge_no": e_no, "ind": ind})
        if self.rules.get("model") == "blend" and not use_blend:
            self.notes = self.notes + ["blend not used: " + ("it didn't pass its walk-forward test, using math"
                                       if self.blend_model and not passed else
                                       "no trained blend yet (run python -m s33k3r.blend), using math"
                                       if not self.blend_model else "missing inputs this tick, using math")]
        fresh = signal in ("YES", "NO") and signal != self._last_signal
        self._last_signal = signal

        # checkpoints for the scoreboard (first tick at/after 5m and 1m left)
        if p is not None and mid is not None:
            row = next((w for w in self.store.recent_windows(3) if w["ticker"] == m["ticker"]), None)
            if row:
                if secs_left <= 300 and row["p_5m"] is None:
                    self.store.set_window(m["ticker"], p_5m=p, mkt_5m=mid)
                if secs_left <= 60 and row["p_1m"] is None:
                    self.store.set_window(m["ticker"], p_1m=p, mkt_1m=mid)

        self.series.append([round(900 - secs_left, 1), p, mid, btc])
        self.last_tick = {
            "ts": now, "ticker": m["ticker"], "secs_left": secs_left, "btc": btc,
            "btc_sources": self.sources, "strike": self.strike, "sigma": self.sigma,
            "p_fair": p, "yes_bid": m["yes_bid"], "yes_ask": m["yes_ask"],
            "no_bid": m["no_bid"], "no_ask": m["no_ask"],
            "yes_ask_size": m["yes_ask_size"], "no_ask_size": m["no_ask_size"],
            "edge_yes": e_yes, "edge_no": e_no, "signal": signal, "ind": ind,
            "p_math": p_math, "p_blend": p_blend, "model_used": "blend" if use_blend else "math",
        }
        self.store.add_tick(self.last_tick)
        if fresh:
            self.store.bump_signals(m["ticker"])
            self.paper.open(self.rules, m["ticker"], m["close_ts"], signal, self.last_tick)

    def set_rules(self, new: dict) -> dict:
        self.rules = rules_mod.save(new)
        return self.rules

    # ---------------------------------------------------------------------- views
    async def _book_loop(self) -> None:
        """Record Kalshi's order book (top 10 levels each side) every few seconds."""
        while True:
            m = self.market
            if m:
                book = await self.feeds.orderbook(m["ticker"], self.auth)
                now = time.time()
                self.book, self.book_ts = book, now
                self.store.add_book(now, m["ticker"], m["close_ts"] - now, book)
                self.errors.pop("book_loop", None)
            await asyncio.sleep(config.BOOK_POLL_SECS)

    async def connect_key(self, key_id: str, pem: str) -> dict:
        """Check a pasted key with Kalshi; if it works, save it and start the account view."""
        from .kalshi_auth import KalshiAuth, save_key
        from .portfolio import Portfolio
        key_id, pem_b = (key_id or "").strip(), (pem or "").strip().encode() + b"\n"
        if not key_id or b"PRIVATE KEY" not in pem_b:
            return {"ok": False, "error": "Paste both the Key ID and the whole private key, including the "
                                          "-----BEGIN … PRIVATE KEY----- and -----END … PRIVATE KEY----- lines."}
        try:
            auth = KalshiAuth(key_id, pem_b)
        except Exception:  # noqa: BLE001
            return {"ok": False, "error": "That private key couldn't be read. Copy the whole .key/.pem file text."}
        try:
            snap = await Portfolio(auth, self.feeds.http).snapshot()
        except PermissionError:
            return {"ok": False, "error": "Kalshi rejected this key. Check that the Key ID matches the private key."}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"Couldn't reach Kalshi to check the key ({type(e).__name__}). Try again."}
        save_key(key_id, pem_b)
        self.auth, self.auth_error, self.portfolio = auth, None, snap
        if not any(t.get_name() == "portfolio" and not t.done() for t in self._tasks):
            t = asyncio.create_task(self._guard(self._portfolio_loop), name="portfolio")
            self._tasks.append(t)
        return {"ok": True, "portfolio": snap}

    def disconnect_key(self) -> dict:
        from .kalshi_auth import forget_key
        forget_key()
        self.auth, self.portfolio = None, None
        for t in self._tasks:
            if t.get_name() == "portfolio":
                t.cancel()
        return {"ok": True}

    async def _portfolio_loop(self) -> None:
        """Your real Kalshi account (read-only), if an API key is set up."""
        if not self.auth:
            return
        from .portfolio import Portfolio
        pf = Portfolio(self.auth, self.feeds.http)
        while self.auth:
            pf.auth = self.auth
            self.portfolio = await pf.snapshot()
            self.errors.pop("portfolio_loop", None)
            await asyncio.sleep(config.PORTFOLIO_POLL_SECS)

    def state(self) -> dict:
        now = time.time()
        m = self.market
        t = dict(self.last_tick) if m else {}
        if m:
            t["secs_left"] = max(m["close_ts"] - now, 0)
        return {
            "mode": "SIM" if config.SIM else "WATCH",
            "coin": config.COIN, "series_ticker": config.SERIES,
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
            "book": self.book if (self.book and time.time() - self.book_ts < 30) else None,
            "book_rows": self.store.book_rows(),
            "portfolio": self.portfolio or {"connected": False, "error": self.auth_error,
                                            "configured": bool(self.auth)},
            "settings": {**self.rules, "fee_rate": config.FEE_RATE},
            "notes": self.notes if m else [],
            "blend": {"trained": self.blend_model.get("trained"), "windows": self.blend_model.get("windows"),
                      "passed": bool(self.blend_model.get("gate", {}).get("passed"))} if self.blend_model else None,
        }

    def chart(self, tf: int = 60) -> dict:
        tf = tf if tf in TIMEFRAMES else 60
        m = self.market
        out = indicators.chart_payload(
            self.tf_candles.get(tf) or [], list(self.samples)[-600:],
            m["open_ts"] if m else None, m["close_ts"] if m else None, self.strike,
            period=tf, sigma=self.sigma, now=time.time())
        since = out["bars"][0]["time"] if out["bars"] else time.time() - 7200
        out["odds"] = self.store.minute_odds(since) if tf == 60 else []
        out["results"] = self.store.results_since(since)
        out["trades"] = self.paper.markers(since)
        return out

    def paper_state(self) -> dict:
        marks = {}
        m = self.market
        if m:
            marks[m["ticker"]] = {"YES": m["yes_bid"],
                                  "NO": (1 - m["yes_ask"]) if m["yes_ask"] is not None else None}
        return self.paper.summary(self.rules["bankroll"], marks)

    def history(self) -> dict:
        return {"windows": self.store.recent_windows(12), "score": self.store.scoreboard()}
