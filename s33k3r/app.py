"""FastAPI app: serves the dashboard and the JSON the dashboard polls."""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import config
from . import rules as rules_mod
from . import strategies as strat_mod
from .engine import Engine

STATIC = Path(__file__).parent / "static"
engine = Engine()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await engine.start()
    yield
    await engine.stop()


app = FastAPI(title="s33k3r", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/state")
def state():
    return engine.state()


@app.get("/api/chart")
def chart(tf: int = 60):
    return engine.chart(tf)


@app.get("/api/rules")
def get_rules():
    return {"rules": engine.rules, "defaults": rules_mod.DEFAULTS}


@app.post("/api/rules")
def post_rules(new: dict = Body(...)):
    return {"rules": engine.set_rules(new)}


def _local_only(request: Request) -> None:
    """Keys can only be added from this computer, never over the network."""
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1", "localhost", "testclient"):
        raise HTTPException(403, "Kalshi keys can only be added from the computer running the bot.")
    if config.SIM:
        raise HTTPException(400, "Fake-data mode doesn't connect to Kalshi.")


@app.post("/api/kalshi-key")
async def connect_key(request: Request, body: dict = Body(...)):
    _local_only(request)
    return await engine.connect_key(body.get("key_id", ""), body.get("private_key", ""))


@app.delete("/api/kalshi-key")
def disconnect_key(request: Request):
    _local_only(request)
    return engine.disconnect_key()


@app.get("/api/strategies")
def get_strategies():
    return {"strategies": engine.strategies, "presets": {k: {"name": v["name"], "desc": v["desc"]}
                                                         for k, v in strat_mod.PRESETS.items()},
            "decisions": engine.strat_state}


@app.post("/api/strategies")
def new_strategy(body: dict = Body(...)):
    try:
        items = strat_mod.create(body.get("name", ""), body.get("preset", "math"), body.get("rules"))
    except KeyError as e:
        raise HTTPException(400, f"unknown preset {e}")
    return {"strategies": engine.set_strategies(items)}


@app.post("/api/strategies/{sid}")
def change_strategy(sid: str, body: dict = Body(...)):
    try:
        items = strat_mod.update(sid, body)
    except KeyError:
        raise HTTPException(404, "no such strategy")
    return {"strategies": engine.set_strategies(items)}


@app.delete("/api/strategies/{sid}")
def remove_strategy(sid: str):
    items = strat_mod.delete(sid)
    if not items:
        raise HTTPException(400, "keep at least one strategy")
    return {"strategies": engine.set_strategies(items)}


@app.get("/api/scans")
def scans(limit: int = 100, strategy: str | None = None):
    import time as _t
    return {"scans": engine.store.scans(min(limit, 1000), strategy),
            "blocks_today": engine.store.block_reasons(_t.time() - 86400, strategy)}


@app.get("/api/paper")
def paper():
    return engine.paper_state()


@app.get("/report")
def report_page():
    return FileResponse(STATIC / "report.html")


@app.get("/api/report")
def report_data():
    path = config.DB_PATH.parent / "report.json"
    return json.loads(path.read_text()) if path.exists() else {"missing": True}


@app.get("/api/blend")
def blend_data():
    path = config.DB_PATH.parent / "blend_report.json"
    return json.loads(path.read_text()) if path.exists() else {"missing": True}


@app.get("/api/maker")
def maker_data():
    path = config.DB_PATH.parent / "maker_report.json"
    return json.loads(path.read_text()) if path.exists() else {"missing": True}


@app.get("/api/compare")
def compare_data():
    path = config.ROOT / "data" / "compare.json"
    return json.loads(path.read_text()) if path.exists() else {"missing": True}


@app.get("/api/history")
def history():
    return engine.history()
