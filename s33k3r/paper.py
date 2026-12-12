"""Paper trading: pretend trades at the real ask plus Kalshi's fee, held to settlement."""
from __future__ import annotations

import math
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker TEXT, opened_ts REAL, close_ts REAL,
    side TEXT, price REAL, contracts INTEGER, fee REAL,
    secs_left REAL, edge REAL, p REAL, btc REAL,
    result TEXT DEFAULT '', pnl REAL, settled_ts REAL,
    strategy TEXT DEFAULT 'math'
);
CREATE INDEX IF NOT EXISTS paper_ticker ON paper_trades(ticker);
"""


def fee_total(price: float, contracts: int, rate: float = 0.07) -> float:
    """Kalshi fee for the whole order, rounded up to the cent."""
    if price <= 0 or price >= 1 or contracts <= 0:
        return 0.0
    return math.ceil(rate * contracts * price * (1 - price) * 100 - 1e-9) / 100


class PaperBook:
    def __init__(self, db: sqlite3.Connection, fee_rate: float = 0.07) -> None:
        self.db = db
        self.fee_rate = fee_rate
        self.db.executescript(SCHEMA)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(paper_trades)")}
        if "strategy" not in cols:  # ledgers from before strategies existed
            self.db.execute("ALTER TABLE paper_trades ADD COLUMN strategy TEXT DEFAULT 'math'")
        self.db.commit()

    def count(self, ticker: str, strategy: str = "math") -> int:
        return self.db.execute("SELECT COUNT(*) FROM paper_trades WHERE ticker=? AND strategy=?",
                               [ticker, strategy]).fetchone()[0]

    def open(self, rules: dict, ticker: str, close_ts: float, side: str, tick: dict,
             strategy: str = "math") -> dict | None:
        """Buy `side` at its ask if rules allow another trade in this window."""
        if not rules.get("paper") or side not in ("YES", "NO"):
            return None
        if self.count(ticker, strategy) >= rules["max_trades_per_window"]:
            return None
        price = tick.get("yes_ask") if side == "YES" else tick.get("no_ask")
        if price is None:
            return None
        n = int(rules["contracts"])
        p = tick.get("p_fair")
        t = {"ticker": ticker, "opened_ts": time.time(), "close_ts": close_ts, "side": side,
             "price": price, "contracts": n, "fee": fee_total(price, n, self.fee_rate),
             "secs_left": tick.get("secs_left"),
             "edge": tick.get("edge_yes") if side == "YES" else tick.get("edge_no"),
             "p": (p if side == "YES" else 1 - p) if p is not None else None, "btc": tick.get("btc"),
             "strategy": strategy}
        cols = list(t)
        cur = self.db.execute(f"INSERT INTO paper_trades ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                              [t[k] for k in cols])
        self.db.commit()
        return {**t, "id": cur.lastrowid}

    def settle(self, ticker: str, result: str) -> int:
        rows = self.db.execute("SELECT * FROM paper_trades WHERE ticker=? AND result=''", [ticker]).fetchall()
        for r in rows:
            won = (result == "yes") == (r["side"] == "YES")
            pnl = r["contracts"] * ((1.0 if won else 0.0) - r["price"]) - r["fee"]
            self.db.execute("UPDATE paper_trades SET result=?, pnl=?, settled_ts=? WHERE id=?",
                            [result, pnl, time.time(), r["id"]])
        self.db.commit()
        return len(rows)

    def unsettled_tickers(self, before_ts: float) -> list[str]:
        return [r[0] for r in self.db.execute(
            "SELECT DISTINCT ticker FROM paper_trades WHERE result='' AND close_ts < ?", [before_ts])]

    def summary(self, bankroll: float, marks: dict | None = None, strategy: str | None = None) -> dict:
        """Stats plus open positions, for one strategy (or all). marks: {ticker: {"YES": bid, "NO": bid}}."""
        f, a = ("AND strategy=?", [strategy]) if strategy else ("", [])
        done = [dict(r) for r in self.db.execute(
            f"SELECT * FROM paper_trades WHERE result!='' {f} ORDER BY opened_ts", a)]
        open_ = [dict(r) for r in self.db.execute(
            f"SELECT * FROM paper_trades WHERE result='' {f} ORDER BY opened_ts DESC", a)]
        day_ago = time.time() - 86400
        today = sum(t["pnl"] for t in done if (t["settled_ts"] or t["opened_ts"]) >= day_ago)
        for o in open_:
            mark = ((marks or {}).get(o["ticker"]) or {}).get(o["side"])
            o["mark"] = mark
            # what selling now at the bid would give, after the entry fee
            o["unrealized"] = o["contracts"] * (mark - o["price"]) - o["fee"] if mark is not None else None
        curve, eq = [], bankroll
        for t in done:
            eq += t["pnl"]
            curve.append([t["settled_ts"] or t["opened_ts"], round(eq, 2)])
        realized = round(sum(t["pnl"] for t in done), 2)
        n = len(done)
        wins = sum(1 for t in done if t["pnl"] > 0)
        contracts = sum(t["contracts"] for t in done)
        staked = sum(t["contracts"] * t["price"] + t["fee"] for t in done)
        ps = [t["p"] for t in done if t["p"] is not None]
        return {
            "bankroll_start": bankroll,
            "equity": round(bankroll + realized, 2),
            "realized": realized,
            "today": round(today, 2),
            "trades": n,
            "wins": wins,
            "win_rate": wins / n if n else None,
            "expected_win_rate": sum(ps) / len(ps) if ps else None,
            "roi": realized / staked if staked else None,
            "avg_per_contract": realized / contracts if contracts else None,
            "open": open_,
            "recent": list(reversed(done[-12:])),
            "curve": curve[-300:],
        }

    def markers(self, since_ts: float) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT opened_ts, side, price, result, pnl, strategy FROM paper_trades WHERE opened_ts >= ?", [since_ts])]
