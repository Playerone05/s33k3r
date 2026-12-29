"""Trade journal: what your own settled Kalshi trades say. Read-only, worked out on this computer, sent nowhere.

A round where you ended up holding both UP and DOWN was closed early (Kalshi closes by buying the other side) or hedged.
Its profit is counted, but not in the win rate or the price table, because "which side was right" doesn't apply to it.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

from . import config

PRICES = ((0, .30, "Under 30¢"), (.30, .50, "30 to 49¢"), (.50, .70, "50 to 69¢"), (.70, .90, "70 to 89¢"), (.90, 1.01, "90¢ and up"))
HOURS = ("12 to 3 AM", "3 to 6 AM", "6 to 9 AM", "9 AM to 12 PM", "12 to 3 PM", "3 to 6 PM", "6 to 9 PM", "9 PM to 12 AM")
Z = 3.0                  # the page checks about 20 groups at once, so a 95% range would cry wolf on pure luck about once a page
SURE = 20                # fewer rounds than this says nothing either way
SOON = 30 * 60           # a round that ended within 30 minutes of a loss


def market_name(ticker: str) -> str:
    head = (ticker or "").split("-")[0]
    m = re.fullmatch(r"KX([A-Z]+)15M", head)
    if m:
        return config.COINS.get(m[1].lower(), {}).get("name", m[1]) + ", 15 min"
    return head.removeprefix("KX") or "Other"


def group(rows: list[dict]) -> dict:
    """Totals, plus how sure we can be. `verdict` is only good/bad when even a wide range (3 standard errors)
    is all on one side of zero."""
    n = len(rows)
    if not n:
        return {"n": 0, "pnl": 0.0, "each": None, "wins": 0, "verdict": "none"}
    xs = [r["pnl"] for r in rows]
    mean = sum(xs) / n
    half = Z * math.sqrt(sum((x - mean) ** 2 for x in xs) / (n - 1) / n) if n > 1 else math.inf
    verdict = "few" if n < SURE else "good" if mean - half > 0 else "bad" if mean + half < 0 else "unclear"
    return {"n": n, "pnl": sum(xs), "each": mean, "wins": sum(x > 0 for x in xs), "verdict": verdict}


def build(rows: list[dict], tz: str = "UTC") -> dict:
    zone = ZoneInfo(tz)
    rows = sorted((r for r in rows if r["ts"]), key=lambda r: r["ts"])
    one = [r for r in rows if r["side"] and not r.get("both") and r["contracts"] > 0]
    paid = lambda r: r["cost"] / r["contracts"]                                   # noqa: E731
    by_hour, by_market = defaultdict(list), defaultdict(list)
    after, rest, last_loss = [], [], -math.inf
    for r in rows:
        by_hour[datetime.fromtimestamp(r["ts"] - 1, zone).hour // 3].append(r)    # a round ending at 9:00 is an 8 o'clock round
        by_market[market_name(r["ticker"])].append(r)
        (after if 0 < r["ts"] - last_loss <= SOON else rest).append(r)
        if r["pnl"] < 0:
            last_loss = r["ts"]
    fees = sum(r["fees"] for r in rows)
    total = group(rows)
    win = sum(r["pnl"] > 0 for r in one) / len(one) if one else None
    need = sum(paid(r) + r["fees"] / r["contracts"] for r in one) / len(one) if one else None
    out = {"total": total, "fees": fees, "before_fees": total["pnl"] + fees, "win": win, "need": need, "one_sided": len(one),
           "price": [{"name": n, **group([r for r in one if a <= paid(r) < b])} for a, b, n in PRICES],
           "hour": [{"name": n, **group(by_hour.get(i, []))} for i, n in enumerate(HOURS)],
           "side": [{"name": "UP", **group([r for r in one if r["side"] == "YES"])},
                    {"name": "DOWN", **group([r for r in one if r["side"] == "NO"])},
                    {"name": "Closed early or both sides", **group([r for r in rows if r not in one])}],
           "market": sorted(({"name": k, **group(v)} for k, v in by_market.items()), key=lambda x: -x["n"]),
           "after_loss": [{"name": "Within 30 min of a loss", **group(after)}, {"name": "All other rounds", **group(rest)}]}
    out["lessons"] = lessons(out)
    return out


def lessons(d: dict) -> list[str]:
    """Plain sentences, only where there's enough to say something."""
    t, out = d["total"], []
    money = lambda v: f"${abs(v):,.2f}"                                           # noqa: E731
    if not t["n"]:
        return []
    if d["fees"] > 0 and t["pnl"] < 0 <= d["before_fees"]:
        out.append(f"Fees made the difference: you were up {money(d['before_fees'])} before {money(d['fees'])} in fees.")
    elif d["fees"] > 0:
        out.append(f"You paid {money(d['fees'])} in fees, about {money(d['fees'] / t['n'])} a round.")
    if d["one_sided"] >= SURE:
        gap = "above" if d["win"] >= d["need"] else "below"
        out.append(f"You won {d['win'] * 100:.0f}% and needed about {math.ceil(d['need'] * 100)}% at the prices you paid, so you're {gap} break-even.")
    for what, key in (("Buying at {}", "price"), ("Trading {}", "after_loss"), ("Trading from {}", "hour")):
        for g in d[key]:
            if g["verdict"] == "bad" and not (key == "after_loss" and g["name"].startswith("All")):
                name = g["name"] if key == "hour" else g["name"][0].lower() + g["name"][1:]
                out.append(f"{what.format(name)} has cost you {money(g['pnl'])} over {g['n']} rounds, more than bad luck usually explains.")
    if t["n"] < 100:
        out.append(f"Only {t['n']} rounds so far. Wait for 100 or more before changing anything because of this.")
    return out


def sample(now: float, n: int = 260) -> list[dict]:
    """Made-up trades for looking at the page in sim mode."""
    import random
    rnd, out = random.Random(7), []
    for i in range(n):
        ts = now // 900 * 900 - 900 * int(i * 10.3 + rnd.random() * 8)
        p, c, up, both = rnd.uniform(.2, .93), rnd.choice((5, 10, 20)), rnd.random() < .55, rnd.random() < .15
        fee = math.ceil(.07 * c * p * (1 - p) * 100) / 100
        won = rnd.random() < p - .01
        cost = c * p + (c * (1 - p + rnd.uniform(-.1, .1)) if both else 0)
        back = c if won or both else 0
        out.append({"ticker": f"KX{rnd.choice(('BTC', 'BTC', 'BTC', 'ETH'))}15M-SIM{i}", "result": "yes" if won == up else "no", "ts": ts,
                    "cost": cost, "revenue": back, "fees": fee, "pnl": back - cost - fee, "side": None if both else "YES" if up else "NO",
                    "both": both, "contracts": c})
    return out
