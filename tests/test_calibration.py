import pytest

from s33k3r import calibration, history, replay


def test_fit_counts_distinct_rounds_and_bounds_weights():
    fit = calibration.Fit()
    for i in range(1000):
        fit.add(i % 499, .5, .75, 1)
    assert fit.weight() is None
    fit.add(499, .5, .75, 1)
    assert fit.weight() == 1
    for p, expected in ((.5, None), (.25, 0), (.75, .4)):
        fit = calibration.Fit()
        for i in range(500):
            fit.add(i, .5, p, int(i % 5 < 3))
        assert fit.weight() == (None if expected is None else pytest.approx(expected))


def test_matched_brier_and_bins():
    scores = calibration.Scores()
    scores.add("one", 1, .5, .9, .8, 1)
    scores.add("one", 0, .5, .1, .2, 0)
    report = scores.result()
    assert report["rounds"] == 1 and report["observations"] == 2
    assert report["brier"] == pytest.approx(dict(raw=.01, market=.25, fixed=.04, learned=0))
    assert report["gap"] == pytest.approx(dict(raw=.1, market=0, fixed=.2, learned=0))
    assert [b["bucket"] for b in report["bins"]] == [0, 9]


def test_calibration_uses_only_prior_rounds(tmp_path, monkeypatch):
    monkeypatch.setattr(calibration, "MIN_ROUNDS", 5)
    path = tmp_path / "input.db"
    db = history.connect(path)
    end = 1800000000
    cutoff = end - replay.DAY
    for i in range(10):
        close = cutoff + (i-5)*900
        db.execute("INSERT INTO hist_windows VALUES (?,?,?,?,?,1)",
                   (str(i), close-900, close, 100, "yes" if i%2 else "no"))
        db.execute("INSERT INTO hist_quotes VALUES (?,?,?,?,?,?)", (str(i), 840, .29, .31, .3, 10))
    db.executemany("INSERT INTO btc_1m VALUES (?,?,?,?,?,?)",
                   ((t, 100, 101, 99, 100, 1) for t in range(cutoff-12000, cutoff+3600, 60)))
    db.commit()
    first = replay.replay(path, days=1, end=end, weight=75)
    db.execute("UPDATE hist_windows SET result='yes' WHERE close_ts>?", (cutoff,))
    db.commit()
    db.close()
    second = replay.replay(path, days=1, end=end, weight=75)
    assert first["folds"] == second["folds"]
    assert first["folds"][0]["weights"]["math"]["rounds"] == 6
    assert first["calibration"]["math"]["rounds"] == 4
    assert first["calibration"]["math"]["brier"] != second["calibration"]["math"]["brier"]
    assert not first["calibration"]["early_blend"]["rounds"]
    assert first["calibration"]["math"]["fixed"]["n"] == first["rows"][-1]["n"]
