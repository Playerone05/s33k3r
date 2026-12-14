"""Strong Momentum rules, strategies side by side, the 'why no trade' log, and the
report's strategy comparison and 'when it works best' breakdowns."""
import asyncio
import json
import sqlite3
import time

import httpx

from s33k3r import config, report, rules as R, strategies as S
from s33k3r.calls import CallLog

SM = S.preset_rules("strong_momentum")


def ctx(**kw):
    c = {"p": 0.70, "secs_left": 400, "yes_bid": 0.55, "yes_ask": 0.56, "no_ask": 0.45,
         "edge_yes": 0.12, "edge_no": -0.2, "ind": {}, "move": 0.0020, "confirm": 0.0005,
         "strike_est": False, "recent_sides": []}
    c.update(kw)
    return c


def test_strong_momentum_preset_values():
    assert (SM["min_secs_left"], SM["max_secs_left"]) == (120, 720)
    assert (SM["min_price"], SM["max_price"], SM["max_spread"]) == (0.20, 0.85, 0.05)
    assert SM["min_move"] == 0.0012 and SM["confirm_minutes"] == 3 and SM["side_balance"]


def test_strong_momentum_buys_when_everything_agrees():
    assert R.evaluate(SM, ctx())[0] == "YES"


def test_move_too_small():
    sig, notes = R.evaluate(SM, ctx(move=0.0005))
    assert sig == "NO TRADE" and "needs ≥ 0.12%" in notes[0]


def test_confirmation_must_agree():
    sig, notes = R.evaluate(SM, ctx(confirm=-0.0003))
    assert sig == "NO TRADE" and "went the other way" in notes[0]
    # BTC below the start but our probability says YES: wrong side of the start
    sig, notes = R.evaluate(SM, ctx(move=-0.0020))
    assert sig == "NO TRADE" and "other side of the start" in notes[0]


def test_estimated_start_price_needs_bigger_edge():
    sig, notes = R.evaluate(SM, ctx(strike_est=True, edge_yes=0.05))
    assert sig == "NO TRADE" and "estimate" in notes[0]
    assert R.evaluate(SM, ctx(strike_est=True, edge_yes=0.13))[0] == "YES"


def test_side_balance_guard():
    sig, notes = R.evaluate(SM, ctx(recent_sides=["YES"] * 8 + ["NO"] * 2))
    assert sig == "NO TRADE" and "8 of last 10" in notes[0]
    assert R.evaluate(SM, ctx(recent_sides=["YES"] * 7 + ["NO"] * 3))[0] == "YES"
    assert R.evaluate(SM, ctx(recent_sides=["YES"] * 9))[0] == "YES"         # fewer than 10 yet


def test_time_window_and_price_range():
    assert R.evaluate(SM, ctx(secs_left=800))[0] == "WAIT"
    sig, notes = R.evaluate(SM, ctx(yes_ask=0.90, yes_bid=0.89))
    assert sig == "NO TRADE" and "outside 20–85¢" in notes[0]


def test_default_rules_ignore_momentum_filters():
    assert R.evaluate(R.DEFAULTS, ctx(move=0.0, confirm=-1))[0] == "YES"


def test_strategies_defaults_create_update_delete(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "s.db")
    (tmp_path / "rules.json").write_text(json.dumps({"min_edge": 0.05}))      # user's old single rules
    items = S.load()
    assert [s["id"] for s in items] == ["math", "strong_momentum", "blend", "early_blend", "sr_break", "sr_bounce", "breakout", "mean_reversion"]
    assert S.get(items, "math")["rules"]["min_edge"] == 0.05                     # carried over
    assert [s["active"] for s in items] == [True, True, False, True, False, False, False, False]
    items = S.create("Moderate Momentum", "strong_momentum", {"min_move": 0.0008})
    new = S.get(items, "moderate_momentum")
    assert not new["active"] and new["rules"]["min_move"] == 0.0008 and new["rules"]["confirm_minutes"] == 3
    items = S.update("moderate_momentum", {"active": True, "rules": {"min_edge": 0.9}})
    assert S.get(items, "moderate_momentum")["rules"]["min_edge"] == 0.5        # clamped to the limit
    assert S.get(S.load(), "moderate_momentum")["active"]                        # saved
    assert "moderate_momentum" not in [s["id"] for s in S.delete("moderate_momentum")]


def test_calls_per_strategy(tmp_path):
    db = sqlite3.connect(tmp_path / "p.db")
    db.row_factory = sqlite3.Row
    log = CallLog(db)
    tick = {"yes_ask": 0.5, "no_ask": 0.52, "p_fair": 0.6, "edge_yes": 0.08, "edge_no": None, "secs_left": 300}
    assert log.add("W", 100, "YES", tick, "math")
    assert log.add("W", 100, "YES", tick, "strong_momentum")       # separate per strategy
    assert log.add("W", 100, "YES", tick, "math") is None           # one per round each
    log.settle("W", "yes")
    assert log.summary("math")["calls"] == 1 and log.summary("strong_momentum")["right"] == 1


def test_block_reason_grouping(tmp_path):
    from s33k3r.store import Store
    st = Store(tmp_path / "x.db")
    now = time.time()
    st.add_scan(now, "W", 300, "strong_momentum", "NO TRADE", "moved +0.05%, needs ≥ 0.12%")
    st.add_scan(now, "W", 240, "strong_momentum", "NO TRADE", "moved -0.02%, needs ≥ 0.12%")
    st.add_scan(now, "W", 200, "strong_momentum", "NO TRADE", "YES +4.0¢ skipped: last 3 min went the other way")
    st.add_scan(now, "W", 100, "strong_momentum", "YES", "edge +4.1¢")
    b = st.block_reasons(now - 10, "strong_momentum")
    assert b[0]["reason"] == "move too small" and b[0]["n"] == 2 and abs(b[0]["share"] - 2 / 3) < 1e-9
    assert st.scans(10)[0]["signal"] in ("YES", "NO TRADE")


def test_report_strategies_and_when(tmp_path, monkeypatch):
    import test_history as th
    from s33k3r import history
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "s.db")
    asyncio.run(history.run(days=2, transport=httpx.MockTransport(th.handler), db_path=tmp_path / "s.db", now=th.NOW))
    db = history.connect(tmp_path / "s.db")
    loose = R.clean({"min_move": 0.0001, "confirm_minutes": 3, "min_edge": 0.0}, dict(R.DEFAULTS))
    rows = report.build_rows(db, rules=loose)
    rep = report.summarize(rows)
    w = rep["trades"]["when"]
    assert len(w["grid"]) == 7 and len(w["grid"][0]) == 24 and set(w["by_weekday"]) >= {"Mon", "Sun"}
    assert sum(b["n"] for b in w["by_hour"].values()) == rep["trades"]["all"]["n"]
    strict = report.summarize(report.build_rows(db, rules=R.clean({"min_move": 0.04}, dict(R.DEFAULTS))))
    assert strict["trades"]["all"]["n"] == 0                                  # a 4% move never happens here
    comp = report.compare_strategies(db)
    assert [c["id"] for c in comp] == ["math", "strong_momentum", "blend", "early_blend", "sr_break", "sr_bounce", "breakout", "mean_reversion"] and comp[2]["blend"]
    assert comp[0]["by_grade"] is not None                                       # report carries grade breakdowns
    report.print_when(rep)
    report.print_strategies(comp)


def test_early_blend_preset_and_switched_on_for_existing_setups(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "s.db")
    r = S.preset_rules("early_blend")
    assert r["model"] == "blend" and r["watch_unproven"] is True
    assert (r["min_secs_left"], r["max_secs_left"], r["min_edge"]) == (720, 840, 0.05)
    old = [{"id": "math", "name": "Math edge", "preset": "math", "active": True, "rules": {}}]
    (tmp_path / "strategies.json").write_text(json.dumps({"strategies": old, "presets_seen":
        ["math", "strong_momentum", "blend", "leader", "late_favorite", "fade", "streak", "joovier", "icc",
         "sr_break", "sr_bounce", "breakout", "mean_reversion"]}))
    items = S.load()
    assert S.get(items, "early_blend")["active"] is True                # new lead starts switched on
    assert [s["id"] for s in items] == ["math", "early_blend"]           # nothing else came back
