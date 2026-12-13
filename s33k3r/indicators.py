"""Chart indicators on 1-minute BTC candles.

These are context for the person watching. The bot's BUY calls still come
only from the price model; indicators are recorded on every tick so the
backtest phase can test whether any of them actually add an edge.
"""
from __future__ import annotations

import math


def ema(values: list[float], n: int) -> list[float]:
    if not values:
        return []
    k = 2 / (n + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def rsi(closes: list[float], n: int = 14) -> float | None:
    """Wilder's RSI."""
    if len(closes) < n + 1:
        return None
    gains, losses = [], []
    for a, b in zip(closes, closes[1:]):
        d = b - a
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    ag = sum(gains[:n]) / n
    al = sum(losses[:n]) / n
    for g, l in zip(gains[n:], losses[n:]):
        ag = (ag * (n - 1) + g) / n
        al = (al * (n - 1) + l) / n
    if al == 0:
        return 100.0 if ag > 0 else 50.0
    return 100 - 100 / (1 + ag / al)


def bollinger_pct_b(closes: list[float], n: int = 20, k: float = 2.0) -> tuple[float | None, float | None]:
    """(%B, band width as % of price). %B 0 = lower band, 1 = upper band."""
    if len(closes) < n:
        return None, None
    w = closes[-n:]
    mid = sum(w) / n
    sd = math.sqrt(sum((x - mid) ** 2 for x in w) / n)
    if sd == 0:
        return 0.5, 0.0
    upper, lower = mid + k * sd, mid - k * sd
    return (closes[-1] - lower) / (upper - lower), (upper - lower) / mid * 100


def vwap(candles: list[dict], since_ts: float) -> float | None:
    rows = [c for c in candles if c["t"] >= since_ts and c["v"] > 0]
    vol = sum(c["v"] for c in rows)
    if not vol:
        return None
    return sum((c["h"] + c["l"] + c["c"]) / 3 * c["v"] for c in rows) / vol


def compute(candles: list[dict], live: float | None, window_open_ts: float | None,
            strike: float | None, sigma: float | None, secs_left: float | None) -> dict:
    """All indicators for the current moment. `candles` oldest first, 1-minute."""
    closes = [c["c"] for c in candles]
    if live and closes:
        closes = closes[:-1] + [live]  # latest bar is still forming: use live price
    out: dict = {}
    if len(closes) >= 2:
        e9, e21 = ema(closes, 9), ema(closes, 21)
        out["ema9"], out["ema21"] = e9[-1], e21[-1]
        out["ema9_slope"] = e9[-1] - e9[-4] if len(e9) >= 4 else None  # $ over ~3 min
        out["trend"] = "up" if e9[-1] > e21[-1] else "down"
    out["rsi"] = rsi(closes)
    out["pct_b"], out["bb_width"] = bollinger_pct_b(closes)
    now = closes[-1] if closes else None
    out["mom_1m"] = now - closes[-2] if len(closes) >= 2 else None
    out["mom_5m"] = now - closes[-6] if len(closes) >= 6 else None
    out["vwap"] = vwap(candles, window_open_ts) if window_open_ts else None
    out["vs_vwap"] = (now - out["vwap"]) if (now and out["vwap"]) else None
    out["vol_hr_pct"] = sigma * math.sqrt(3600) * 100 if sigma else None
    # How many "typical moves" BTC is from the strike, for the time left
    if now and strike and sigma and secs_left and secs_left > 0:
        horizon = max(secs_left - 40, secs_left / 3)
        out["z"] = math.log(now / strike) / (sigma * math.sqrt(horizon))
        out["typical_move"] = now * sigma * math.sqrt(horizon)
    else:
        out["z"] = out["typical_move"] = None
    return out


# ---------------------------------------------------------------- chart series
def rsi_series(closes: list[float], n: int = 14) -> list[float | None]:
    out: list[float | None] = [None] * len(closes)
    if len(closes) < n + 1:
        return out
    d = [b - a for a, b in zip(closes, closes[1:])]
    ag = sum(max(x, 0) for x in d[:n]) / n
    al = sum(max(-x, 0) for x in d[:n]) / n

    def val(g: float, l: float) -> float:
        return (100.0 if g > 0 else 50.0) if l == 0 else 100 - 100 / (1 + g / l)

    out[n] = val(ag, al)
    for i in range(n, len(d)):
        ag = (ag * (n - 1) + max(d[i], 0)) / n
        al = (al * (n - 1) + max(-d[i], 0)) / n
        out[i + 1] = val(ag, al)
    return out


def trend_of(closes: list[float], flat: float = 0.00005) -> str | None:
    """EMA 9 against EMA 21: "up", "down", or "flat" when they're within 0.005% of each other."""
    if len(closes) < 21:
        return None
    e9, e21 = ema(closes, 9)[-1], ema(closes, 21)[-1]
    if abs(e9 - e21) <= flat * closes[-1]:
        return "flat"
    return "up" if e9 > e21 else "down"


def macd_series(closes: list[float], fast: int = 12, slow: int = 26, sig: int = 9):
    if not closes:
        return [], [], []
    line = [a - b for a, b in zip(ema(closes, fast), ema(closes, slow))]
    signal = ema(line, sig)
    hist = [a - b for a, b in zip(line, signal)]
    warm = slow  # hide the warm-up where EMAs haven't settled
    blank = lambda xs: [None] * min(warm, len(xs)) + xs[warm:]  # noqa: E731
    return blank(line), blank(signal), blank(hist)


def chop_series(bars: list[dict], n: int = 14) -> list[float | None]:
    """Choppiness index: ~62+ = sideways chop, ~38- = trending."""
    out: list[float | None] = [None] * len(bars)
    trs = []
    for i, b in enumerate(bars):
        pc = bars[i - 1]["c"] if i else b["c"]
        trs.append(max(b["h"] - b["l"], abs(b["h"] - pc), abs(b["l"] - pc)))
        if i >= n:
            w = bars[i - n + 1:i + 1]
            rng = max(x["h"] for x in w) - min(x["l"] for x in w)
            s = sum(trs[i - n + 1:i + 1])
            if rng > 0 and s > 0:
                out[i] = 100 * math.log10(s / rng) / math.log10(n)
    return out


def bollinger_series(closes: list[float], n: int = 20, k: float = 2.0):
    up, mid, lo = [], [], []
    for i in range(len(closes)):
        if i + 1 < n:
            up.append(None); mid.append(None); lo.append(None)
            continue
        w = closes[i - n + 1:i + 1]
        m = sum(w) / n
        sd = math.sqrt(sum((x - m) ** 2 for x in w) / n)
        up.append(m + k * sd); mid.append(m); lo.append(m - k * sd)
    return up, mid, lo


def volume_profile(bars: list[dict], bins: int = 36, value_area: float = 0.70) -> dict | None:
    """Volume by price over the bars given. POC = busiest price, VAH/VAL = edges of
    the band holding 70% of volume around it."""
    bars = [b for b in bars if b.get("v")]
    if len(bars) < 5:
        return None
    lo, hi = min(b["l"] for b in bars), max(b["h"] for b in bars)
    if hi <= lo:
        return None
    step = (hi - lo) / bins
    vol = [0.0] * bins
    for b in bars:  # spread each bar's volume evenly across its range
        a = int((b["l"] - lo) / step)
        z = min(int((b["h"] - lo) / step), bins - 1)
        share = b["v"] / (z - a + 1)
        for i in range(a, z + 1):
            vol[i] += share
    poc = max(range(bins), key=lambda i: vol[i])
    total, inside, a, z = sum(vol), vol[poc], poc, poc
    while inside < value_area * total and (a > 0 or z < bins - 1):
        down = vol[a - 1] if a > 0 else -1
        up = vol[z + 1] if z < bins - 1 else -1
        if up >= down:
            z += 1; inside += up
        else:
            a -= 1; inside += down
    return {"lo": lo, "step": step, "vol": [round(v, 4) for v in vol],
            "poc": lo + (poc + 0.5) * step, "vah": lo + (z + 1) * step, "val": lo + a * step}


def cone(spot: float | None, sigma: float | None, now: float, close_ts: float, step: int) -> dict:
    """Where BTC is likely to be between now and the close: 68% and 95% bands.
    One point per bar from the current bar to the bar where the window closes."""
    out = {"t": [], "u68": [], "l68": [], "u95": [], "l95": []}
    if not (spot and sigma and close_ts and close_ts > now):
        return out
    t0 = int(now // step * step)
    t = t0
    while t <= close_ts:
        dt = 0.0 if t == t0 else min(t - now, close_ts - now)
        sd = sigma * math.sqrt(max(dt, 0.0))
        out["t"].append(t)
        for k, up, lo in ((1.0, "u68", "l68"), (1.96, "u95", "l95")):
            out[up].append(round(spot * math.exp(k * sd), 2))
            out[lo].append(round(spot * math.exp(-k * sd), 2))
        t += step
    return out


def merge_live(candles: list[dict], samples: list[tuple[float, float]], period: int = 60) -> list[dict]:
    """Exchange candles with the current bar rebuilt from our live multi-exchange
    samples, so the last bar moves every couple of seconds."""
    bars = [dict(c) for c in candles]
    if not samples:
        return bars
    last_t = samples[-1][0] // period * period
    cur = [p for t, p in samples if t >= last_t]
    if not cur:
        return bars
    if bars and bars[-1]["t"] == last_t:
        b = bars[-1]
        b["h"], b["l"], b["c"] = max(b["h"], *cur), min(b["l"], *cur), cur[-1]
    elif not bars or bars[-1]["t"] < last_t:
        bars.append({"t": last_t, "o": cur[0], "h": max(cur), "l": min(cur), "c": cur[-1], "v": 0.0})
    return bars


def chart_payload(candles: list[dict], samples: list[tuple[float, float]],
                  open_ts: float | None, close_ts: float | None, strike: float | None,
                  period: int = 60, sigma: float | None = None, now: float | None = None,
                  profile_bars: int = 120) -> dict:
    bars = merge_live(candles, samples, period)
    ts = [int(b["t"]) for b in bars]
    closes = [b["c"] for b in bars]

    def line(vals, nd=2):
        return [{"time": t, "value": round(v, nd)} for t, v in zip(ts, vals) if v is not None]

    up, mid, lo = bollinger_series(closes)
    vw: list[float | None] = []
    pv = vv = 0.0
    for b in bars:  # VWAP of the current window
        if open_ts and b["t"] >= open_ts // period * period and b["v"] > 0:
            pv += (b["h"] + b["l"] + b["c"]) / 3 * b["v"]
            vv += b["v"]
        vw.append(pv / vv if (open_ts and b["t"] >= open_ts // period * period and vv) else None)
    m_line, m_sig, m_hist = macd_series(closes)
    window_start = int(open_ts // period * period) if open_ts else None

    return {
        "period": period,
        "bars": [{"time": int(b["t"]), "open": b["o"], "high": b["h"], "low": b["l"], "close": b["c"]} for b in bars],
        "volume": [{"time": int(b["t"]), "value": round(b["v"], 4), "up": b["c"] >= b["o"]} for b in bars],
        "ema9": line(ema(closes, 9)), "ema21": line(ema(closes, 21)),
        "bb_upper": line(up), "bb_mid": line(mid), "bb_lower": line(lo),
        "vwap": line(vw),
        "rsi": line(rsi_series(closes), 1),
        "macd": line(m_line), "macd_signal": line(m_sig), "macd_hist": line(m_hist),
        "chop": line(chop_series(bars), 1),
        "profile": volume_profile(bars[-profile_bars:]),
        "cone": cone(closes[-1] if closes else None, sigma, now or (ts[-1] if ts else 0), close_ts, period)
                if close_ts else None,
        "window_start": window_start,
        "strike": strike, "open_ts": open_ts, "close_ts": close_ts,
    }
