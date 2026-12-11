"""FastAPI app: serves the dashboard and the JSON the dashboard polls."""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import config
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
def chart():
    return engine.chart()


@app.get("/report")
def report_page():
    return FileResponse(STATIC / "report.html")


@app.get("/api/report")
def report_data():
    path = config.DB_PATH.parent / "report.json"
    return json.loads(path.read_text()) if path.exists() else {"missing": True}


@app.get("/api/history")
def history():
    return engine.history()
