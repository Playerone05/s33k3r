"""Run with:  python -m s33k3r [--coin sol]   then open http://localhost:8000"""
import argparse

import uvicorn

from . import config

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--coin", default=config.COIN, choices=list(config.COINS), help="which coin (default btc)")
    ap.add_argument("--port", type=int, default=config.PORT)
    a = ap.parse_args()
    config.use_coin(a.coin)
    print(f"s33k3r {'SIM' if config.SIM else 'WATCH'} · {config.SERIES} -> http://{config.HOST}:{a.port}")
    uvicorn.run("s33k3r.app:app", host=config.HOST, port=a.port, log_level="warning")
