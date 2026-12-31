"""Keep the terminal shell wired to the existing pages and brand assets."""
from pathlib import Path
from html.parser import HTMLParser


class Shell(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = {}
        self.links = {}
        self.pages = set()
        self.assets = set()
        self.tickets = 0
        self.live_practice_ids = set()
        self.page = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            assert a["id"] not in self.ids
            self.ids[a["id"]] = (tag, a)
        if "data-nav" in a:
            self.links[a["data-nav"]] = a["href"]
        if "data-page" in a:
            self.pages.add(a["data-page"])
            self.page = a["data-page"]
        if "data-ticket" in a:
            self.tickets += 1
            assert self.page == "live"
        if self.page == "live" and "id" in a:
            self.live_practice_ids.add(a["id"])
        if tag == "img":
            self.assets.add(a.get("src"))


def test_terminal_keeps_routes_and_brand():
    root = Path(__file__).resolve().parents[1] / "s33k3r" / "static"
    shell = Shell()
    shell.feed((root / "app.html").read_text())
    expected = {"live", "markets", "charts", "portfolio",
                "strategies", "results", "proof", "backtests"}
    assert shell.links == {page: "#" + page for page in expected}
    assert shell.pages == expected
    for asset in ("mark-round-128.png", "logo-owl-640.jpg", "owl-face.webp"):
        assert "/static/brand/" + asset in shell.assets
    for key in ("stars", "sweep", "customize", "preferences", "navToggle", "researchToggle"):
        assert key in shell.ids
    assert shell.ids["navToggle"][1]["aria-controls"] == "terminalNav"
    assert shell.ids["researchToggle"][1]["aria-controls"] == "researchLinks"
    assert shell.ids["preferences"][0] == "dialog"


def test_practice_is_part_of_live():
    root = Path(__file__).resolve().parents[1] / "s33k3r" / "static"
    shell = Shell()
    shell.feed((root / "app.html").read_text())
    assert shell.tickets == 1
    assert {"practicePanel", "practiceAccount", "ptOpen", "ptBal", "ptRows",
            "ptPlot", "ptReset", "dailyLimits", "buyCap", "lossCap",
            "riskUsage", "saveLimits"} <= shell.live_practice_ids
    assert shell.ids["practiceAccount"][0] == "details"
    assert 'location.hash === "#practice"' in (root / "app.js").read_text()


def test_live_signal_summary_has_model_and_decision_labels():
    root = Path(__file__).resolve().parents[1] / "s33k3r" / "static"
    shell = Shell()
    shell.feed((root / "app.html").read_text())
    assert {"signalSummary", "sgClock", "sgTimeBar", "sgUp", "sgDown", "sgState",
            "sgModel", "sgDecision", "sgReason", "sgGap", "sgMove", "sgTypical",
            "sgMarket", "sgUpArc", "sgDownArc", "sgMarker"} <= shell.live_practice_ids
    assert "Model estimate, not a trade recommendation. Watch only." in (root / "app.html").read_text()


def test_chart_first_workspace_retains_market_and_practice_controls():
    root = Path(__file__).resolve().parents[1] / "s33k3r" / "static"
    html = (root / "app.html").read_text()
    shell = Shell()
    shell.feed(html)
    assert {"tgNow", "tgTarget", "tgDist", "ringTime", "tgRound", "marketContext",
            "kTxt", "oTxt", "upEdge", "dnEdge", "railMe", "callBox", "takeBox",
            "practicePanel", "chart", "callCard", "pBar"} <= shell.live_practice_ids
    assert shell.ids["marketContext"][0] == "details"
    assert html.index('class="strip market-strip"') < html.index('id="chart"') < html.index('id="practicePanel"')
    assert html.index('id="callBox"') < html.index('id="marketContext"')
    assert html.index('id="takeBox"') < html.index('id="marketContext"')
    assert shell.tickets == 1
