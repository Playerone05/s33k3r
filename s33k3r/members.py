"""Members' site: a locked, view-only front door to the bot, for people who paid on Whop.

    python -m s33k3r.members          (setup: deploy/members.md)

It is a separate program from the bot. It shows only the pages listed in ALLOWED, asking the bot on this
computer for each one. Anything not listed (your Kalshi account, settings, strategy switches, practice
trading, Polymarket prices) does not exist here. Only GET is passed on, so a member can't change anything.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from . import config  # noqa: F401  (loads .env)

STATIC = Path(__file__).parent / "static"
SESSION_SECS = 7 * 86400       # sign in again after a week
RECHECK_SECS = 300             # ask Whop again this often, so a cancelled plan stops working
GRACE_SECS = 1800              # if Whop can't be reached, trust its last "yes" for this long

# page -> seconds one answer is reused, so fifty members cost the bot about the same as one
ALLOWED = {"/api/state": 1, "/api/chart": 1, "/api/candles": 1, "/api/markets": 3, "/api/calls": 5,
           "/api/decisions": 5, "/api/scans": 10, "/api/strategies": 10, "/api/proof": 15, "/api/proof.csv": 30,
           "/api/report": 60, "/api/blend": 60}
# the parts of /api/state members get. A new part added to the bot stays private until it's listed here.
STATE_KEYS = ("mode", "coin", "series_ticker", "now", "market", "tick", "strike_source", "mid", "series",
              "price_age", "kalshi_age", "book", "book_rows", "flow", "flow_rows", "settings", "notes",
              "primary", "headline", "moments", "call", "breakeven", "skip", "pressure", "strategies",
              "trends", "macd_hist", "blend")

# 17 CFR 4.41(b): this exact statement goes with any simulated or hypothetical result
DISCLAIMER = ("These results are based on simulated or hypothetical performance results that have certain inherent "
              "limitations. Unlike the results shown in an actual performance record, these results do not represent "
              "actual trading. Also, because these trades have not actually been executed, these results may have "
              "under-or over-compensated for the impact, if any, of certain market factors, such as lack of liquidity. "
              "Simulated or hypothetical trading programs in general are also subject to the fact that they are "
              "designed with the benefit of hindsight. No representation is being made that any account will or is "
              "likely to achieve profits or losses similar to these being shown.")

HIDE_CSS = """<style>
nav a[data-nav=practice], nav a[data-nav=portfolio], .page[data-page=practice], .page[data-page=portfolio],
.card:has(.ticket), .ticket, [data-flip], #setupBar, #vsCard, a[href="#practice"], a[href="#portfolio"] { display: none !important; }
.members-note { max-width: 900px; margin: 24px auto; padding: 0 16px; font-size: 12px; line-height: 1.6; opacity: .75; }
</style>"""


class Settings:
    def __init__(self, env=os.environ):
        need = ("WHOP_CLIENT_ID", "WHOP_API_KEY", "WHOP_PRODUCT_ID", "MEMBERS_URL", "SESSION_SECRET")
        missing = [k for k in need if not env.get(k)]
        if missing:
            raise SystemExit("Missing in .env: " + ", ".join(missing) + " (see deploy/members.md)")
        if len(env["SESSION_SECRET"]) < 32:
            raise SystemExit("SESSION_SECRET is too short. Make one with: openssl rand -hex 32")
        self.client_id = env["WHOP_CLIENT_ID"]
        self.client_secret = env.get("WHOP_CLIENT_SECRET", "")
        self.api_key = env["WHOP_API_KEY"]
        self.product_id = env["WHOP_PRODUCT_ID"]
        self.url = env["MEMBERS_URL"].rstrip("/")
        self.secret = env["SESSION_SECRET"].encode()
        self.bot = env.get("BOT_URL", "http://127.0.0.1:8000").rstrip("/")
        self.whop = env.get("WHOP_API_BASE", "https://api.whop.com").rstrip("/")


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def sign(secret: bytes, data: dict) -> str:
    body = _b64(json.dumps(data).encode())
    return body + "." + _b64(hmac.new(secret, body.encode(), hashlib.sha256).digest())


def unsign(secret: bytes, token: str | None) -> dict | None:
    """The data inside a cookie, or None if it was changed, forged or has expired."""
    try:
        body, mac = (token or "").split(".")
        if not hmac.compare_digest(mac.encode(), _b64(hmac.new(secret, body.encode(), hashlib.sha256).digest()).encode()):
            return None
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        return data if data["exp"] > time.time() else None
    except (ValueError, KeyError, TypeError):
        return None


def public_state(s: dict) -> dict:
    out = {k: s[k] for k in STATE_KEYS if k in s}
    ix = s.get("index") or {}
    out["index"] = {"id": ix.get("id"), "status": "live" if ix.get("status") == "live" else "off",
                    "value": ix.get("value"), "age": ix.get("age"), "saved": 0}
    # fixed values, so the page shows no account, no setup warnings and no second market
    out.update(portfolio={"connected": False}, errors={}, recording={}, poly=None, old_code=False)
    return out


def _page(title: str, text: str, link: str = "", label: str = "") -> str:
    button = f'<p><a href="{link}">{label}</a></p>' if link else ""
    return (f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>s33k3r</title><body style="background:#07060E;color:#EDEBFA;font:16px/1.6 system-ui;'
            f'text-align:center;padding:12vh 20px"><style>a{{color:#9B87FF;font-weight:700}}</style>'
            f'<img src="/static/brand/mark-round-128.png" alt="" width="96"><h1>{title}</h1><p>{text}</p>{button}'
            f'<p style="max-width:640px;margin:48px auto;font-size:12px;opacity:.7">s33k3r is a research tool, not '
            f'financial advice. It places no trades. Trading can lose money, and no edge has been proven.</p>')


def create_app(cfg: Settings, bot: httpx.AsyncClient | None = None, whop: httpx.AsyncClient | None = None) -> FastAPI:
    app = FastAPI(title="s33k3r members", docs_url=None, redoc_url=None, openapi_url=None)
    bot = bot or httpx.AsyncClient(base_url=cfg.bot, timeout=15)
    whop = whop or httpx.AsyncClient(base_url=cfg.whop, timeout=15)
    cache: dict[str, tuple[float, int, bytes, str]] = {}
    access: dict[str, tuple[float, bool]] = {}          # user id -> (when asked, answer)
    secure = cfg.url.startswith("https://")
    redirect_uri = cfg.url + "/auth/callback"

    def set_cookie(r: Response, name: str, data: dict, secs: int) -> None:
        r.set_cookie(name, sign(cfg.secret, {**data, "exp": time.time() + secs}), max_age=secs,
                     httponly=True, secure=secure, samesite="lax")

    async def paid(user: str) -> bool:
        asked, ok = access.get(user, (0.0, False))
        if time.time() - asked < RECHECK_SECS:
            return ok
        try:
            r = await whop.get(f"/api/v1/users/{user}/access/{cfg.product_id}",
                               headers={"Authorization": f"Bearer {cfg.api_key}"})
            r.raise_for_status()
            answer = r.json().get("has_access") is True
        except (httpx.HTTPError, ValueError, AttributeError):
            return ok and time.time() - asked < GRACE_SECS
        access[user] = (time.time(), answer)
        return answer

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        open_to_all = (path in ("/login", "/logout", "/auth/callback", "/healthz")
                       or path.startswith(("/static/brand/", "/static/fonts/")))
        if not open_to_all:
            session = unsign(cfg.secret, request.cookies.get("s33k_session"))
            if not session:
                if path.startswith("/api/"):
                    return JSONResponse({"detail": "Please sign in."}, 401)
                return HTMLResponse(_page("s33k3r members", "Sign in with the Whop account you bought with.",
                                          "/login", "Sign in with Whop"), 401)
            if not await paid(session["sub"]):
                if path.startswith("/api/"):
                    return JSONResponse({"detail": "No active membership."}, 403)
                return HTMLResponse(_page("No active membership", "This Whop account doesn't have a current plan.",
                                          "/logout", "Sign in with another account"), 403)
        r = await call_next(request)
        r.headers["Cache-Control"] = "private, no-cache"
        r.headers["X-Frame-Options"] = "DENY"
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Referrer-Policy"] = "same-origin"
        return r

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/login")
    def login():
        verifier, state = secrets.token_urlsafe(48), secrets.token_urlsafe(24)
        query = urlencode({"response_type": "code", "client_id": cfg.client_id, "redirect_uri": redirect_uri,
                           "scope": "openid profile", "state": state, "nonce": secrets.token_urlsafe(16),
                           "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()),
                           "code_challenge_method": "S256"})
        r = RedirectResponse(f"{cfg.whop}/oauth/authorize?{query}", 302)
        set_cookie(r, "s33k_login", {"v": verifier, "s": state}, 600)
        return r

    @app.get("/auth/callback")
    async def callback(request: Request, code: str = "", state: str = ""):
        retry = HTMLResponse(_page("Sign-in didn't finish", "Please try again.", "/login", "Sign in with Whop"), 400)
        started = unsign(cfg.secret, request.cookies.get("s33k_login"))
        if not code or not started or not hmac.compare_digest(state.encode(), started["s"].encode()):
            return retry
        form = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
                "client_id": cfg.client_id, "code_verifier": started["v"]}
        if cfg.client_secret:
            form["client_secret"] = cfg.client_secret
        try:
            t = await whop.post("/oauth/token", json=form)
            t.raise_for_status()
            me = await whop.get("/oauth/userinfo", headers={"Authorization": f"Bearer {t.json()['access_token']}"})
            me.raise_for_status()
            user = str(me.json()["sub"])
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return retry
        if not user.replace("_", "").isalnum():          # it goes into a Whop address
            return retry
        access.pop(user, None)                           # ask again: they may have just paid
        r = RedirectResponse("/", 302)
        set_cookie(r, "s33k_session", {"sub": user}, SESSION_SECS)
        r.delete_cookie("s33k_login")
        return r

    @app.get("/logout")
    def logout():
        r = HTMLResponse(_page("Signed out", "Come back any time.", "/login", "Sign in with Whop"))
        r.delete_cookie("s33k_session")
        return r

    @app.get("/")
    def index():
        page = (STATIC / "app.html").read_text()
        note = f'<div class="members-note"><p>{DISCLAIMER}</p><p>Not financial advice. <a href="/logout">Sign out</a></p></div>'
        # hidden pages are still reachable by address, so send those back to Live
        script = ('<script>addEventListener("hashchange",()=>{if(/^#(practice|portfolio)$/.test(location.hash))'
                  'location.hash="live"});if(/^#(practice|portfolio)$/.test(location.hash))location.hash="live"</script>')
        # 4.41(b) wants the statement right beside results, so it also tops those two pages
        for name in ("proof", "backtests"):
            page = re.sub(rf'(<section class="page" data-page="{name}"[^>]*>)', lambda m: m[1] + f'<p class="members-note">{DISCLAIMER}</p>', page, count=1)
        page = page.replace("</head>", HIDE_CSS + script + "</head>", 1).replace("</body>", note + "</body>", 1)
        return HTMLResponse(page)

    async def passthrough(request: Request):
        path = request.url.path
        key = path + "?" + request.url.query
        hit = cache.get(key)
        if not hit or time.time() - hit[0] >= ALLOWED[path]:
            try:
                r = await bot.get(path, params=request.query_params)
            except httpx.HTTPError:
                raise HTTPException(502, "The bot isn't answering. Trying again.") from None
            body, kind = r.content, r.headers.get("content-type", "application/json")
            if r.status_code != 200:                     # never pass the bot's own error text along
                raise HTTPException(r.status_code if r.status_code in (400, 404) else 502, "Not available.")
            if path == "/api/state":
                body = json.dumps(public_state(r.json())).encode()
            if len(cache) >= 500:
                cache.clear()
            hit = cache[key] = (time.time(), 200, body, kind)
        return Response(hit[2], hit[1], media_type=hit[3])

    for path in ALLOWED:
        app.add_api_route(path, passthrough, methods=["GET"])
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(create_app(Settings()), host="127.0.0.1", port=int(os.environ.get("MEMBERS_PORT", 8080)),
                log_level="warning")
