"""Your real Kalshi account, read-only: balance, open positions, recent fills and
settled results. Needs KALSHI_KEY_ID and KALSHI_PRIVATE_KEY_PATH in .env.

The bot never places or cancels orders: this module only calls GET endpoints.
"""
from __future__ import annotations

import time

import httpx

from .feeds import _num, parse_ts
from .kalshi_auth import KalshiAuth, api_path


def _d(x) -> float:
    v = _num(x)
    return v if v is not None else 0.0


class Portfolio:
    def __init__(self, auth: KalshiAuth, http: httpx.AsyncClient) -> None:
        self.auth, self.http = auth, http

    async def _get(self, rel: str, params: dict | None = None) -> dict:
        url = api_path(rel)
        r = await self.http.get(url, params=params, headers=self.auth.headers("GET", url))
        if r.status_code == 401:
            raise PermissionError("Kalshi rejected the API key (401). Check KALSHI_KEY_ID and the key file.")
        r.raise_for_status()
        return r.json()

    async def _all(self, rel: str, key: str, params: dict, max_pages: int = 10) -> list[dict]:
        out, cursor = [], None
        for _ in range(max_pages):
            p = {**params, "limit": 200}
            if cursor:
                p["cursor"] = cursor
            j = await self._get(rel, p)
            out += j.get(key) or []
            cursor = j.get("cursor")
            if not cursor:
                break
        return out

    async def snapshot(self, days: int = 7) -> dict:
        since = int(time.time() - days * 86400)
        bal = await self._get("/portfolio/balance")
        pos = await self._get("/portfolio/positions", {"count_filter": "position", "limit": 200})
        fills = await self._all("/portfolio/fills", "fills", {"min_ts": since})
        settles = await self._all("/portfolio/settlements", "settlements", {"min_ts": since})
        return summarize(bal, pos, fills, settles)


def settlement_rows(settles: list[dict]) -> list[dict]:
    """One row per settled market you held: what it cost, what it paid, fees and profit. Newest first.

    Payout = the winning side's contracts × the settlement value ($1 on Kalshi binaries).
    Kalshi often leaves the `revenue` field at 0 on these settlements, so we compute the
    payout from the counts and only fall back to `revenue` when no count is given.
    """
    rows = []
    for s in settles:
        cost = _d(s.get("yes_total_cost_dollars")) + _d(s.get("no_total_cost_dollars"))
        fee = _d(s.get("fee_cost"))
        yes_n = _d(s.get("yes_count_fp") if s.get("yes_count_fp") is not None else s.get("yes_count"))
        no_n = _d(s.get("no_count_fp") if s.get("no_count_fp") is not None else s.get("no_count"))
        result = s.get("market_result")
        val = _d(s.get("value_dollars"))
        if not val and s.get("value") is not None:
            val = _d(s.get("value")) / 100
        val = val or 1.0                                    # Kalshi binaries pay $1 per winning contract
        win_n = yes_n if result == "yes" else no_n if result == "no" else 0.0
        revenue = win_n * val
        if not revenue:                                     # no winning contracts counted → use the field
            revenue = _d(s.get("revenue_dollars"))
            if not revenue and s.get("revenue") is not None:
                revenue = _d(s.get("revenue")) / 100
        net = yes_n - no_n                                  # net direction; equal YES/NO = hedged (no side)
        side = "YES" if net > 1e-6 else "NO" if net < -1e-6 else None
        rows.append({"ticker": s.get("ticker"), "result": result,
                     "ts": parse_ts(s.get("settled_time")) or 0, "cost": cost, "revenue": revenue,
                     "fees": fee, "pnl": revenue - cost - fee,
                     "side": side, "contracts": max(yes_n, no_n), "both": min(yes_n, no_n) > 0})
    rows.sort(key=lambda r: r["ts"], reverse=True)
    return rows


def summarize(bal: dict, pos: dict, fills: list[dict], settles: list[dict], now: float | None = None) -> dict:
    now = now or time.time()
    cash = _num(bal.get("balance_dollars"))
    if cash is None and bal.get("balance") is not None:
        cash = bal["balance"] / 100
    value = _num(bal.get("portfolio_value_dollars"))
    if value is None and bal.get("portfolio_value") is not None:
        value = bal["portfolio_value"] / 100

    positions = []
    for p in pos.get("market_positions") or []:
        n = _d(p.get("position_fp") if p.get("position_fp") is not None else p.get("position"))
        if not n:
            continue
        positions.append({"ticker": p.get("ticker"), "side": "YES" if n > 0 else "NO", "contracts": abs(n),
                          "exposure": _d(p.get("market_exposure_dollars")),
                          "realized": _d(p.get("realized_pnl_dollars")),
                          "fees": _d(p.get("fees_paid_dollars"))})

    rows = settlement_rows(settles)
    day_ago = now - 86400

    def agg(rs):
        n = len(rs)
        return {"n": n, "pnl": round(sum(r["pnl"] for r in rs), 2),
                "wins": sum(1 for r in rs if r["pnl"] > 0),
                "win_rate": (sum(1 for r in rs if r["pnl"] > 0) / n) if n else None,
                "fees": round(sum(r["fees"] for r in rs), 2)}

    recent_fills = []
    for f in sorted(fills, key=lambda f: parse_ts(f.get("created_time")) or f.get("ts") or 0, reverse=True)[:15]:
        side = (f.get("outcome_side") or f.get("side") or "").upper()
        price = _d(f.get("yes_price_dollars")) if side == "YES" else _d(f.get("no_price_dollars"))
        recent_fills.append({"ticker": f.get("ticker") or f.get("market_ticker"), "side": side,
                             "contracts": _d(f.get("count_fp") or f.get("count")), "price": price,
                             "taker": bool(f.get("is_taker")), "fee": _d(f.get("fee_cost")),
                             "ts": parse_ts(f.get("created_time")) or f.get("ts")})
    return {"connected": True, "cash": cash, "value": value,
            "total": (cash or 0) + (value or 0) if cash is not None else None,
            "positions": positions, "settled_24h": agg([r for r in rows if r["ts"] >= day_ago]),
            "settled_7d": agg(rows), "recent_settles": rows[:12], "recent_fills": recent_fills,
            "updated": now}
