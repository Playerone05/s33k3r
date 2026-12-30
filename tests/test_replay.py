import sqlite3

import pytest
from fastapi.testclient import TestClient

from s33k3r import app, config, history, replay


def sample(tmp_path):
    path = tmp_path / "sample.db"
    db = history.connect(path)
    end = 1800000000
    for i in range(502):
        close = end - (501-i)*900
        db.execute("INSERT INTO hist_windows VALUES (?,?,?,?,?,1)",
                   (str(i), close-900, close, 100, "yes" if i % 2 else "no"))
        for left in (840, 780, 720):
            db.execute("INSERT INTO hist_quotes VALUES (?,?,?,?,?,?)",
                       (str(i), left, .48, .49, .49, 20))
    db.executemany("INSERT INTO btc_1m VALUES (?,?,?,?,?,?)",
                   ((t, 100, 101, 99, 100, 1) for t in range(end-510*900, end, 60)))
    db.commit()
    db.close()
    return path, end


def test_training_stops_before_test_and_no_writes(tmp_path, monkeypatch):
    path, end = sample(tmp_path)
    captured = []
    def fit(rows):
        captured.append(len(rows))
        return {}
    monkeypatch.setattr(replay.blend, "fit_all", fit)
    # Two test calls with 500 observations available before their cutoff.
    start, _, ws, bars, quotes = replay.load(path, 7, end)
    replay.train(ws, bars, quotes, end-1800)
    assert captured == [500]
    before = path.read_bytes()
    d = replay.replay(path, days=1, earliest=14, latest=12)
    assert d["usable"] == d["complete"] == 96
    assert d["blend_rounds"] == 0 and not d["folds"][0]["ready"]
    assert path.read_bytes() == before


def test_first_eligible_minute_and_slippage(tmp_path, monkeypatch):
    path, end = sample(tmp_path)
    monkeypatch.setattr(replay, "train", lambda *a: ({"test": True}, 500))
    monkeypatch.setattr(replay.blend, "predict", lambda *a: [.75])
    with sqlite3.connect(path) as db:
        db.execute("UPDATE hist_quotes SET yes_bid=.74,yes_ask=.75 WHERE secs_left=840")
    r = replay.replay(path, days=1, size=1, slip=1)
    early, only = r["rows"][:2]
    assert early["n"] == 96 and only["n"] == 0
    assert early["avg"] == pytest.approx(-.02)
    assert early["curve"][-1][1] == pytest.approx(early["total"])
    assert replay.replay(path, days=1, size=1, weight=0)["rows"][0]["n"] == 0


def test_api_bounds_and_empty_history(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "empty.db")
    client = TestClient(app.app)
    assert client.get("/api/replay?days=91").status_code == 422
    assert client.get("/api/replay?earliest=8&latest=10").status_code == 400
    assert client.get("/api/replay?coin=unknown").status_code == 400
    assert client.get("/api/replay").status_code == 400
    assert not config.DB_PATH.exists()
