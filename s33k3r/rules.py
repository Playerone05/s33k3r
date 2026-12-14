"""Signal rules: when does a pricing edge become a BUY call?

Edited from the dashboard (saved to data/rules.json) and shared by the live
bot, its call record and the report card, so all three judge the same way.
"""
from __future__ import annotations

import json

from . import config

DEFAULTS = {
    "min_edge": config.MIN_EDGE,              # $ per contract after the fee
    "min_secs_left": float(config.MIN_SECS_LEFT),
    "max_secs_left": float(config.MAX_SECS_LEFT),
    "sides": "both",                          # both | yes | no
    "min_price": 0.05,                        # skip lottery tickets…
    "max_price": 0.90,                        # …and paying 95¢ to win 5¢
    "max_spread": 0.06,                       # skip when bid/ask are far apart
    "trend_filter": False,                    # only buy the side the EMA trend agrees with
    "rsi_filter": False,                      # don't buy YES when overbought / NO when oversold
    "rsi_high": 75,
    "rsi_low": 25,
    "min_move": 0.0,                          # BTC must have moved this far from the start (0.0012 = 0.12%)
    "confirm_minutes": 0,                     # >0: the move since start AND the last N minutes must agree with the side
    "side_balance": False,                    # skip a side that already has ≥ side_balance_max of the last N signals
    "side_balance_n": 10,
    "side_balance_max": 0.80,
    "est_strike_min_edge": 0.12,              # bigger edge needed while the start price is only our estimate
    "model": "math",                          # math | blend (blend only if it passed its test)
    "watch_unproven": False,                  # blend: make calls even before it passes, clearly marked watch-only
    "entry": "edge",                          # edge | leader | fade | streak (how the side is picked)
    "streak_n": 2,                            # streak: how many past windows in a row must agree
    "setup_fresh_secs": 120,                  # joovier / icc: a chart setup counts for this long after it forms
}

ENTRIES = ("edge", "leader", "fade", "streak", "joovier", "icc", "sr_break", "sr_bounce", "breakout", "revert")

LIMITS = {
    "min_edge": (0.0, 0.5), "min_secs_left": (0, 900), "max_secs_left": (0, 900),
    "min_price": (0.01, 0.99), "max_price": (0.01, 0.99), "max_spread": (0.01, 1.0),
    "rsi_high": (50, 100), "rsi_low": (0, 50),
    "min_move": (0.0, 0.05), "confirm_minutes": (0, 10), "side_balance_n": (2, 100),
    "side_balance_max": (0.5, 1.0), "est_strike_min_edge": (0.0, 0.5),
    "streak_n": (1, 8),
    "setup_fresh_secs": (30, 900),
}


def path():
    return config.DB_PATH.parent / "rules.json"


def load() -> dict:
    try:
        return clean(json.loads(path().read_text()), dict(DEFAULTS))
    except (OSError, ValueError):
        return dict(DEFAULTS)


def _bool(v) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return bool(v)


def clean(new: dict, current: dict | None = None) -> dict:
    """Merge user input into the current rules, with types and limits enforced."""
    r = dict(current or load())
    for k, v in (new or {}).items():
        if k not in DEFAULTS:
            continue
        d = DEFAULTS[k]
        try:
            if isinstance(d, bool):
                r[k] = _bool(v)
            elif isinstance(d, (int, float)):
                v = float(v)
                lo, hi = LIMITS.get(k, (-1e18, 1e18))
                v = min(max(v, lo), hi)
                r[k] = int(v) if isinstance(d, int) else v
            elif k == "sides":
                v = str(v).lower()
                r[k] = v if v in ("both", "yes", "no") else "both"
            elif k == "entry":
                v = str(v).lower()
                r[k] = v if v in ENTRIES else "edge"
            elif k == "model":
                v = str(v).lower()
                r[k] = v if v in ("math", "blend") else "math"
            else:
                r[k] = v
        except (TypeError, ValueError):
            continue
    if r["min_secs_left"] > r["max_secs_left"]:
        r["min_secs_left"], r["max_secs_left"] = r["max_secs_left"], r["min_secs_left"]
    if r["min_price"] > r["max_price"]:
        r["min_price"], r["max_price"] = r["max_price"], r["min_price"]
    return r


def save(new: dict) -> dict:
    r = clean(new)
    path().parent.mkdir(parents=True, exist_ok=True)
    path().write_text(json.dumps(r, indent=1))
    return r


def evaluate(r: dict, c: dict) -> tuple[str, list[str]]:
    """Decide the signal for one moment.

    c: secs_left, p, yes_bid, yes_ask, no_ask, edge_yes, edge_no, stale, ind (dict), and optionally
       move (log change since the window's start price), confirm (log change over the last
       confirm_minutes), strike_est (True while the start price is our own estimate),
       recent_sides (this strategy's latest signals, newest last), prev_results (settled results of
       the windows before this one, "yes"/"no", newest last; used by the streak entry).
    r["entry"]: "edge" buys the side our model says is underpriced; "leader" buys whichever side
    Kalshi prices above 50¢; "fade" buys the side below 50¢; "streak" repeats the last results.
    Returns (signal, notes); notes say why a side with edge was blocked.
    """
    if c.get("stale") or c.get("p") is None:
        return "STALE", []
    if not (r["min_secs_left"] <= c["secs_left"] <= r["max_secs_left"]):
        return "WAIT", []
    ind = c.get("ind") or {}
    notes: list[str] = []
    move, confirm = c.get("move"), c.get("confirm")
    if r.get("min_move", 0) > 0:
        if move is None:
            return "NO TRADE", ["no start-price move data"]
        if abs(move) < r["min_move"]:
            return "NO TRADE", [f"moved {move * 100:+.2f}%, needs ≥ {r['min_move'] * 100:.2f}%"]
    need = r["min_edge"]
    if c.get("strike_est"):
        need = max(need, r.get("est_strike_min_edge", 0))
    recent = [s for s in (c.get("recent_sides") or []) if s in ("YES", "NO")][-int(r.get("side_balance_n", 10)):]
    ok: dict[str, float] = {}
    spread = (c["yes_ask"] - c["yes_bid"]) if c.get("yes_ask") is not None and c.get("yes_bid") is not None else None
    entry = r.get("entry", "edge")
    picks: list[tuple[str, float | None, float | None]] = []
    if entry == "edge":
        for side, e, price in (("YES", c.get("edge_yes"), c.get("yes_ask")),
                               ("NO", c.get("edge_no"), c.get("no_ask"))):
            if e is not None and e >= r["min_edge"]:
                picks.append((side, e, price))
    else:
        side, why = _pick_side(entry, r, c)
        if side is None:
            return "NO TRADE", [why]
        picks.append((side, c.get("edge_yes" if side == "YES" else "edge_no"),
                      c.get("yes_ask" if side == "YES" else "no_ask")))
    for side, e, price in picks:
        tag = f"{side} {e * 100:+.1f}¢" if entry == "edge" else f"{side} ({why})"
        if entry == "edge" and e < need:
            notes.append(f"{tag} skipped: start price is our estimate, needs {need * 100:+.0f}¢")
            continue
        if r["sides"] != "both" and r["sides"] != side.lower():
            notes.append(f"{tag} skipped: {side} side turned off")
            continue
        if price is None or not (r["min_price"] <= price <= r["max_price"]):
            notes.append(f"{tag} skipped: price {price * 100:.0f}¢ outside "
                         f"{r['min_price'] * 100:.0f}–{r['max_price'] * 100:.0f}¢" if price is not None
                         else f"{tag} skipped: no price")
            continue
        if spread is not None and spread > r["max_spread"] + 1e-9:
            notes.append(f"{tag} skipped: spread {spread * 100:.0f}¢ too wide")
            continue
        sign = 1 if side == "YES" else -1
        if r.get("confirm_minutes", 0) > 0:
            if move is None or confirm is None:
                notes.append(f"{tag} skipped: no momentum data")
                continue
            if sign * move <= 0:
                notes.append(f"{tag} skipped: price is on the other side of the start")
                continue
            if sign * confirm <= 0:
                notes.append(f"{tag} skipped: last {int(r['confirm_minutes'])} min went the other way")
                continue
        if r["trend_filter"] and ind.get("trend") and ind["trend"] != ("up" if side == "YES" else "down"):
            notes.append(f"{tag} skipped: trend is {ind['trend']}")
            continue
        if r["rsi_filter"] and ind.get("rsi") is not None and (
                (side == "YES" and ind["rsi"] >= r["rsi_high"]) or (side == "NO" and ind["rsi"] <= r["rsi_low"])):
            notes.append(f"{tag} skipped: RSI {ind['rsi']:.0f}")
            continue
        if (r.get("side_balance") and len(recent) >= int(r.get("side_balance_n", 10))
                and sum(1 for s in recent if s == side) / len(recent) >= r.get("side_balance_max", 0.8)):
            notes.append(f"{tag} skipped: {side} already {sum(1 for s in recent if s == side)} of last {len(recent)} signals")
            continue
        ok[side] = e if e is not None else 0.0
    if not ok:
        return "NO TRADE", notes
    return max(ok, key=ok.get), notes


def _yes_mid(c: dict) -> float | None:
    yb, ya = c.get("yes_bid"), c.get("yes_ask")
    if yb is not None and ya is not None:
        return (yb + ya) / 2
    return ya if ya is not None else (1 - c["no_ask"] if c.get("no_ask") is not None else None)


def _pick_side(entry: str, r: dict, c: dict) -> tuple[str | None, str]:
    """Side for the non-model entries. Returns (side or None, short reason)."""
    if entry in ("leader", "fade"):
        mid = _yes_mid(c)
        if mid is None:
            return None, "no Kalshi price"
        if abs(mid - 0.5) < 1e-9:
            return None, "no leader: price is exactly 50¢"
        leader = "YES" if mid > 0.5 else "NO"
        if entry == "leader":
            return leader, "leader"
        return ("NO" if leader == "YES" else "YES"), "fading the leader"
    if entry == "streak":
        n = int(r.get("streak_n", 2))
        past = [x.upper() for x in (c.get("prev_results") or []) if x in ("yes", "no")][-n:]
        if len(past) < n:
            return None, f"need the last {n} results, have {len(past)}"
        if len(set(past)) != 1:
            return None, f"last {n} windows didn't all go the same way"
        return past[0], f"last {n} went {past[0]}"
    from .setups import NAMES, SETUPS
    if entry in SETUPS:
        ev = (c.get("setups") or {}).get(entry)
        if not ev:
            return None, f"no {NAMES[entry]} setup yet"
        age = (c.get("now") or ev[0]) - ev[0]
        if age > r.get("setup_fresh_secs", 120):
            return None, f"last {NAMES[entry]} setup was {age / 60:.0f} min ago"
        return ev[1], ev[2]
    return None, f"unknown entry '{entry}'"


GRADE_CUTS = (("A", 0.06), ("B", 0.04), ("C", 0.02))


def grade(edge: float | None, agree: int = 0) -> str | None:
    """A/B/C grade for a call, from its edge after fees (the bot's expected cents per contract),
    nudged up by how many other signals agree with the side. Honest: the grade tracks expected profit."""
    if edge is None:
        return None
    score = edge + 0.012 * max(0, agree)
    for name, cut in GRADE_CUTS:
        if score >= cut:
            return name
    return "D"
