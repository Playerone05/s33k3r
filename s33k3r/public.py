"""Public view-only front window:  python -m s33k3r.public   then open http://localhost:8080

A separate program for visitors. It has no engine, database or Kalshi key, and it has no page that changes anything.
It asks the private bot (port 8000) for a short list of things, drops what is private, and passes the rest on.
Anything not listed here does not exist for a visitor. It is NOT a paywall yet: everyone who can reach it sees it.
"""
from __future__ import annotations

import asyncio
import os
import re
import time
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import bars, config
from .engine import Engine

STATIC = Path(__file__).parent / "static"
BOT = os.environ.get("S33K3R_BOT_URL", "http://127.0.0.1:8000")
HOST = os.environ.get("S33K3R_PUBLIC_HOST", "127.0.0.1")     # keep it local; HTTPS goes in front
PORT = int(os.environ.get("S33K3R_PUBLIC_PORT", "8080"))

HEADLINE = Engine.HEADLINE          # the one strategy visitors see; the others stay private
# path -> the only query settings a visitor may send. Few possible values, so visitors can't make endless new questions.
ALLOWED: dict[str, dict[str, str]] = {
    "state": {}, "calls": {}, "proof": {}, "report": {}, "blend": {}, "markets": {},
    "chart": {"view": r"15m|1H|4H"},
    "candles": {"coin": "|".join(config.COINS), "tf": "|".join(map(str, bars.TFS)), "since": r"\d{1,12}(\.\d{1,6})?"},
    "decisions": {"n": r"40"},
}
REQUIRED = {"chart": ("view",), "candles": ("coin", "tf"), "decisions": ("n",)}
KEEP = {"calls": 10, "proof": 10, "decisions": 10, "report": 60, "blend": 60}   # seconds; everything else 1
KEEP_FAILED = 5                     # don't hammer a bot or exchange that isn't answering
# the only parts of the bot's live state a visitor gets. New keys stay private until they're added here.
STATE_KEYS = ("mode", "coin", "series_ticker", "now", "market", "tick", "strike_source", "mid", "series", "price_age",
              "kalshi_age", "book", "flow", "notes", "primary", "headline", "moments", "call", "breakeven", "skip",
              "pressure", "strategies", "trends", "macd_hist", "blend")

HIDE = ('[data-nav="practice"],[data-nav="portfolio"],[data-nav="strategies"],[data-nav="results"],[data-page="practice"],'
        '[data-page="portfolio"],[data-page="strategies"],[data-page="results"],.card:has([data-ticket]),a[href="#strategies"],'
        'a[href="/api/proof.csv"],#setupBar,#watchBox{display:none!important}'
        '.pubnote{padding:8px 16px;text-align:center;font-size:12px;opacity:.8}')
NOTE = ('<p class="pubnote">Research tool, not financial advice. No trading edge has been proven. Backtest results are '
        'hypothetical: they were not real trades and do not promise future results.</p>')
# the page's own script knows these pages, so send a visitor who types one back to Live
GUARD = ('<script>(()=>{const go=()=>{if(/^#(practice|portfolio|strategies|results)$/.test(location.hash))location.hash="live"};'
         'addEventListener("hashchange",go);go()})()</script>')


def mine(rows, key: str = "strategy") -> list:
    return [r for r in rows or [] if r.get(key) == HEADLINE]


def clean_state(s: dict) -> dict:
    out = {k: s[k] for k in STATE_KEYS if k in s}
    ix = s.get("index") or {}
    out["index"] = {"id": ix.get("id"), "status": "", "age": ix.get("age")}
    out["settings"] = {k: v for k, v in (s.get("settings") or {}).items() if k == "min_edge"}
    out["strategies"] = mine(s.get("strategies"), "id")
    if s.get("primary") != HEADLINE:             # the headline is off, so the call on screen is a private strategy's
        out.update(primary=HEADLINE, headline=None, call=None, notes=[], skip=None, breakeven=None)
    out.update(portfolio={}, recording={}, poly=None, old_code=False)
    return out


def clean_calls(c: dict) -> dict:
    own = next(iter(mine(c.get("strategies"), "id")), {})
    def strip(rows):
        return [{k: v for k, v in r.items() if k != "rules_sig"} for r in mine(rows)]
    totals = {k: v for k, v in own.items() if k not in ("id", "name", "active", "streak")}
    return {**totals, "today": {}, "strategies": [own] if own else [],
            "open": strip(c.get("open")), "recent": strip(c.get("recent"))}


def clean(name: str, data: dict) -> dict:
    if name == "state":
        return clean_state(data)
    if name == "calls":
        return clean_calls(data)
    if name == "decisions":
        return {**data, "rows": [{**r, "others": []} for r in data.get("rows", [])]}
    if name == "report":
        if (data.get("strategy") or {}).get("id") != HEADLINE:    # the detailed grade is of another strategy
            return {"missing": True}
        return {**data, "strategies": mine(data.get("strategies"), "id")}
    if name == "blend" and (data.get("strategy_check") or {}).get("id") != HEADLINE:
        return {k: v for k, v in data.items() if k != "strategy_check"}
    return data


app = FastAPI(title="s33k3r", docs_url=None, redoc_url=None, openapi_url=None)
client = httpx.AsyncClient(base_url=BOT, timeout=10)
_cache: dict[str, tuple[float, int, dict]] = {}      # key -> (good until, status, answer)
_locks: dict[str, asyncio.Lock] = {}                 # visitors asking the same thing at once share one trip


async def ask(name: str, query: dict) -> tuple[int, dict]:
    key = f"{name}?{sorted(query.items())}"
    async with _locks.setdefault(key, asyncio.Lock()):
        hit = _cache.get(key)
        if hit and time.monotonic() < hit[0]:
            return hit[1], hit[2]
        try:
            r = await client.get(f"/api/{name}", params=query)
            status = r.status_code
            data = clean(name, r.json()) if status == 200 else {"detail": "Unavailable"}
        except (httpx.HTTPError, ValueError):
            status, data = 502, {"detail": "The bot isn't answering. Trying again."}
        _cache[key] = (time.monotonic() + (KEEP.get(name, 1) if status == 200 else KEEP_FAILED), status, data)
        return status, data


@app.middleware("http")
async def headers(request: Request, call_next):
    r = await call_next(request)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["X-Frame-Options"] = "DENY"
    r.headers["Cache-Control"] = "no-cache"
    return r


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    page = (STATIC / "app.html").read_text()
    page = page.replace("</head>", f"<style>{HIDE}</style>\n</head>")
    return HTMLResponse(page.replace("</main>", f"{NOTE}\n</main>").replace("</body>", f"{GUARD}\n</body>"))


@app.get("/api/{name}")
async def read(name: str, request: Request):
    rules = ALLOWED.get(name)
    if rules is None:
        raise HTTPException(404, "Not found")
    query = {k: v for k, v in request.query_params.items() if k in rules}
    if any(not re.fullmatch(rules[k], v) for k, v in query.items()) or any(k not in query for k in REQUIRED.get(name, ())):
        raise HTTPException(400, "Bad request")
    since = float(query.pop("since", 0))             # trimmed here, so it can't be used to skip the cache
    status, data = await ask(name, query)
    if since and status == 200:
        data = {**data, "bars": [b for b in data.get("bars", []) if b["time"] >= since]}
    return JSONResponse(data, status_code=status)


if __name__ == "__main__":
    import uvicorn

    print(f"s33k3r PUBLIC view-only -> http://{HOST}:{PORT}  (reads {BOT})")
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
