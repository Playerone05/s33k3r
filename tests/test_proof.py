import json
import sqlite3

import pytest

from s33k3r import config, proof
from s33k3r.calls import CallLog


def _db():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    return CallLog(db)


def _call(log, i, edge, win, sig="b1-abc", price=0.55, size=25.0):
    log.add(f"T{i}", 1000 + i, "YES",
            {"yes_ask": price, "no_ask": 1 - price + 0.01, "p_fair": 0.7, "secs_left": 800,
             "edge_yes": edge, "edge_no": -0.1, "btc": 1, "rules_sig": sig, "yes_ask_size": size},
            strategy="early_blend")
    log.settle(f"T{i}", "yes" if win else "no")


def test_stats_and_range():
    s = proof.stats([0.4, -0.6, 0.4, 0.4])
    assert s["n"] == 4 and s["wins"] == 3
    assert s["avg"] == pytest.approx(0.15)
    assert s["lo"] < s["avg"] < s["hi"]
    assert proof.stats([])["avg"] is None


def test_verdict_stages_follow_fixed_lines():
    assert proof.verdict(proof.stats([]))["stage"] == "collecting"
    # 50 calls, early disaster: whole range below zero -> stop before the checkpoint
    assert proof.verdict(proof.stats([-0.55] * 45 + [0.45] * 5))["stage"] == "stop"
    # 50 calls, fine -> still collecting (too early to judge)
    assert proof.verdict(proof.stats([0.45] * 28 + [-0.55] * 22))["stage"] == "collecting"
    # 100 calls averaging below zero -> stop
    assert proof.verdict(proof.stats([0.45] * 50 + [-0.55] * 50))["stage"] == "stop"
    # 100 calls averaging ~+5c but range still includes zero -> go small
    v = proof.verdict(proof.stats([0.45] * 60 + [-0.55] * 40))
    assert v["stage"] == "go_small"
    # 400 calls with the whole range above zero -> proven
    assert proof.verdict(proof.stats([0.45] * 250 + [-0.55] * 150))["stage"] == "proven"


def test_only_grade_a_and_current_rules_count():
    log = _db()
    _call(log, 1, 0.12, True)                 # grade A, current rules
    _call(log, 2, 0.12, False, sig="b1-old")     # grade A, older rules -> not counted
    _call(log, 3, 0.01, True)                 # not grade A
    out = proof.coin_calls("btc", "early_blend", "b1-abc", log.db)
    assert len(out["rows"]) == 1 and out["older_rules"] == 1
    assert out["rows"][0]["ask_size"] == 25.0


def test_rules_sig_is_stable_and_order_free():
    assert proof.rules_sig({"a": 1, "b": 2}) == proof.rules_sig({"b": 2, "a": 1})
    assert proof.rules_sig({"a": 1}) != proof.rules_sig({"a": 2})


def test_other_coins_count_only_after_their_backtest(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    (tmp_path / "data" / "eth").mkdir(parents=True)
    assert proof.counts_toward("btc")
    assert not proof.counts_toward("eth")
    rep = {"strategy_check": {"by_grade": {"A": {"n": 500, "avg_pnl": 0.04, "ci_low": 0.01, "ci_high": 0.07}}}}
    (tmp_path / "data" / "eth" / "blend_report.json").write_text(json.dumps(rep))
    assert proof.counts_toward("eth")


def test_build_and_csv_combine_counted_coins(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    log = _db()
    for i in range(5):
        _call(log, i, 0.12, i % 2 == 0)
    d = proof.build("early_blend", ["btc", "sol"], "btc", log.db, "b1-abc")
    assert d["n"] == 5 and d["series"][-1]["n"] == 5
    sol = next(c for c in d["coins"] if c["coin"] == "sol")
    assert not sol["counts"] and not sol["running"]
    assert d["fills"]["known"] == 5 and d["fills"]["thin"] == 0
    csv_text = proof.to_csv("early_blend", ["btc", "sol"], "btc", log.db, "b1-abc")
    assert csv_text.count("\n") == 6 and csv_text.startswith("coin,ticker")


def test_calls_made_on_late_prices_never_count():
    log = _db()
    _call(log, 1, 0.12, True, sig="abc")      # before Dec 26: scored on prices nobody could buy at
    _call(log, 2, 0.12, True, sig=None)
    _call(log, 3, 0.12, True)
    for sig in ("b1-abc", None):
        assert [r["ticker"] for r in proof.coin_calls("btc", "early_blend", sig, log.db)["rows"]] == ["T3"]
    assert log.grade_a_by_edge("early_blend")["calls"] == 1
