"""The members' site: nothing private gets out, nothing can be changed, and only paying members get in."""
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from s33k3r import members

ENV = {"WHOP_CLIENT_ID": "app_x", "WHOP_API_KEY": "key", "WHOP_PRODUCT_ID": "prod_x",
       "MEMBERS_URL": "https://app.example.com", "SESSION_SECRET": "s" * 40}
STATE = {"mode": "SIM", "now": 1, "portfolio": {"connected": True, "balance": 1234.5}, "errors": {"k": "/home/me/key.pem"},
         "poly": {"up_ask": 0.5}, "index": {"id": "BRTI", "status": "needs your Kalshi key"}, "brand_new": "secret"}


def make(has_access=True, whop_down=False):
    seen, paid = [], {"ok": has_access, "down": whop_down}

    def bot(req):
        seen.append((req.method, req.url.path))
        return httpx.Response(200, json=STATE)

    def whop(req):
        if paid["down"]:
            return httpx.Response(500)
        if req.url.path == "/oauth/token":
            return httpx.Response(200, json={"access_token": "t"})
        if req.url.path == "/oauth/userinfo":
            return httpx.Response(200, json={"sub": "user_1"})
        assert req.url.path == "/api/v1/users/user_1/access/prod_x"
        return httpx.Response(200, json={"has_access": paid["ok"]})

    cfg = members.Settings(ENV)
    app = members.create_app(cfg, httpx.AsyncClient(transport=httpx.MockTransport(bot), base_url="http://bot"),
                             httpx.AsyncClient(transport=httpx.MockTransport(whop), base_url="http://whop"))
    return TestClient(app, base_url=ENV["MEMBERS_URL"], follow_redirects=False), seen, paid


def sign_in(c):
    state = parse_qs(urlsplit(c.get("/login").headers["location"]).query)["state"][0]
    return c.get(f"/auth/callback?code=abc&state={state}")


@pytest.mark.parametrize("path", ["/", "/api/state", "/api/proof", "/static/app.js"])
def test_strangers_get_nothing(path):
    c, seen, _ = make()
    assert c.get(path).status_code == 401 and not seen


def test_a_member_sees_state_without_anything_private():
    c, _, _ = make()
    assert sign_in(c).status_code == 302
    s = c.get("/api/state").json()
    assert s["portfolio"] == {"connected": False} and s["errors"] == {} and s["poly"] is None
    assert s["index"]["status"] == "off" and "brand_new" not in s


def test_nothing_can_be_changed_or_read_outside_the_list():
    c, seen, _ = make()
    sign_in(c)
    for path in ("/api/portfolio/settlements?start=0&end=1", "/api/practice", "/api/rules", "/api/history", "/classic"):
        assert c.get(path).status_code == 404, path
    for method, path in (("post", "/api/rules"), ("post", "/api/strategies"), ("post", "/api/strategies/x"),
                         ("delete", "/api/strategies/x"), ("post", "/api/practice/reset")):
        assert getattr(c, method)(path).status_code in (404, 405), path
    assert not seen


def test_every_allowed_address_exists_on_the_bot():
    from s33k3r.app import app
    assert set(members.ALLOWED) <= {r.path for r in app.routes if "GET" in getattr(r, "methods", ())}


def test_no_plan_no_entry_and_a_cancelled_plan_stops_working(monkeypatch):
    c, _, _ = make(has_access=False)
    sign_in(c)
    assert c.get("/api/state").status_code == 403
    c, _, paid = make()
    sign_in(c)
    assert c.get("/api/state").status_code == 200
    paid["ok"] = False
    later = time.time() + members.RECHECK_SECS + 1
    monkeypatch.setattr(members.time, "time", lambda: later)
    assert c.get("/api/state").status_code == 403


def test_whop_outage_is_forgiven_only_for_a_while(monkeypatch):
    c, _, paid = make()
    sign_in(c)
    assert c.get("/api/state").status_code == 200
    paid["down"], start = True, time.time()
    monkeypatch.setattr(members.time, "time", lambda: start + members.RECHECK_SECS + 1)
    assert c.get("/api/state").status_code == 200
    monkeypatch.setattr(members.time, "time", lambda: start + members.GRACE_SECS + 1)
    assert c.get("/api/state").status_code == 403


def test_forged_cookies_and_wrong_login_state_are_refused():
    c, _, _ = make()
    c.cookies.set("s33k_session", members.sign(b"wrong" * 8, {"sub": "user_1", "exp": time.time() + 99}))
    assert c.get("/api/state").status_code == 401
    c.get("/login")
    assert c.get("/auth/callback?code=abc&state=nope").status_code == 400


def test_page_hides_private_pages_and_carries_the_warning():
    c, _, _ = make()
    sign_in(c)
    page = c.get("/").text
    assert "data-nav=portfolio" in page and page.count(members.DISCLAIMER) == 3
