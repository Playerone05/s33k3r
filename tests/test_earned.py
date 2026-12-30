"""Earned grades: a grade only comes from new live calls, at set counts, and calls keep the grade of their time."""
import json
import random
import sqlite3

import pytest
from fastapi.testclient import TestClient

from s33k3r import app as app_mod
from s33k3r import config, earned, proof, public, strategies
from s33k3r.calls import CallLog

T0 = earned.LINES["start"]


def _rows(pnl, price=0.5):
    return [{"pnl": p, "price": price, "opened_ts": i * 900, "settled_ts": i * 900 + 700} for i, p in enumerate(pnl)]


def _grade(rows):
    return earned.walk(rows)[0]


def _mix(n, share, win=0.48, loss=-0.52):
    """`share` of n rounds win, spread evenly."""
    out, w = [], 0
    for i in range(1, n + 1):
        take = round(i * share) > w
        w += take
        out.append(win if take else loss)
    return out


def test_everyone_starts_at_c_and_grades_only_change_at_set_counts():
    assert _grade([]) == "C"
    assert _grade(_rows(_mix(99, 0.9))) == "C"
    rows = _rows(_mix(399, 0.9))
    assert _grade(rows) == "A"
    assert [r["earned"] for r in rows] == ["C"] * 100 + ["B"] * 100 + ["A"] * 199    # filed under the grade held at the time


def test_a_needs_200_rounds_however_good_they_look():
    assert _grade(_rows(_mix(199, 1.0))) == "B"
    assert _grade(_rows(_mix(200, 1.0))) == "A"


def test_clear_losers_are_retired_for_good():
    rows = _rows(_mix(100, 0.3) + _mix(300, 1.0))
    assert _grade(rows) == "retired" and rows[-1]["earned"] == "retired"


def test_old_wins_cannot_hide_a_faded_edge():
    assert earned.judge(_rows(_mix(200, 0.95) + _mix(200, 0.5))) == "C"
    rows = _rows(_mix(200, 0.9) + _mix(100, 0.3))
    assert _grade(rows[:200]) == "A" and _grade(rows) == "C"               # taken away between counts


def test_favorites_that_have_not_lost_yet_are_not_proven():
    """2 losses in 200 at 95 cents is luck often enough. The seen swings alone would call it certain."""
    pnl = [0.045] * 198 + [-0.955] * 2
    random.Random(1).shuffle(pnl)
    assert earned.judge(_rows(pnl, 0.95)) != "A"


def test_no_edge_almost_never_reaches_a():
    rng, hits = random.Random(5), 0
    for _ in range(200):
        rows = _rows([0.49 if rng.random() < 0.51 else -0.51 for _ in range(1600)])
        hits += _grade(rows) == "A" or any(r["earned"] == "A" for r in rows)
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
    assert (b["n"], b["grade"], b["next"]) == (120, "B", 200)
    assert len(d["calls"]) == 210 and sum(r.get("earned") is None for r in d["calls"]) == 50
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
    assert get("?days=1" + "0" * 310).status_code == 400


def test_works_before_the_first_call(home):
    d = earned.results(["btc", "eth"])
    assert d["score"]["n"] == 0 and {b["grade"] for b in d["board"]} == {"C"}


def test_calls_in_the_same_round_are_not_extra_proof():
    one = [{"pnl": p, "close_ts": i, "opened_ts": i, "price": .5} for i, p in enumerate(_mix(50, 0.6))]
    s, d = earned.score(one), earned.score(one + one)
    assert d["n"] == 100 and (d["hi"] - d["lo"]) == pytest.approx(s["hi"] - s["lo"], rel=.03)


def test_visitors_do_not_see_results():
    c = TestClient(public.app)
    assert c.get("/api/results").status_code == 404 and '[data-nav="results"]' in c.get("/").text


def test_built_in_strategies_count_without_a_saved_file(home):
    _seed(home, "btc", "math", 150)
    f = home["btc"][0].parent / "strategies.json"
    text = f.read_text()
    f.unlink()
    earned._good.clear()
    b = {x["id"]: x for x in earned.build(["btc"])["board"]}
    assert b["math"]["n"] == 150 and b["early_blend"]["active"] and not f.exists()       # and it never writes one
    f.write_text(text[:200])                                                                # caught half-written
    assert {x["id"]: x["n"] for x in earned.build(["btc"])["board"]}["math"] == 150


def test_a_rule_added_later_does_not_break_the_fingerprint(home):
    _seed(home, "btc", "math", 150)
    f = home["btc"][0].parent / "strategies.json"
    raw = json.loads(f.read_text())
    for s in raw["strategies"]:
        s["rules"].pop("setup_fresh_secs")
    raw["strategies"].append({"name": "no id"})
    f.write_text(json.dumps(raw))
    assert {x["id"]: x["n"] for x in earned.build(["btc"])["board"]}["math"] == 150


@pytest.mark.parametrize("change", ["rules", "delete"])
def test_changing_a_loser_does_not_flatter_a(home, change):
    _seed(home, "btc", "math", 200, share=.9)
    _seed(home, "btc", "math", 60, start=T0 + 200 * 900, share=.4)
    a = lambda: earned.score([r for r in earned.build(["btc"])["calls"] if r.get("earned") == "A"])  # noqa: E731
    before = a()
    strategies.delete("math") if change == "delete" else strategies.update("math", {"rules": {"min_edge": .09}})
    assert before["n"] == 60 and a() == before
    b = [x for x in earned.build(["btc"])["board"] if x["id"] == "math"]
    assert not b if change == "delete" else (b[0]["grade"], b[0]["n"]) == ("C", 0)


def test_a_copy_shares_the_record_and_rounds_count_once(home):
    _seed(home, "btc", "math", 120, share=.2)
    strategies.create("Fresh start", "math", active=True)
    _seed(home, "btc", "fresh_start", 120, share=.2, sig=home["btc"][1]["math"])
    b = {x["id"]: (x["grade"], x["n"]) for x in earned.build(["btc"])["board"]}
    assert b["fresh_start"] == b["math"] == ("retired", 120)


def test_a_late_result_does_not_change_older_grades():
    rows = _rows(_mix(150, .9))
    earned.walk(rows)
    was = [r["earned"] for r in rows]
    late = [{"pnl": -.52, "price": .5, "opened_ts": 40 * 900 + i, "settled_ts": 1e9 + i} for i in range(10)]
    earned.walk(rows + late)
    assert [r["earned"] for r in rows] == was
    assert rows[99]["earned"] == "C" and rows[100]["earned"] == "B"


def test_likely_range_is_not_fooled_by_lucky_favorites():
    s = earned.score([{"pnl": .093, "price": .9, "opened_ts": i, "close_ts": i} for i in range(120)])
    assert s["lo"] < .05 and s["hi"] > .13


def test_plain_words_match_what_happened():
    assert "Not enough" in earned.why("C", 60) and "No clear edge" in earned.why("C", 300)
    grade, lost = earned.walk(_rows(_mix(200, .9) + _mix(100, .3)))
    assert (grade, lost) == ("C", True) and "Lost its grade" in earned.why(grade, 300, lost)


def test_unreadable_database_is_empty_not_an_error(home):
    (home["btc"][0]).mkdir()
    assert earned.results(["btc"])["score"]["n"] == 0


def _strong(home, coin):
    """Proof only counts grade-A calls, so give these a big edge."""
    db = sqlite3.connect(home[coin][0])
    db.execute("UPDATE calls SET edge=.2")
    db.commit()
    db.close()


def test_proof_reads_every_coins_real_setup(home, capsys):
    """Watching a second coin, or running `s33k proof`, crashed on the saved strategies file."""
    for coin in ("btc", "eth"):
        assert proof.current_sig(coin, "early_blend") == home[coin][1]["early_blend"]
    assert proof.current_sig("btc", "gone") is None and proof.current_sig("sol", "early_blend") is None
    _seed(home, "eth", "early_blend", 3)
    _seed(home, "eth", "early_blend", 2, start=T0 + 90000, sig="b1-olderrules")
    _strong(home, "eth")
    d = proof.build("early_blend", ["btc", "eth"], "btc", own_sig=home["btc"][1]["early_blend"])
    eth = next(c for c in d["coins"] if c["coin"] == "eth")
    assert (eth["n"], eth["older_rules"]) == (3, 2)
    proof.main()
    assert "live proof" in capsys.readouterr().out


def test_proof_uses_built_in_rules_when_nothing_was_saved(home):
    """A coin nobody changed has no saved file: calls made under older rules must still be left out."""
    _seed(home, "eth", "early_blend", 3)
    _seed(home, "eth", "early_blend", 2, start=T0 + 90000, sig="b1-olderrules")
    _strong(home, "eth")
    (home["eth"][0].parent / "strategies.json").unlink()
    earned._good.clear()
    d = proof.build("early_blend", ["btc", "eth"], "btc", own_sig=home["btc"][1]["early_blend"])
    eth = next(c for c in d["coins"] if c["coin"] == "eth")
    assert (eth["n"], eth["older_rules"]) == (3, 2)


def test_proof_page_works_with_two_coins(home):
    c = TestClient(app_mod.app)
    assert c.get("/api/proof").status_code == 200 and c.get("/api/proof.csv").status_code == 200
