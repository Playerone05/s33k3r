"""FastAPI app: serves the dashboard and the JSON the dashboard polls."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse

from .engine import Engine
from .summary import build as build_summary

STATIC = Path(__file__).parent / "static"
engine = Engine()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await engine.start()
    yield
    await engine.stop()


app = FastAPI(title="s33k3r", lifespan=lifespan)


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/state")
def state():
    return engine.state()


@app.get("/api/summary")
def summary():
    return build_summary(engine.state())


@app.get("/api/history")
def history():
    return engine.history()
