"""Earned grades: a grade only comes from new live calls, at set counts, and calls keep the grade of their time."""
import random
import sqlite3

import pytest
from fastapi.testclient import TestClient

from s33k3r import app as app_mod
from s33k3r import config, earned, proof, public, strategies
from s33k3r.calls import CallLog

T0 = earned.LINES["start"]


def _rows(pnl, price=0.5):
    return [{"pnl": p, "price": price} for p in pnl]


def _mix(n, share, win=0.48, loss=-0.52):
    """`share` of n rounds win, spread evenly."""
    out, w = [], 0
    for i in range(1, n + 1):
        take = round(i * share) > w
        w += take
        out.append(win if take else loss)
    return out


def test_everyone_starts_at_c_and_grades_only_change_at_set_counts():
    assert earned.walk([]) == "C"
    assert earned.walk(_rows(_mix(99, 0.9))) == "C"
    rows = _rows(_mix(399, 0.9))
    assert earned.walk(rows) == "A"
    assert [r["earned"] for r in rows] == ["C"] * 100 + ["B"] * 100 + ["A"] * 199    # filed under the grade held at the time


def test_a_needs_200_rounds_however_good_they_look():
    assert earned.walk(_rows(_mix(199, 1.0))) == "B"
    assert earned.walk(_rows(_mix(200, 1.0))) == "A"


def test_clear_losers_are_retired_for_good():
    rows = _rows(_mix(100, 0.3) + _mix(300, 1.0))
    assert earned.walk(rows) == "retired" and rows[-1]["earned"] == "retired"


def test_old_wins_cannot_hide_a_faded_edge():
    assert earned.judge(_rows(_mix(200, 0.95) + _mix(200, 0.5))) == "C"
    rows = _rows(_mix(200, 0.9) + _mix(100, 0.3))
    assert earned.walk(rows[:200]) == "A" and earned.walk(rows) == "C"               # taken away between counts


def test_favorites_that_have_not_lost_yet_are_not_proven():
    """2 losses in 200 at 95 cents is luck often enough. The seen swings alone would call it certain."""
    pnl = [0.045] * 198 + [-0.955] * 2
    random.Random(1).shuffle(pnl)
    assert earned.judge(_rows(pnl, 0.95)) != "A"


def test_no_edge_almost_never_reaches_a():
    rng, hits = random.Random(5), 0
    for _ in range(200):
        rows = _rows([0.49 if rng.random() < 0.51 else -0.51 for _ in range(1600)])
        hits += earned.walk(rows) == "A" or any(r["earned"] == "A" for r in rows)
    assert hits <= 6


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "COIN", "btc")
    monkeypatch.setattr(config, "WATCH_COINS", ["btc", "eth"])
    (tmp_path / "data" / "eth").mkdir(parents=True)
    out = {}
    for coin, d in (("btc", tmp_path / "data"), ("eth", tmp_path / "data" / "eth")):
        monkeypatch.setattr(config, "DB_PATH", d / "s33k3r.db")
        items = strategies.save(strategies._defaults())
        out[coin] = (d / "s33k3r.db", {s["id"]: proof.rules_sig(s["rules"]) for s in items})
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data" / "s33k3r.db")
    monkeypatch.setitem(earned._saved, "key", None)
    return out


def _seed(home, coin, strategy, n, start=T0, sig=None, share=0.9):
    path, sigs = home[coin]
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    CallLog(db)
    for i, pnl in enumerate(_mix(n, share)):
        t = start + i * 900
        db.execute("INSERT INTO calls (ticker,opened_ts,close_ts,side,price,fee,secs_left,edge,result,pnl,strategy,rules_sig) "
                   "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", [f"{coin}{t}", t, t + 600, "YES", .5, .02, 600, .05,
                                                        "yes" if pnl > 0 else "no", pnl, strategy, sig or sigs[strategy]])
    db.commit()
    db.close()


def test_only_new_calls_under_current_rules_count(home):
    _seed(home, "btc", "math", 50, start=T0 - 90000)            # before counting started
    _seed(home, "btc", "math", 40, sig="b1-oldrules")
    _seed(home, "btc", "math", 7, start=T0 + 900000, sig="late")  # the old, late prices
    _seed(home, "btc", "math", 120, start=T0 + 1000000)
    d = earned.build(["btc", "eth"], now=T0 + 2000000)
    b = next(x for x in d["board"] if x["id"] == "math" and x["coin"] == "btc")
    assert (b["n"], b["before"], b["grade"], b["next"]) == (120, 90, "B", 200)
    assert len(d["calls"]) == 210 and sum(r.get("earned") is None for r in d["calls"]) == 90
    assert next(x for x in d["board"] if x["id"] == "math" and x["coin"] == "eth")["n"] == 0    # each coin earns its own


def test_page_filters(home):
    _seed(home, "btc", "math", 120)
    _seed(home, "eth", "strong_momentum", 30, share=0.2)
    c = TestClient(app_mod.app)
    get = lambda q="": c.get("/api/results" + q)  # noqa: E731
    assert get().json()["score"]["n"] == 150
    assert get("?grade=B").json()["score"]["n"] == 20
    assert get("?coin=eth").json()["score"]["wins"] == 6 and get("?setup=math").json()["score"]["n"] == 120
    d = get("?grade=A").json()
    assert d["score"]["avg"] is None and d["calls"] == [] and d["curve"] == [[0, 0.0]]
    assert get("?coin=zzz").status_code == 400 and get("?grade=Z").status_code == 400 and get("?days=-1").status_code == 400


def test_works_before_the_first_call(home):
    d = earned.results(["btc", "eth"])
    assert d["score"]["n"] == 0 and {b["grade"] for b in d["board"]} == {"C"}


def test_calls_in_the_same_round_are_not_extra_proof():
    one = [{"pnl": p, "close_ts": i, "opened_ts": i} for i, p in enumerate(_mix(50, 0.6))]
    s, d = earned.score(one), earned.score(one + one)
    assert d["n"] == 100 and d["lo"] == pytest.approx(s["lo"]) and d["hi"] == pytest.approx(s["hi"])


def test_visitors_do_not_see_results():
    c = TestClient(public.app)
    assert c.get("/api/results").status_code == 404 and '[data-nav="results"]' in c.get("/").text
