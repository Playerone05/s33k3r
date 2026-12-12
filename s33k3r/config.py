"""Settings. Override any of these in a .env file next to README.md."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.split(" #", 1)[0]  # allow trailing comments
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()


def _f(name: str, default: float) -> float:
    return float(os.environ.get(name, default))


def _i(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


SIM = os.environ.get("S33K3R_SIM", "0") == "1"           # fake data, for testing the UI
KALSHI_API = os.environ.get("KALSHI_API", "https://api.elections.kalshi.com/trade-api/v2")

# Kalshi 15-minute series and exchange symbols for each coin.
# (BNB and HYPE also have 15-min markets but aren't on Coinbase, which the history needs.)
COINS = {
    "btc": {"name": "Bitcoin", "series": "KXBTC15M", "coinbase": "BTC-USD", "kraken": "XBTUSD",
            "bitstamp": "btcusd", "gemini": "btcusd"},
    "eth": {"name": "Ethereum", "series": "KXETH15M", "coinbase": "ETH-USD", "kraken": "ETHUSD",
            "bitstamp": "ethusd", "gemini": "ethusd"},
    "sol": {"name": "Solana", "series": "KXSOL15M", "coinbase": "SOL-USD", "kraken": "SOLUSD",
            "bitstamp": "solusd", "gemini": "solusd"},
    "xrp": {"name": "XRP", "series": "KXXRP15M", "coinbase": "XRP-USD", "kraken": "XRPUSD",
            "bitstamp": "xrpusd", "gemini": "xrpusd"},
    "doge": {"name": "Dogecoin", "series": "KXDOGE15M", "coinbase": "DOGE-USD", "kraken": "XDGUSD",
             "bitstamp": "dogeusd", "gemini": "dogeusd"},
}

COIN = "btc"
SYMBOLS = COINS["btc"]
SERIES = "KXBTC15M"
DB_PATH = ROOT / "data" / "s33k3r.db"


def use_coin(coin: str) -> None:
    """Point everything (Kalshi series, exchange symbols, data folder) at one coin.
    BTC keeps data/ as before; other coins get data/<coin>/ so nothing mixes."""
    global COIN, SYMBOLS, SERIES, DB_PATH
    coin = coin.lower()
    if coin not in COINS:
        raise SystemExit(f"Unknown coin '{coin}'. Choose from: {', '.join(COINS)}")
    COIN, SYMBOLS = coin, COINS[coin]
    SERIES = os.environ.get("S33K3R_SERIES") or SYMBOLS["series"]
    default_db = ROOT / "data" / "s33k3r.db" if coin == "btc" else ROOT / "data" / coin / "s33k3r.db"
    DB_PATH = Path(os.environ.get("S33K3R_DB") or default_db)


use_coin(os.environ.get("S33K3R_COIN", "btc"))
HOST = os.environ.get("S33K3R_HOST", "127.0.0.1")
PORT = _i("S33K3R_PORT", 8000)

PRICE_POLL_SECS = _f("PRICE_POLL_SECS", 2.0)    # exchange prices
KALSHI_POLL_SECS = _f("KALSHI_POLL_SECS", 2.0)  # Kalshi quotes
STALE_SECS = _f("STALE_SECS", 10.0)             # older than this = no signal

# Signal settings (Watch mode only shows ideas; it never places orders)
MIN_EDGE = _f("MIN_EDGE", 0.03)          # $ per contract after fees
MIN_SECS_LEFT = _f("MIN_SECS_LEFT", 20)  # ignore the last few seconds
MAX_SECS_LEFT = _f("MAX_SECS_LEFT", 840) # ignore the first minute
FEE_RATE = _f("FEE_RATE", 0.07)          # 0.07 taker; check kalshi.com/fee-schedule
FEE_CONTRACTS = _i("FEE_CONTRACTS", 10)  # order size used for fee rounding
SIGMA_FLOOR = _f("SIGMA_FLOOR", 0.00003) # per-second vol floor (~0.23%/hr)
