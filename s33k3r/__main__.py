"""Run with:  python -m s33k3r   then open http://localhost:8000"""
import uvicorn

from . import config

if __name__ == "__main__":
    print(f"s33k3r {'SIM' if config.SIM else 'WATCH'} mode -> http://{config.HOST}:{config.PORT}")
    uvicorn.run("s33k3r.app:app", host=config.HOST, port=config.PORT, log_level="warning")
