"""Kalshi request signing, the read-only portfolio tracker, and the order book parser."""
import asyncio
import base64

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa

from s33k3r.feeds import parse_book
from s33k3r.kalshi_auth import KalshiAuth
from s33k3r.portfolio import Portfolio, summarize


def pem(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


def test_rsa_signature_verifies_and_ignores_query():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    auth = KalshiAuth("kid", pem(key))
    h = auth.headers("get", "https://api.elections.kalshi.com/trade-api/v2/portfolio/fills?min_ts=5", now_ms=1700000000123)
    assert h["KALSHI-ACCESS-KEY"] == "kid" and h["KALSHI-ACCESS-TIMESTAMP"] == "1700000000123"
    msg = b"1700000000123GET/trade-api/v2/portfolio/fills"
    key.public_key().verify(base64.b64decode(h["KALSHI-ACCESS-SIGNATURE"]), msg,
                            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32), hashes.SHA256())


def test_ed25519_signature_verifies():
    key = ed25519.Ed25519PrivateKey.generate()
    auth = KalshiAuth("kid", pem(key))
    h = auth.headers("GET", "https://x/trade-api/v2/portfolio/balance", now_ms=42)
    key.public_key().verify(base64.b64decode(h["KALSHI-ACCESS-SIGNATURE"]), b"42GET/trade-api/v2/portfolio/balance")


def test_from_env_missing_is_none(monkeypatch):
    monkeypatch.delenv("KALSHI_KEY_ID", raising=False)
    monkeypatch.delenv("KALSHI_PRIVATE_KEY_PATH", raising=False)
    assert KalshiAuth.from_env() is None


NOW = 1_796_000_000.0


def fake_account(req: httpx.Request) -> httpx.Response:
    assert "KALSHI-ACCESS-SIGNATURE" in req.headers and req.method == "GET"
    p = req.url.path
    if p.endswith("/portfolio/balance"):
        return httpx.Response(200, json={"balance": 12345, "balance_dollars": "123.4500",
                                         "portfolio_value": 2000, "portfolio_value_dollars": "20.0000",
                                         "updated_ts": 1})
    if p.endswith("/portfolio/positions"):
        return httpx.Response(200, json={"market_positions": [
            {"ticker": "KXBTC15M-A", "position_fp": "-5.00", "market_exposure_dollars": "2.2000",
             "realized_pnl_dollars": "0", "fees_paid_dollars": "0.0900"},
            {"ticker": "KXBTC15M-B", "position_fp": "0.00", "market_exposure_dollars": "0"}],
            "event_positions": [], "cursor": ""})
    if p.endswith("/portfolio/fills"):
        return httpx.Response(200, json={"fills": [
            {"ticker": "KXBTC15M-A", "outcome_side": "no", "count_fp": "5.00", "yes_price_dollars": "0.5600",
             "no_price_dollars": "0.4400", "is_taker": False, "fee_cost": "0.0200",
             "created_time": "2026-11-29T10:00:00Z"}], "cursor": ""})
    if p.endswith("/portfolio/settlements"):
        page = req.url.params.get("cursor")
        rows = [
            # won: 10 YES bought for $4.50, paid $10
            {"ticker": "W1", "market_result": "yes", "yes_count_fp": "10.00", "yes_total_cost_dollars": "4.5000",
             "no_count_fp": "0.00", "no_total_cost_dollars": "0", "revenue": 1000, "fee_cost": "0.1800",
             "settled_time": "2026-11-29T23:00:00Z"},
            # lost: 4 NO for $2.00, paid nothing
            {"ticker": "W2", "market_result": "yes", "yes_count_fp": "0.00", "yes_total_cost_dollars": "0",
             "no_count_fp": "4.00", "no_total_cost_dollars": "2.0000", "revenue": 0, "fee_cost": "0.0700",
             "settled_time": "2026-11-25T12:00:00Z"},
        ] if not page else []
        return httpx.Response(200, json={"settlements": rows, "cursor": "" if page else "next"})
    return httpx.Response(404)


def test_portfolio_snapshot_end_to_end():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fake_account)) as h:
            return await Portfolio(KalshiAuth("kid", pem(key)), h).snapshot()
    s = asyncio.run(go())
    assert s["connected"] and s["cash"] == 123.45 and s["value"] == 20.0 and abs(s["total"] - 143.45) < 1e-9
    assert [p["side"] for p in s["positions"]] == ["NO"] and s["positions"][0]["contracts"] == 5
    assert s["recent_fills"][0]["side"] == "NO" and s["recent_fills"][0]["price"] == 0.44


def test_settlement_pnl_math():
    s = summarize({"balance": 0, "portfolio_value": 0}, {"market_positions": []}, [], [
        {"ticker": "W1", "market_result": "yes", "yes_total_cost_dollars": "4.50", "no_total_cost_dollars": "0",
         "revenue": 1000, "fee_cost": "0.18", "settled_time": "2026-11-29T23:00:00Z"},
        {"ticker": "W2", "market_result": "yes", "yes_total_cost_dollars": "0", "no_total_cost_dollars": "2.00",
         "revenue": 0, "fee_cost": "0.07", "settled_time": "2026-11-25T12:00:00Z"}],
        now=1_796_000_000.0)
    d7 = s["settled_7d"]
    assert d7["n"] == 2 and abs(d7["pnl"] - ((10 - 4.5 - 0.18) + (0 - 2.0 - 0.07))) < 0.01
    assert d7["wins"] == 1 and s["recent_settles"][0]["ticker"] == "W1"


def test_parse_book_dollars_and_cents():
    j = {"orderbook_fp": {"yes_dollars": [["0.4400", "10.00"], ["0.4600", "5.00"], ["0.4500", "7.00"]],
                          "no_dollars": [["0.5200", "3.00"]]}}
    b = parse_book(j)
    assert b["yes"][0] == [0.46, 5.0] and [p for p, _ in b["yes"]] == [0.46, 0.45, 0.44]
    assert b["no"] == [[0.52, 3.0]]
    old = parse_book({"orderbook": {"yes": [[44, 10], [46, 5]], "no": None}})
    assert old["yes"][0] == [0.46, 5.0] and old["no"] == []


def test_settlement_rows_side_and_profit():
    from s33k3r.portfolio import settlement_rows
    rows = settlement_rows([
        {"ticker": "A", "market_result": "yes", "settled_time": "2026-12-01T10:15:00Z", "yes_count": 10,
         "no_count": 0, "yes_total_cost_dollars": "5.60", "no_total_cost_dollars": "0", "revenue": 1000, "fee_cost": "0.18"},
        {"ticker": "B", "market_result": "yes", "settled_time": "2026-12-02T10:15:00Z", "yes_count_fp": "0",
         "no_count_fp": "4", "yes_total_cost_dollars": "0", "no_total_cost_dollars": "2.00", "revenue": 0, "fee_cost": "0.07"}])
    assert [r["ticker"] for r in rows] == ["B", "A"]                       # newest first
    a = rows[1]
    assert a["side"] == "YES" and a["contracts"] == 10 and abs(a["pnl"] - (10 - 5.60 - 0.18)) < 1e-9
    assert rows[0]["side"] == "NO" and abs(rows[0]["pnl"] + 2.07) < 1e-9


def test_settlement_payout_from_counts_when_revenue_blank():
    """Real Kalshi shape: value_dollars set, revenue left at 0, both sides held (hedged)."""
    from s33k3r.portfolio import settlement_rows
    r = settlement_rows([
        {"ticker": "KXBTC15M-X-45", "market_result": "yes", "settled_time": "2026-12-14T23:45:05Z",
         "yes_count_fp": "42.57", "no_count_fp": "42.57", "yes_total_cost_dollars": "25.967700",
         "no_total_cost_dollars": "24.264900", "revenue": 0, "revenue_dollars": "0.0000",
         "value": 100, "value_dollars": "1.0000", "fee_cost": "1.439400"}])[0]
    # payout = 42.57 winning YES × $1, not the blank revenue field
    assert abs(r["revenue"] - 42.57) < 1e-6
    assert abs(r["pnl"] - (42.57 - (25.9677 + 24.2649) - 1.4394)) < 1e-6   # ≈ −$9.10, a real loss
    assert r["side"] is None and abs(r["contracts"] - 42.57) < 1e-6        # equal YES/NO = hedged
