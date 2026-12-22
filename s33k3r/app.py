"""FastAPI app: serves the dashboard and the JSON the dashboard polls."""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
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
    return FileResponse(STATIC / "app.html")


@app.get("/classic")
def classic():
    return FileResponse(STATIC / "index.html")


@app.get("/api/portfolio/settlements")
async def settlements(start: float, end: float):
    return await engine.settlements(start, end)


@app.get("/api/state")
def state():
    return engine.state()


@app.get("/api/chart")
def chart(tf: int = 60, view: str | None = None):
    return engine.chart_view(view) if view else engine.chart(tf)


@app.get("/api/rules")
def get_rules():
    return {"rules": engine.rules, "defaults": rules_mod.DEFAULTS}


@app.post("/api/rules")
def post_rules(new: dict = Body(...)):
    return {"rules": engine.set_rules(new)}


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


@app.get("/api/calls")
def calls():
    return engine.calls_state()


@app.get("/api/decisions")
def decisions(n: int = 24):
    return engine.decisions(max(1, min(n, 200)))


@app.get("/api/proof")
def proof_data():
    return engine.proof_state()


@app.get("/api/proof.csv")
def proof_csv():
    return PlainTextResponse(engine.proof_csv(), media_type="text/csv",
                             headers={"Content-Disposition": 'attachment; filename="s33k3r-grade-a-proof.csv"'})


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
