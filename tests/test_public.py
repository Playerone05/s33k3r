"""The public front window must never let a visitor change anything or see private data."""
import httpx
import pytest
from fastapi.testclient import TestClient

from s33k3r import public

SECRET = {"connected": True, "balance": 1234.5}


@pytest.fixture
def site(monkeypatch):
    seen = []

    def bot(request):
        seen.append((request.method, request.url.path, dict(request.url.params)))
        return httpx.Response(200, json={"coin": "btc", "portfolio": SECRET, "errors": {"x": "/home/me"},
                                         "brand_new_key": 1, "index": {"id": "BRTI", "status": "secret", "saved": 9},
                                         "settings": {"min_edge": .05, "bankroll": 500}})

    monkeypatch.setattr(public, "client", httpx.AsyncClient(base_url="http://bot", transport=httpx.MockTransport(bot)))
    public._cache.clear()
    return TestClient(public.app), seen


def test_state_drops_private_and_unknown_parts(site):
    d = site[0].get("/api/state").json()
    assert d["coin"] == "btc" and d["portfolio"] == {} and d["settings"] == {"min_edge": .05}
    assert "errors" not in d and "brand_new_key" not in d and d["index"]["status"] == ""


@pytest.mark.parametrize("path", ["/api/portfolio/settlements?start=0&end=1", "/api/practice", "/api/rules",
                                  "/api/strategies", "/api/scans", "/api/proof.csv", "/api/history", "/docs",
                                  "/openapi.json", "/api/%2e%2e/rules", "/api/state/../rules"])
def test_unlisted_pages_never_reach_the_bot(site, path):
    assert site[0].get(path).status_code == 404
    assert not any(p != "/api/state" for _, p, _ in site[1])


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
@pytest.mark.parametrize("path", ["/api/rules", "/api/strategies", "/api/practice/buy", "/api/state"])
def test_nothing_can_be_changed(site, method, path):
    assert getattr(site[0], method)(path).status_code in (404, 405)
    assert site[1] == []


def test_only_listed_settings_are_passed_on(site):
    assert site[0].get("/api/chart?view=1H&evil=1").status_code == 200
    assert site[1][-1] == ("GET", "/api/chart", {"view": "1H"})
    assert site[0].get("/api/chart?view=../x").status_code == 400


def test_page_hides_private_tabs_and_warns(site):
    page = site[0].get("/").text
    assert '[data-nav="portfolio"]' in page and "not financial advice" in page
