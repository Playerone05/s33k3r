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


def merge_live(candles: list[dict], samples: list[tuple[float, float]]) -> list[dict]:
    """Coinbase 1-min candles with the current minute rebuilt from our live
    multi-exchange samples, so the last bar moves every couple of seconds."""
    bars = [dict(c) for c in candles]
    if not samples:
        return bars
    last_t = samples[-1][0] // 60 * 60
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
                  open_ts: float | None, close_ts: float | None, strike: float | None) -> dict:
    bars = merge_live(candles, samples)
    ts = [int(b["t"]) for b in bars]
    closes = [b["c"] for b in bars]

    def line(vals):
        return [{"time": t, "value": round(v, 2)} for t, v in zip(ts, vals) if v is not None]

    e9, e21 = ema(closes, 9), ema(closes, 21)
    up, mid, lo = [], [], []
    for i in range(len(closes)):
        if i + 1 < 20:
            up.append(None); mid.append(None); lo.append(None)
            continue
        w = closes[i - 19:i + 1]
        m = sum(w) / 20
        sd = math.sqrt(sum((x - m) ** 2 for x in w) / 20)
        up.append(m + 2 * sd); mid.append(m); lo.append(m - 2 * sd)

    vw: list[float | None] = []
    pv = vv = 0.0
    for b in bars:
        if open_ts and b["t"] >= open_ts and b["v"] > 0:
            pv += (b["h"] + b["l"] + b["c"]) / 3 * b["v"]
            vv += b["v"]
        vw.append(pv / vv if (open_ts and b["t"] >= open_ts and vv) else None)

    return {
        "bars": [{"time": int(b["t"]), "open": b["o"], "high": b["h"], "low": b["l"],
                  "close": b["c"]} for b in bars],
        "ema9": line(e9), "ema21": line(e21),
        "bb_upper": line(up), "bb_mid": line(mid), "bb_lower": line(lo),
        "vwap": line(vw),
        "rsi": [{"time": t, "value": round(v, 1)} for t, v in zip(ts, rsi_series(closes)) if v is not None],
        "strike": strike, "open_ts": open_ts, "close_ts": close_ts,
    }
