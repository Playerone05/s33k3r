"""Coin switch: each coin gets its own series, exchange symbols and data folder,
and the compare command grades and ranks them."""
import asyncio

import httpx

from s33k3r import compare, config, history
from s33k3r.feeds import LiveFeeds


def test_use_coin_paths_and_symbols(tmp_path, monkeypatch):
    monkeypatch.delenv("S33K3R_DB", raising=False)
    monkeypatch.delenv("S33K3R_SERIES", raising=False)
    monkeypatch.setattr(config, "ROOT", tmp_path)
    try:
        config.use_coin("btc")
        assert config.SERIES == "KXBTC15M" and config.DB_PATH == tmp_path / "data" / "s33k3r.db"
        config.use_coin("doge")
        assert config.SERIES == "KXDOGE15M" and config.DB_PATH == tmp_path / "data" / "doge" / "s33k3r.db"
        urls = {k: v[1] for k, v in LiveFeeds.exchanges().items()}
        assert "DOGE-USD" in urls["coinbase"] and "XDGUSD" in urls["kraken"] and "dogeusd" in urls["gemini"]
    finally:
        config.use_coin("btc")


def test_unknown_coin_is_a_clear_error():
    try:
        config.use_coin("pepe")
        raise AssertionError("should have refused")
    except SystemExit as e:
        assert "Choose from" in str(e)
    finally:
        config.use_coin("btc")


def test_compare_two_coins_end_to_end(tmp_path, monkeypatch, capsys):
    import test_history as th
    monkeypatch.delenv("S33K3R_DB", raising=False)
    monkeypatch.delenv("S33K3R_SERIES", raising=False)
    monkeypatch.setattr(config, "ROOT", tmp_path)
    seen_products = set()

    def handler(req):
        if req.url.host == "api.exchange.coinbase.com":
            seen_products.add(req.url.path.split("/")[2])
        if "series_ticker" in req.url.params:
            assert req.url.params["series_ticker"] == config.SERIES
        return th.handler(req)

    try:
        for coin in ("btc", "sol"):
            config.use_coin(coin)
            asyncio.run(history.run(days=3, transport=httpx.MockTransport(handler), now=th.NOW))
        assert (tmp_path / "data" / "s33k3r.db").exists() and (tmp_path / "data" / "sol" / "s33k3r.db").exists()
        assert {"BTC-USD", "SOL-USD"} <= seen_products

        rows = []
        for coin in ("btc", "sol", "xrp"):
            r = compare.grade(coin)
            if r:
                rows.append(r)
        assert [r["coin"] for r in rows] == ["btc", "sol"]          # xrp has no data → skipped
        assert all(r["windows"] > 200 for r in rows)
        assert (tmp_path / "data" / "sol" / "report.json").exists()
        assert (tmp_path / "data" / "sol" / "blend.json").exists()
        rows.sort(key=compare.score, reverse=True)
        compare.print_table(rows)
        assert "COIN COMPARISON" in capsys.readouterr().out
    finally:
        config.use_coin("btc")
