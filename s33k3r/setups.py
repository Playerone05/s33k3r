"""Chart setups from 1-minute bars, written as exact rules so the report card can test them.

These are our own mechanical readings of public descriptions (no code copied, and the originals leave
room for judgement, so treat them as "inspired by"):

* joovier: Joovier's Gems "Hybrid Superscalp": 1-minute Heikin Ashi candles and a 100 EMA. Longs only
  when the last swing low formed above the EMA and price is above it; then 2+ clean pullback candles
  (bearish, no upper wick), then a high-volume doji → UP. Shorts are the mirror image → DOWN.
* icc: Trades by Sci's ICC (Indication, Correction, Continuation) on 5-minute bars. Indication: a close
  breaks the last swing high (or low). Correction: price comes back to that level. Continuation: a bar
  closes back beyond it in the original direction → trade that way. Optional 1-hour filter: only when the
  last finished hour moved the same way.

Each function returns events: (time the setup was known, "YES"/"NO", short reason), oldest first.
A 15-minute Kalshi window has no stops or targets, so a setup just picks the side for the current window.
"""
from __future__ import annotations

from bisect import bisect_right

from .indicators import ema

NAMES = {"joovier": "Joovier superscalp", "icc": "ICC", "sr_break": "S/R break",
         "sr_bounce": "S/R bounce", "breakout": "Breakout", "revert": "Mean reversion"}


def heikin_ashi(bars: list[dict]) -> list[tuple[float, float, float, float]]:
    out: list[tuple[float, float, float, float]] = []
    for b in bars:
        c = (b["o"] + b["h"] + b["l"] + b["c"]) / 4
        o = (out[-1][0] + out[-1][3]) / 2 if out else (b["o"] + b["c"]) / 2
        out.append((o, max(b["h"], o, c), min(b["l"], o, c), c))
    return out


def joovier(bars: list[dict], ema_len: int = 100, min_pullback: int = 2, doji_body: float = 0.25,
            vol_mult: float = 1.5, vol_n: int = 20, wick_tol: float = 0.05) -> list[tuple]:
    """bars: finished 1-minute bars {t, o, h, l, c, v}, oldest first."""
    n = len(bars)
    if n <= ema_len:
        return []
    ha = heikin_ashi(bars)
    e = ema([b["c"] for b in bars], ema_len)
    hs, ls, vs = [b["h"] for b in bars], [b["l"] for b in bars], [b["v"] or 0 for b in bars]
    last_low = last_high = None              # (price, EMA there) of the latest confirmed swing
    bear_run = bull_run = 0                  # clean pullback candles in a row
    out = []
    for i in range(n):
        j = i - 2                            # a swing needs 2 bars on each side
        if j >= 2:
            if ls[j] < min(ls[j - 2:j]) and ls[j] <= min(ls[j + 1:i + 1]):
                last_low = (ls[j], e[j])
            if hs[j] > max(hs[j - 2:j]) and hs[j] >= max(hs[j + 1:i + 1]):
                last_high = (hs[j], e[j])
        o, h, l, c = ha[i]
        rng = h - l
        if i >= ema_len and rng > 0:
            avg_v = sum(vs[i - vol_n:i]) / vol_n
            if abs(c - o) <= doji_body * rng and avg_v > 0 and vs[i] >= vol_mult * avg_v:
                t = bars[i]["t"] + 60
                if bear_run >= min_pullback and last_low and last_low[0] > last_low[1] and bars[i]["c"] > e[i]:
                    out.append((t, "YES", f"doji after {bear_run} clean red candles, above 100 EMA"))
                elif bull_run >= min_pullback and last_high and last_high[0] < last_high[1] and bars[i]["c"] < e[i]:
                    out.append((t, "NO", f"doji after {bull_run} clean green candles, below 100 EMA"))
        clean_bear = rng > 0 and c < o and h - o <= wick_tol * rng       # red, no upper wick
        clean_bull = rng > 0 and c > o and o - l <= wick_tol * rng       # green, no lower wick
        bear_run = bear_run + 1 if clean_bear else 0
        bull_run = bull_run + 1 if clean_bull else 0
    return out


def resample(bars: list[dict], secs: int) -> list[dict]:
    """Bigger bars from 1-minute ones; only complete bars (every minute present)."""
    groups: dict[int, list[dict]] = {}
    for b in bars:
        groups.setdefault(int(b["t"]) // secs * secs, []).append(b)
    out = []
    for t in sorted(groups):
        g = groups[t]
        if len(g) == secs // 60:
            out.append({"t": t, "o": g[0]["o"], "h": max(x["h"] for x in g), "l": min(x["l"] for x in g),
                        "c": g[-1]["c"], "v": sum(x["v"] or 0 for x in g)})
    return out


def icc(bars: list[dict], tf: int = 300, max_bars: int = 12, use_htf: bool = True) -> list[tuple]:
    b = resample(bars, tf)
    hours = resample(bars, 3600)
    h_end = [x["t"] + 3600 for x in hours]

    def hour_bias(t: float) -> str | None:
        k = bisect_right(h_end, t) - 1           # last hour finished by t
        if k < 1:
            return None
        return "up" if hours[k]["c"] > hours[k - 1]["c"] else "down"

    out = []
    sh = sl = None                               # latest unbroken swing high / low
    st: dict | None = None                       # current setup in progress
    for i, x in enumerate(b):
        j = i - 2
        if j >= 2:
            if b[j]["h"] > max(y["h"] for y in b[j - 2:j]) and b[j]["h"] >= max(y["h"] for y in b[j + 1:i + 1]):
                sh = b[j]["h"]
            if b[j]["l"] < min(y["l"] for y in b[j - 2:j]) and b[j]["l"] <= min(y["l"] for y in b[j + 1:i + 1]):
                sl = b[j]["l"]
        t = x["t"] + tf
        if st:
            st["age"] += 1
            up = st["dir"] == "up"
            if st["age"] > max_bars or (x["c"] < st["stop"] if up else x["c"] > st["stop"]):
                st = None                                                   # too old, or the idea failed
            elif st["phase"] == "indicated" and (x["l"] <= st["level"] if up else x["h"] >= st["level"]):
                st["phase"] = "corrected"
            elif st["phase"] == "corrected" and (x["c"] > st["level"] and x["c"] > x["o"] if up
                                                 else x["c"] < st["level"] and x["c"] < x["o"]):
                bias = hour_bias(t)
                if not use_htf or bias == st["dir"]:
                    out.append((t, "YES" if up else "NO",
                                f"broke {'above' if up else 'below'} {st['level']:,.0f}, pulled back, "
                                f"continued{' with the 1H trend' if use_htf else ''}"))
                st = None
        if sh is not None and x["c"] > sh and not (st and st["dir"] == "up"):
            st = {"dir": "up", "level": sh, "stop": sl if sl is not None else x["l"], "phase": "indicated", "age": 0}
            sh = None
        elif sl is not None and x["c"] < sl and not (st and st["dir"] == "down"):
            st = {"dir": "down", "level": sl, "stop": sh if sh is not None else x["h"], "phase": "indicated", "age": 0}
            sl = None
    return out


def _pivots(bars, left=3, right=3):
    """Confirmed pivot highs and lows (TradingView style, pivot length 3). Each is (index, price),
    confirmed only `right` bars later, so it is usable at bars[i + right]."""
    his, los = [], []
    for i in range(left, len(bars) - right):
        h, l = bars[i]["h"], bars[i]["l"]
        if h >= max(bars[j]["h"] for j in range(i - left, i + right + 1)):
            his.append((i, h))
        if l <= min(bars[j]["l"] for j in range(i - left, i + right + 1)):
            los.append((i, l))
    return his, los


def sr_break(bars, left=3, right=3, buf=0.0003):
    """Price closes beyond the latest confirmed support/resistance pivot: trade the break through it."""
    his, los = _pivots(bars, left, right)
    hi_at = {i + right: p for i, p in his}       # pivot becomes known `right` bars after it forms
    lo_at = {i + right: p for i, p in los}
    res = lob = None
    out = []
    for i, b in enumerate(bars):
        if i in hi_at:
            res = hi_at[i]
        if i in lo_at:
            lob = lo_at[i]
        t = b["t"] + 60
        if res and b["c"] > res * (1 + buf):
            out.append((t, "YES", f"broke above resistance {res:,.0f}"))
            res = None
        elif lob and b["c"] < lob * (1 - buf):
            out.append((t, "NO", f"broke below support {lob:,.0f}"))
            lob = None
    return out


def sr_bounce(bars, left=3, right=3, tol=0.0008):
    """Price reaches a support/resistance pivot and turns away from it: trade the bounce back."""
    his, los = _pivots(bars, left, right)
    hi_at = {i + right: p for i, p in his}
    lo_at = {i + right: p for i, p in los}
    res = lob = None
    out = []
    for i, b in enumerate(bars):
        if i in hi_at:
            res = hi_at[i]
        if i in lo_at:
            lob = lo_at[i]
        t = b["t"] + 60
        green, red = b["c"] > b["o"], b["c"] < b["o"]
        if lob and green and b["l"] <= lob * (1 + tol) and b["c"] > lob:
            out.append((t, "YES", f"bounced off support {lob:,.0f}"))
        elif res and red and b["h"] >= res * (1 - tol) and b["c"] < res:
            out.append((t, "NO", f"turned down at resistance {res:,.0f}"))
    return out


def breakout(bars, lookback=15, buf=0.0004):
    """Close breaks the high or low of the last `lookback` minutes: go with the break."""
    out = []
    for i in range(lookback, len(bars)):
        window = bars[i - lookback:i]
        hi, lo = max(x["h"] for x in window), min(x["l"] for x in window)
        c, t = bars[i]["c"], bars[i]["t"] + 60
        if c > hi * (1 + buf):
            out.append((t, "YES", f"broke the {lookback}-min high"))
        elif c < lo * (1 - buf):
            out.append((t, "NO", f"broke the {lookback}-min low"))
    return out


def revert(bars, window=20, k=1.8):
    """Price stretched far from its recent average: fade it, betting it pulls back by settlement."""
    out = []
    for i in range(window, len(bars)):
        closes = [x["c"] for x in bars[i - window:i]]
        mean = sum(closes) / window
        var = sum((x - mean) ** 2 for x in closes) / window
        sd = var ** 0.5
        if sd <= 0:
            continue
        c, t = bars[i]["c"], bars[i]["t"] + 60
        z = (c - mean) / sd
        if z >= k:
            out.append((t, "NO", f"{z:.1f} std above its {window}-min average, fading"))
        elif z <= -k:
            out.append((t, "YES", f"{z:.1f} std below its {window}-min average, fading"))
    return out


SETUPS = {"joovier": joovier, "icc": icc, "sr_break": sr_break, "sr_bounce": sr_bounce,
          "breakout": breakout, "revert": revert}



def events(name: str, bars: list[dict]) -> list[tuple]:
    return SETUPS[name](bars)


def latest(evts: list[tuple], t: float) -> tuple | None:
    """The newest setup known by time t."""
    k = bisect_right([e[0] for e in evts], t) - 1 if evts else -1
    return evts[k] if k >= 0 else None


class Lookup:
    """Fast 'latest setup known by t' for the report card (events are sorted)."""

    def __init__(self, evts: list[tuple]):
        self.evts, self.ts = evts, [e[0] for e in evts]

    def at(self, t: float) -> tuple | None:
        k = bisect_right(self.ts, t) - 1
        return self.evts[k] if k >= 0 else None
