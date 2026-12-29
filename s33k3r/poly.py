"""Polymarket US next to Kalshi: records both markets' prices for the same round, so we can test whether a gap is real.

    python -m s33k3r.poly          # what the recordings say so far

Read-only and public (no key). It never places an order, and no call, grade or Proof number reads it.

Why the two can be compared (Polymarket US docs, read Dec 29, 2026): its 15-minute rounds use the same index as Kalshi
(CF Benchmarks), averaged over the 60 seconds before the start and before the end, and a tie goes to UP. The start price
is still recorded from both sides, and rounds where they differ are left out of the gap numbers.

Their agreement doesn't allow passing their data on to others, so keep these recordings private.
"""
from __future__ import annotations

import json
import math
import sqlite3
import statistics
import time
from datetime import datetime, timezone

from . import config
from .model import taker_fee_per_contract

FEE_RATE = 0.0695            # what API orders pay. The app charges more on small accounts (0.11 on the first tier)
SCHEMA = """CREATE TABLE IF NOT EXISTS poly (
    ts REAL NOT NULL, ticker TEXT, slug TEXT, secs_left REAL,
    beat REAL, strike REAL,
    up_bid REAL, up_ask REAL, up_bid_size REAL, up_ask_size REAL,
    k_yes_bid REAL, k_yes_ask REAL, k_yes_ask_size REAL, k_no_ask_size REAL, k_age REAL,
    book TEXT);
CREATE INDEX IF NOT EXISTS poly_ts ON poly(ts);"""
COLS = ("ts", "ticker", "slug", "secs_left", "beat", "strike", "up_bid", "up_ask", "up_bid_size", "up_ask_size",
        "k_yes_bid", "k_yes_ask", "k_yes_ask_size", "k_no_ask_size", "k_age", "book")
MAX_K_AGE = 5.0              # Kalshi's price must be this fresh for the two to count as "at the same moment"


def _num(x) -> float | None:
    if isinstance(x, dict):                              # prices come as {"value": "0.83", "currency": "USD"}
        x = x.get("value")
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _ts(s) -> float | None:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def match(markets: list[dict], coin: str, open_ts: float, close_ts: float) -> dict | None:
    """The up-or-down market for exactly this round. Matched on its terms, because the docs say slugs can change."""
    for m in markets or []:
        t = m.get("assetPriceTerms") or {}
        if (t.get("marketType") == "ASSET_PRICE_MARKET_TYPE_UP_DOWN" and (t.get("asset") or {}).get("symbol") == coin
                and _ts(t.get("windowStart")) == open_ts and _ts(t.get("windowEnd")) == close_ts and m.get("slug")):
            return {"slug": m["slug"], "beat": _num(t.get("priceToBeat")), "index": t.get("indexSymbol")}
    return None


def parse_book(j: dict, depth: int = 5) -> dict:
    """Best-first UP bids and offers. Only an open market has prices you could trade at."""
    d = j.get("marketData") or {}
    if d.get("state") != "MARKET_STATE_OPEN":
        return {"bids": [], "asks": []}

    def side(name, sign):
        rows = [(_num(x.get("px")), _num(x.get("qty"))) for x in d.get(name) or []]
        return [[p, q] for p, q in sorted(((p, q) for p, q in rows if p is not None and 0 < p < 1 and q),
                                          key=lambda r: sign * r[0])[:depth]]
    return {"bids": side("bids", -1), "asks": side("offers", 1)}


def fee(price: float, contracts: int = 10, rate: float = FEE_RATE) -> float:
    """Per contract. They round to the nearest cent (Kalshi always rounds up)."""
    return round(round(rate * contracts * price * (1 - price) * 100, 6)) / 100 / contracts


def pairs(r: dict, contracts: int = 10) -> list[dict]:
    """What it costs to hold UP on one market and DOWN on the other, fees included. One of them pays $1,
    so under $1 is a gap. `size` is how many contracts were on offer at both prices."""
    out = []
    down = None if r["up_bid"] is None else 1 - r["up_bid"]
    k_down = None if r["k_yes_bid"] is None else 1 - r["k_yes_bid"]
    for name, pp, ps, kp, ks in (("UP Polymarket, DOWN Kalshi", r["up_ask"], r["up_ask_size"], k_down, r["k_no_ask_size"]),
                                 ("UP Kalshi, DOWN Polymarket", down, r["up_bid_size"], r["k_yes_ask"], r["k_yes_ask_size"])):
        if pp is None or kp is None or not 0 < kp < 1:
            continue
        cost = pp + fee(pp, contracts) + kp + taker_fee_per_contract(kp, contracts, config.FEE_RATE)
        out.append({"way": name, "cost": round(cost, 4), "size": min(ps or 0, ks or 0)})
    return sorted(out, key=lambda x: x["cost"])


def same_round(r: dict) -> bool:
    """Both markets published the same start price (to a tiny rounding difference)."""
    return bool(r["beat"] and r["strike"]) and abs(r["beat"] - r["strike"]) <= max(r["strike"] * 1e-6, 1e-9)


class Recorder:
    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db
        db.executescript(SCHEMA)
        db.commit()
        self.ticker, self.found, self.looked = "", None, 0.0
        self.last: dict | None = None
        self.wide = False
        self.status = "starting"

    async def step(self, feeds, m: dict, strike: float | None, k_ts: float) -> dict | None:
        """One reading: find this round's market if needed, read its book, save it beside Kalshi's price."""
        now = time.time()
        if m["ticker"] != self.ticker:
            self.ticker, self.found, self.looked, self.last, self.wide = m["ticker"], None, 0.0, None, False
        # the start price is stamped a few seconds in, so look again until it's there
        if (not self.found or self.found["beat"] is None) and now - self.looked >= 20:
            self.looked = now
            look = lambda ms: match(ms, config.COIN, m["open_ts"], m["close_ts"])      # noqa: E731
            got = look(await feeds.poly_markets(m["close_ts"]))
            if not got and not self.found and not self.wide:       # once a round at most: it's a big answer
                self.wide = True
                got = look(await feeds.poly_markets(m["close_ts"], wide=True))
            self.found = got or self.found
        if not self.found:
            self.status = "no matching round found"
            return None
        book = await feeds.poly_book(self.found["slug"])
        now = time.time()
        bid, ask = (book[k][0] if book[k] else (None, None) for k in ("bids", "asks"))
        r = {"ts": now, "ticker": m["ticker"], "slug": self.found["slug"], "secs_left": m["close_ts"] - now,
             "beat": self.found["beat"], "strike": strike, "up_bid": bid[0], "up_ask": ask[0], "up_bid_size": bid[1],
             "up_ask_size": ask[1], "k_yes_bid": m["yes_bid"], "k_yes_ask": m["yes_ask"],
             "k_yes_ask_size": m.get("yes_ask_size"), "k_no_ask_size": m.get("no_ask_size"), "k_age": now - k_ts,
             "book": json.dumps(book)}
        self.db.execute(f"INSERT INTO poly VALUES ({','.join('?' * len(COLS))})", [r[c] for c in COLS])
        self.db.commit()
        self.last, self.status = r, "recording"
        return r

    def state(self, now: float) -> dict:
        r = self.last
        if not r or now - r["ts"] > 20 or r["secs_left"] - (now - r["ts"]) <= 0:
            return {"status": self.status if not r else "no fresh price", "up_ask": None}
        ok = same_round(r) and r["k_age"] <= MAX_K_AGE
        best = pairs(r)[0] if ok and pairs(r) else None
        return {"status": self.status, "age": now - r["ts"], "up_ask": r["up_ask"],
                "down_ask": None if r["up_bid"] is None else round(1 - r["up_bid"], 4),
                "same_start": same_round(r) if r["beat"] and r["strike"] else None, "best": best}


def report(db: sqlite3.Connection) -> dict:
    """What the recordings say. A gap only counts if it's still there in the next reading: nobody buys both sides
    in the same instant."""
    db.row_factory = sqlite3.Row
    rows = [dict(r) for r in db.execute(f"SELECT {','.join(COLS[:-1])} FROM poly ORDER BY ts")]
    if not rows:
        return {"readings": 0}
    good = [r for r in rows if same_round(r) and r["k_age"] is not None and r["k_age"] <= MAX_K_AGE]
    spread = lambda a, b: [r[b] - r[a] for r in good if r[a] is not None and r[b] is not None]  # noqa: E731
    med = lambda xs: statistics.median(xs) if xs else None                                       # noqa: E731
    seen = held = 0
    costs, keep = [], []
    for i, r in enumerate(good):
        p = pairs(r)
        if not p:
            continue
        costs.append(p[0]["cost"])
        if p[0]["cost"] >= 1:
            continue
        seen += 1
        nxt = good[i + 1] if i + 1 < len(good) else None
        if nxt and nxt["ticker"] == r["ticker"] and nxt["ts"] - r["ts"] <= 15:
            again = next((x for x in pairs(nxt) if x["way"] == p[0]["way"]), None)
            if again and again["cost"] < 1:
                held += 1
                keep.append((1 - again["cost"], min(p[0]["size"], again["size"])))
    return {"readings": len(rows), "used": len(good), "rounds": len({r["ticker"] for r in good}),
            "days": (rows[-1]["ts"] - rows[0]["ts"]) / 86400,
            "different_start": len({r["ticker"] for r in rows if r["beat"] and r["strike"] and not same_round(r)}),
            "spread_poly": med(spread("up_bid", "up_ask")), "spread_kalshi": med(spread("k_yes_bid", "k_yes_ask")),
            "size_poly": med([r["up_ask_size"] for r in good if r["up_ask_size"]]),
            "size_kalshi": med([r["k_yes_ask_size"] for r in good if r["k_yes_ask_size"]]),
            "typical_cost": med(costs), "gaps": seen, "gaps_held": held,
            "gap_size": med([g for g, _ in keep]), "gap_contracts": med([s for _, s in keep])}


def show(r: dict) -> str:
    if not r["readings"]:
        return "Nothing recorded yet. Keep the bot running and try again tomorrow."
    c = lambda v: "–" if v is None else f"{v * 100:.1f}¢"      # noqa: E731
    n = lambda v: "–" if v is None else f"{v:,.0f}"            # noqa: E731
    out = [f"Kalshi vs Polymarket US, {config.COIN.upper()}: {r['rounds']:,} rounds over {r['days']:.1f} days "
           f"({r['used']:,} of {r['readings']:,} readings usable)",
           f"  Typical spread:         Polymarket {c(r['spread_poly'])}, Kalshi {c(r['spread_kalshi'])}",
           f"  Typical size on offer:  Polymarket {n(r['size_poly'])}, Kalshi {n(r['size_kalshi'])} contracts",
           f"  Both sides, fees in:    typically {c(r['typical_cost'])} to win 100¢",
           f"  Under 100¢:             {r['gaps']:,} readings, {r['gaps_held']:,} still there in the next one",
           f"  Those that lasted:      {c(r['gap_size'])} each on {n(r['gap_contracts'])} contracts"]
    if r["different_start"]:
        out.append(f"  Left out: {r['different_start']} rounds where the two start prices differed.")
    if r["days"] < 14:
        out.append("  Too early to judge: wait for at least 14 days.")
    out.append("  A gap here is not a profit: one order can fill and the other miss, and money sits on two sites.")
    return "\n".join(out)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="What the Kalshi vs Polymarket US recordings say so far.")
    ap.add_argument("--coin", default=config.COIN)
    config.use_coin(ap.parse_args().coin)
    con = sqlite3.connect(config.DB_PATH, timeout=30)
    con.executescript(SCHEMA)
    print(show(report(con)))
