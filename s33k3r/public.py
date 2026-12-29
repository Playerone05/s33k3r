"""Public view-only front window:  python -m s33k3r.public   then open http://localhost:8080

A separate program for visitors. It has no engine, database or Kalshi key, and it has no page that changes anything.
It asks the private bot (port 8000) for a short list of things, drops what is private, and passes the rest on.
Anything not listed here does not exist for a visitor. It is NOT a paywall yet: everyone who can reach it sees it.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

STATIC = Path(__file__).parent / "static"
BOT = os.environ.get("S33K3R_BOT_URL", "http://127.0.0.1:8000")
HOST = os.environ.get("S33K3R_PUBLIC_HOST", "127.0.0.1")     # keep it local; HTTPS goes in front
PORT = int(os.environ.get("S33K3R_PUBLIC_PORT", "8080"))

NUM = r"\d{1,12}(\.\d{1,6})?"
# path -> the only query settings a visitor may send
ALLOWED: dict[str, dict[str, str]] = {
    "state": {}, "calls": {}, "proof": {}, "report": {}, "blend": {}, "markets": {},
    "chart": {"view": r"15m|1H|4H"},
    "candles": {"coin": r"[a-z]{2,5}", "tf": r"\d{1,4}", "since": NUM},
    "decisions": {"n": r"\d{1,3}"},
}
# the only parts of the bot's live state a visitor gets. New keys stay private until they're added here.
STATE_KEYS = ("mode", "coin", "series_ticker", "now", "market", "tick", "strike_source", "mid", "series", "price_age",
              "kalshi_age", "book", "flow", "notes", "primary", "headline", "moments", "call", "breakeven", "skip",
              "pressure", "strategies", "trends", "macd_hist", "blend")

HIDE = ('[data-nav="practice"],[data-nav="portfolio"],[data-nav="strategies"],[data-page="practice"],'
        '[data-page="portfolio"],[data-page="strategies"],.card:has([data-ticket]),a[href="#strategies"],'
        'a[href="/api/proof.csv"],#setupBar,#watchBox{display:none!important}'
        '.pubnote{padding:8px 16px;text-align:center;font-size:12px;opacity:.8}')
NOTE = ('<p class="pubnote">Research tool, not financial advice. No trading edge has been proven. Backtest results are '
        'hypothetical: they were not real trades and do not promise future results.</p>')
# the page's own script knows these pages, so send a visitor who types one back to Live
GUARD = ('<script>(()=>{const go=()=>{if(/^#(practice|portfolio|strategies)$/.test(location.hash))location.hash="live"};'
         'addEventListener("hashchange",go);go()})()</script>')


def clean_state(s: dict) -> dict:
    out = {k: s[k] for k in STATE_KEYS if k in s}
    ix = s.get("index") or {}
    out["index"] = {"id": ix.get("id"), "status": "", "age": ix.get("age")}
    out["settings"] = {k: v for k, v in (s.get("settings") or {}).items() if k == "min_edge"}
    out.update(portfolio={}, recording={}, poly=None, old_code=False)
    return out


app = FastAPI(title="s33k3r", docs_url=None, redoc_url=None, openapi_url=None)
client = httpx.AsyncClient(base_url=BOT, timeout=10)
_cache: dict[str, tuple[float, int, object]] = {}            # many visitors, one question to the bot per second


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
    if any(not re.fullmatch(rules[k], v) for k, v in query.items()):
        raise HTTPException(400, "Bad request")
    key = f"{name}?{sorted(query.items())}"
    hit = _cache.get(key)
    if not hit or time.monotonic() - hit[0] > 1:
        try:
            r = await client.get(f"/api/{name}", params=query)
            data = r.json() if r.status_code == 200 else {"detail": "Unavailable"}
        except (httpx.HTTPError, ValueError):
            raise HTTPException(502, "The bot isn't answering. Trying again.") from None
        if name == "state" and r.status_code == 200:
            data = clean_state(data)
        if len(_cache) > 500:
            _cache.clear()
        hit = _cache[key] = (time.monotonic(), r.status_code, data)
    return JSONResponse(hit[2], status_code=hit[1])


if __name__ == "__main__":
    import uvicorn

    print(f"s33k3r PUBLIC view-only -> http://{HOST}:{PORT}  (reads {BOT})")
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
