"""Nightly job: a worse or broken model must never replace the live one, and nothing else gets changed."""
import json
import math
import sqlite3

import pytest

from s33k3r import blend, carry, config, history, nightly

NOW = 2_000_000_000.0


def model(w=0.0, windows=34_000):
    k = len(blend.FEATURES)
    m = {"w": [w] + [0.0] * k, "mu": [0.0] * k, "sd": [1.0] * k}
    return {"trained": 1, "features": blend.FEATURES, "windows": windows,
            "models": {str(c): json.loads(json.dumps(m)) for c in blend.CHECKPOINTS}}


def rows(age_days=0.1):
    return [{"left": c, "x": [0.0] * len(blend.FEATURES), "close_ts": NOW - age_days * 86400 - i * 900}
            for i in range(50) for c in blend.CHECKPOINTS]


REP = {"checkpoints": [{"left": c, "blend": .2, "kalshi": .2} for c in blend.CHECKPOINTS]}


def bad(**kw):
    a = {"new": model(), "old": model(), "rep": REP, "rows": rows(), "now": NOW, **kw}
    return [c["name"] for c in nightly.checks(**a) if not c["ok"]]


def test_good_model_passes_with_and_without_an_old_one():
    assert bad() == [] and bad(old=None) == []


def test_each_problem_is_caught():
    assert bad(new=model(windows=800)) == ["enough history"]              # a server with only recent data
    assert bad(new=model(windows=6_000), old=None) == []
    assert bad(rows=rows(age_days=5)) == ["fresh data"]
    assert bad(new=model(w=0.4)) == ["no sudden jump"]
    m = model()
    del m["models"]["60"]
    assert "complete model" in bad(new=m)
    m = model()
    m["models"]["60"]["w"][1] = math.nan
    assert "complete model" in bad(new=m)
    assert bad(rep={"checkpoints": [{"left": 60, "blend": .21, "kalshi": .2}]}) == ["accuracy"]
    assert "accuracy" in bad(rep={})


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.delenv("S33K3R_DB", raising=False)
    (tmp_path / "data").mkdir()
    config.use_coin("btc")
    yield tmp_path / "data"
    monkeypatch.undo()
    config.use_coin("btc")


def fake(monkeypatch, new, n=6000):
    db = history.connect()
    db.executemany("INSERT INTO hist_windows VALUES (?,?,?,?,?,1)", [(f"K{i}", i, i + 900, 1, "yes") for i in range(n)])
    db.commit()
    monkeypatch.setattr(nightly.report, "build_rows", lambda db: [])
    monkeypatch.setattr(nightly.report, "summarize", lambda r: {})
    monkeypatch.setattr(nightly.report, "compare_strategies", lambda db: [])
    monkeypatch.setattr(nightly.blend, "build", lambda **k: ({**REP, "windows": n}, new, rows()))


def test_weeknight_never_touches_the_model(home, monkeypatch):
    fake(monkeypatch, model())
    (home / "blend.json").write_text("old")
    out = nightly.run_coin("btc", retrain=False, download=False, now=NOW)
    assert (home / "blend.json").read_text() == "old" and "new_model" not in out
    assert (home / "blend_report.json").exists() and not (home / "strategies.json").exists()


def test_sunday_keeps_the_old_model_when_a_check_fails(home, monkeypatch):
    fake(monkeypatch, model(windows=6000))
    before = json.dumps(model(windows=34_000))
    (home / "blend.json").write_text(before)
    out = nightly.run_coin("btc", retrain=True, download=False, now=NOW)
    assert out["new_model"] is False and (home / "blend.json").read_text() == before
    assert "KEPT THE OLD MODEL" in nightly.show(out)


def test_sunday_swaps_a_good_model_and_keeps_a_copy(home, monkeypatch):
    new = model(w=0.01, windows=34_500)
    fake(monkeypatch, new)
    (home / "blend.json").write_text(json.dumps(model()))
    assert nightly.run_coin("btc", retrain=True, download=False, now=NOW)["new_model"] is True
    assert json.loads((home / "blend.json").read_text()) == new
    assert json.loads((home / "blend.prev.json").read_text()) == model()


def test_too_little_history_is_skipped(home):
    out = nightly.run_coin("btc", retrain=True, download=False, now=NOW)
    assert "skipped" in out and not (home / "blend.json").exists()


def test_carry_adds_what_is_missing_and_overwrites_nothing(home, tmp_path):
    db = history.connect()
    db.executemany("INSERT INTO hist_windows VALUES (?,?,?,?,?,?)", [("A", 1, 2, 9, "yes", 1), ("B", 2, 3, 9, "no", 1)])
    db.executemany("INSERT INTO hist_quotes VALUES (?,60,.4,.5,.4,1)", [("A",), ("B",)])
    db.execute("INSERT INTO btc_1m VALUES (60,1,1,1,1,1)")
    db.execute("CREATE TABLE calls (secret TEXT)")
    db.commit()
    f = tmp_path / "h.db"
    assert carry.export(f)["hist_windows"] == 2
    with pytest.raises(SystemExit):
        carry.export(f)                                                    # never overwrites a file
    db.execute("DELETE FROM hist_windows WHERE ticker='A'")
    db.execute("DELETE FROM hist_quotes")
    db.execute("UPDATE hist_windows SET strike=7, quotes_done=0 WHERE ticker='B'")
    db.commit()
    assert carry.bring_in(f)["hist_windows"] == 1
    got = {r["ticker"]: (r["strike"], r["quotes_done"]) for r in db.execute("SELECT * FROM hist_windows")}
    assert got == {"A": (9, 1), "B": (7, 1)}
    assert "calls" not in {r[0] for r in sqlite3.connect(f).execute("SELECT name FROM sqlite_master")}


def test_months_show_an_edge_that_stopped():
    jan, feb = 1_767_225_600, 1_769_904_000                                # Jan 1 and Feb 1, 2026 UTC
    oos = [{"ticker": f"{t}{i}", "close_ts": t + i * 900, "left": 840, "yes_ask": .52, "yes_bid": .5, "q": .55, "mid": .51}
           for t in (jan, feb) for i in range(20)]
    ts = [{"close_ts": jan + i * 900, "pnl": .1, "edge": .1, "grade": "A"} for i in range(5)]
    m = blend.by_month(oos, ts)
    assert [(x["month"], x["rounds"], x["grade_a"]["n"]) for x in m] == [("2026-01", 20, 5), ("2026-02", 20, 0)]
    rep = {"windows": 40, "strategy_check": {**blend.block(ts), "by_grade": {"A": blend.block(ts)}, "by_month": m,
                                             "recent_a": blend.block([])}}
    text = nightly.show(nightly.summary("btc", rep, NOW))
    assert "Last 28 days: 0 grade-A calls" in text and "almost no grade-A calls lately" in text and "2026-02" in text
