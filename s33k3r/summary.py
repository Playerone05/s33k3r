"""Plain-English read of the current window: what someone looking at the chart
is seeing, and what the numbers mean. Rule-based, so it's instant and free."""
from __future__ import annotations

from datetime import datetime


def _usd(x: float) -> str:
    return f"${abs(x):,.0f}" if abs(x) >= 100 else f"${abs(x):,.2f}"


def _clock(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%-I:%M")


def _mmss(s: float) -> str:
    s = max(int(s), 0)
    return f"{s // 60}:{s % 60:02d}"


def build(state: dict) -> dict:
    m, t = state.get("market"), state.get("tick") or {}
    if not m or not t.get("btc"):
        return {"headline": "Waiting for data", "bias": "none",
                "points": [{"title": "No live window yet",
                            "text": "The bot hasn't got a current KXBTC15M window and BTC price yet. "
                                    "Give it a few seconds, or check the red error line at the bottom."}]}

    ind = t.get("ind") or {}
    btc, strike, left = t["btc"], t.get("strike"), t.get("secs_left") or 0
    p, mid = t.get("p_fair"), state.get("mid")
    pts: list[dict] = []

    # 1. The bet
    pts.append({"title": "The question",
                "text": f"Window {_clock(m['open_ts'])}–{_clock(m['close_ts'])}, {_mmss(left)} left. "
                        f"YES pays $1 if BTC's average over the final minute is at or above "
                        f"{('$' + format(strike, ',.2f')) if strike else 'the start price'}; NO pays if it's below."})

    # 2. Where BTC is vs the line, in "typical moves"
    z, move = ind.get("z"), ind.get("typical_move")
    if strike:
        d = btc - strike
        side = "above" if d >= 0 else "below"
        txt = f"BTC is {_usd(d)} {side} the start ({d / strike * 100:+.3f}%)."
        if z is not None and move:
            az = abs(z)
            feel = ("basically a coin flip" if az < 0.3 else
                    "leaning, but one normal move could flip it" if az < 1 else
                    "a solid cushion" if az < 2 else "very hard to flip with this little time")
            txt += (f" A typical BTC move for the time left is about {_usd(move)}, so it's "
                    f"{az:.1f} typical moves from flipping: {feel}.")
        pts.append({"title": "Price vs the line", "text": txt})

    # 3. Trend
    if ind.get("trend"):
        slope = ind.get("ema9_slope")
        s_txt = ""
        if slope is not None:
            s_txt = (f" The fast average moved {'+' if slope >= 0 else '−'}{_usd(slope)} over the last ~3 min"
                     f"{', so the trend is speeding up' if (slope > 0) == (ind['trend'] == 'up') and abs(slope) > 15 else ''}.")
        pts.append({"title": "Trend (1-min EMA 9 vs 21)",
                    "text": f"Short-term trend is {ind['trend'].upper()}: the 9-minute average is "
                            f"{'above' if ind['trend'] == 'up' else 'below'} the 21-minute average.{s_txt}"})

    # 4. Momentum
    m1, m5 = ind.get("mom_1m"), ind.get("mom_5m")
    if m1 is not None:
        txt = f"Last minute: {'+' if m1 >= 0 else '−'}{_usd(m1)}."
        if m5 is not None:
            txt += f" Last 5 minutes: {'+' if m5 >= 0 else '−'}{_usd(m5)}."
            if (m1 > 0) != (m5 > 0):
                txt += " The last minute is moving against the 5-minute move: a possible stall or reversal."
        pts.append({"title": "Momentum", "text": txt})

    # 5. RSI
    r = ind.get("rsi")
    if r is not None:
        state_txt = ("overbought: it's run up hard, and pullbacks are common from here" if r >= 70 else
                     "oversold: it's dropped hard, and bounces are common from here" if r <= 30 else
                     "leaning strong" if r >= 55 else "leaning weak" if r <= 45 else "neutral")
        pts.append({"title": f"RSI {r:.0f}", "text": f"RSI (14 × 1-min) is {state_txt}."})

    # 6. Bollinger
    pb, bw = ind.get("pct_b"), ind.get("bb_width")
    if pb is not None:
        where = ("above the upper band (stretched up)" if pb > 1 else
                 "below the lower band (stretched down)" if pb < 0 else
                 "near the upper band" if pb > 0.8 else
                 "near the lower band" if pb < 0.2 else "in the middle of its range")
        squeeze = " The bands are tight, which often comes before a bigger move." if bw is not None and bw < 0.15 else ""
        pts.append({"title": "Bollinger bands", "text": f"Price is {where} (%B {pb:.2f}).{squeeze}"})

    # 7. VWAP
    vv = ind.get("vs_vwap")
    if vv is not None:
        pts.append({"title": "VWAP (this window)",
                    "text": f"Price is {_usd(vv)} {'above' if vv >= 0 else 'below'} the volume-weighted "
                            f"average since the window opened: "
                            f"{'buyers have the upper hand so far' if vv >= 0 else 'sellers have the upper hand so far'}."})

    # 8. Volatility
    vh = ind.get("vol_hr_pct")
    if vh is not None:
        mood = "calm" if vh < 0.35 else "normal" if vh <= 0.8 else "wild"
        pts.append({"title": f"Volatility: {mood}",
                    "text": f"BTC is moving about {vh:.2f}% per hour right now. "
                            + ("Small moves matter more, so a lead is easier to hold." if mood == "calm" else
                               "Leads can disappear fast, so be careful trusting a small cushion." if mood == "wild" else
                               "Nothing unusual.")})

    # 9. Kalshi vs us
    if p is not None and mid is not None:
        gap = (p - mid) * 100
        pts.append({"title": "Kalshi vs our model",
                    "text": f"Kalshi's crowd prices YES at about {mid * 100:.0f}¢ ({mid * 100:.0f}% chance). "
                            f"Our model says {p * 100:.0f}%. "
                            + ("They roughly agree." if abs(gap) < 3 else
                               f"We think YES is {'cheap' if gap > 0 else 'expensive'} by about {abs(gap):.0f}¢ "
                               "before fees.")})

    # 10. The call
    sig = t.get("signal")
    call = {
        "YES": f"BUY YES idea: our edge after the fee is {t['edge_yes'] * 100:+.1f}¢ per contract." if t.get("edge_yes") is not None else "",
        "NO": f"BUY NO idea: our edge after the fee is {t['edge_no'] * 100:+.1f}¢ per contract." if t.get("edge_no") is not None else "",
        "NO TRADE": "No trade: neither side is cheap enough after the fee.",
        "WAIT": "Wait: the bot doesn't make calls in the first minute or the last few seconds.",
        "STALE": "No call: data is missing or old.",
    }.get(sig, "")
    if call:
        pts.append({"title": "Bot's call", "text": call})

    # Headline + bias (from distance and trend; context, not a trade signal)
    lean = 0.0
    if z is not None:
        lean += max(min(z, 2), -2)
    if ind.get("trend"):
        lean += 0.3 if ind["trend"] == "up" else -0.3
    bias = "up" if lean > 0.3 else "down" if lean < -0.3 else "neutral"
    where = "above" if strike and btc >= strike else "below"
    headline = {
        "up": f"Leaning UP: BTC {where} the start with {_mmss(left)} left",
        "down": f"Leaning DOWN: BTC {where} the start with {_mmss(left)} left",
        "neutral": (f"Coin flip: BTC near the start with {_mmss(left)} left"
                    if z is None or abs(z) < 0.3 else
                    f"Mixed: BTC {where} the start but trend {ind.get('trend', '?')}, {_mmss(left)} left"),
    }[bias]

    return {"headline": headline, "bias": bias, "points": pts,
            "note": "Indicators are context, not the bot's signal. Calls come only from the "
                    "price model. Indicators are recorded so backtests can show whether any of them help."}
