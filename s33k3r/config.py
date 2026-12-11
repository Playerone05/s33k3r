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
SERIES = os.environ.get("S33K3R_SERIES", "KXBTC15M")
KALSHI_API = os.environ.get("KALSHI_API", "https://api.elections.kalshi.com/trade-api/v2")
DB_PATH = Path(os.environ.get("S33K3R_DB", ROOT / "data" / "s33k3r.db"))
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
