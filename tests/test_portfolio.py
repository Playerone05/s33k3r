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


def test_connect_key_endpoint_saves_privately_and_rejects_bad(tmp_path, monkeypatch):
    """Paste-to-connect: checked with Kalshi first, saved outside the repo with owner-only permissions,
    refused from other computers, and never echoed back."""
    from fastapi.testclient import TestClient

    from s33k3r import app as app_mod, config, kalshi_auth

    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(kalshi_auth, "KEY_FILE", tmp_path / "home" / ".kalshi" / "s33k3r.pem")
    monkeypatch.setattr(config, "SIM", False)
    for k in ("KALSHI_KEY_ID", "KALSHI_PRIVATE_KEY_PATH"):
        monkeypatch.delenv(k, raising=False)
    eng = app_mod.engine
    eng.feeds.http = httpx.AsyncClient(transport=httpx.MockTransport(fake_account))
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem_text = pem(key).decode()

    c = TestClient(app_mod.app)           # no lifespan: background loops not started
    bad = c.post("/api/kalshi-key", json={"key_id": "kid", "private_key": "hello"}).json()
    assert not bad["ok"] and "whole private key" in bad["error"]

    ok = c.post("/api/kalshi-key", json={"key_id": "kid", "private_key": pem_text}).json()
    assert ok["ok"] and ok["portfolio"]["cash"] == 123.45
    assert pem_text not in str(ok)                                        # key never echoed
    kf = kalshi_auth.KEY_FILE
    assert kf.exists() and oct(kf.stat().st_mode & 0o777) == "0o600"
    env = (tmp_path / ".env").read_text()
    assert "KALSHI_KEY_ID=kid" in env and f"KALSHI_PRIVATE_KEY_PATH={kf}" in env
    assert eng.auth is not None

    def reject(req):
        return httpx.Response(401)
    eng.feeds.http = httpx.AsyncClient(transport=httpx.MockTransport(reject))
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    r = c.post("/api/kalshi-key", json={"key_id": "x", "private_key": pem(other).decode()}).json()
    assert not r["ok"] and "rejected" in r["error"]
    assert "KALSHI_KEY_ID=kid" in (tmp_path / ".env").read_text()        # good key not overwritten

    remote = TestClient(app_mod.app, client=("192.168.1.50", 5000))
    assert remote.post("/api/kalshi-key", json={"key_id": "a", "private_key": pem_text}).status_code == 403

    assert c.delete("/api/kalshi-key").json()["ok"]
    assert not kf.exists() and "KALSHI_KEY_ID" not in (tmp_path / ".env").read_text()
    assert eng.auth is None
