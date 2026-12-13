"""Blend model: it should find real mispricing, refuse to pass when there is none,
and never pass on shuffled results (no peeking at the answers)."""
import asyncio
import math
import random

import httpx

from s33k3r import blend, history
from s33k3r import rules as rules_mod
from s33k3r.history import CHECKPOINTS


def lg(p):
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def sg(x):
    return 1 / (1 + math.exp(-x))


def phi(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def synth(n_windows=2400, kalshi="efficient", seed=1):
    """BTC as a random walk over the window. At each checkpoint the TRUE chance of finishing up is
    Phi(x / sqrt(time left)). 'efficient': Kalshi's mid is exactly that. 'overreacts': prices too
    extreme. 'noise': coin-flip outcomes, Kalshi at 50%, our p random (nothing to find)."""
    rnd = random.Random(seed)
    rows, t = [], 1_700_000_000.0
    for i in range(n_windows):
        t += 900
        x, elapsed, recs = 0.0, 0.0, []
        for left in CHECKPOINTS:                      # 840, 600, 300, 120, 60 seconds left
            e = 900 - left
            x += rnd.gauss(0, math.sqrt((e - elapsed) / 900))
            elapsed = e
            true = phi(x / math.sqrt(left / 900))
            if kalshi == "efficient":
                mid, p = true, sg(lg(true) + rnd.gauss(0, 0.5))
            elif kalshi == "overreacts":
                mid, p = sg(1.8 * lg(true)), sg(lg(true) + rnd.gauss(0, 0.1))
            else:
                mid, p = 0.5, rnd.random()
            recs.append((left, min(max(mid, 0.02), 0.98), min(max(p, 0.01), 0.99)))
        x += rnd.gauss(0, math.sqrt((900 - elapsed) / 900))
        outcome = (1 if x >= 0 else 0) if kalshi != "noise" else rnd.randint(0, 1)
        for left, mid, p in recs:
            yb, ya = round(max(mid - 0.01, 0.01), 2), round(min(mid + 0.01, 0.99), 2)
            m = (yb + ya) / 2
            rows.append({"ticker": f"W{i}", "close_ts": t, "left": left, "outcome": outcome,
                         "p": p, "mid": m, "yes_bid": yb, "yes_ask": ya,
                         "x": [lg(m), lg(p), lg(p) - lg(m), 0, 0, 0, 1, 0, ya - yb],
                         "ind": {"trend": "up", "rsi": 50}})
    return rows


RULES = {**rules_mod.DEFAULTS, "min_edge": 0.03}


def run(rows):
    oos = blend.walk_forward(rows, min_train_days=6, test_days=4)
    return oos, blend.evaluate(oos, RULES)


def test_no_peeking_only_earlier_windows():
    rows = synth(800)
    oos = blend.walk_forward(rows, min_train_days=3, test_days=2)
    assert oos and all(r["close_ts"] >= r["fold"] for r in oos)
    assert min(r["close_ts"] for r in oos) >= min(r["close_ts"] for r in rows) + 3 * 86400


def test_efficient_kalshi_does_not_pass():
    _, rep = run(synth(kalshi="efficient"))
    assert not rep["gate"]["passed"]
    assert "Did NOT pass" in rep["verdict"][-1]


def test_finds_real_mispricing_and_passes():
    _, rep = run(synth(kalshi="overreacts"))
    assert rep["gate"]["beats_kalshi_at"] >= 4
    assert rep["trades"]["all"]["ci_low"] > 0
    assert rep["gate"]["passed"]


def test_pure_noise_never_passes():
    for seed in range(1, 4):
        _, rep = run(synth(kalshi="noise", seed=seed))
        assert not rep["gate"]["passed"], seed


def test_live_prob_uses_saved_model():
    rows = synth(600, kalshi="overreacts")
    model = {"models": blend.fit_all(rows)}
    closes = [92_000 + i for i in range(60)]
    q = blend.live_prob(model, 290, 0.7, 0.8, 0.79, 0.81, closes, 9e-5)
    assert 0 < q < 1
    assert blend.live_prob(None, 290, 0.7, 0.8, 0.79, 0.81, closes, 9e-5) is None


def test_end_to_end_on_downloaded_history(tmp_path):
    import test_history as th
    db_path = tmp_path / "h.db"
    asyncio.run(history.run(days=3, transport=httpx.MockTransport(th.handler), db_path=db_path, now=th.NOW))
    rep = blend.run(min_train_days=1, test_days=1, db_path=db_path, strategy="early_blend")
    assert rep["checkpoints"] and "gate" in rep
    sc = rep["strategy_check"]
    assert sc["id"] == "early_blend" and set(sc["by_checkpoint"]) <= {"840"}     # only early-round calls
    assert (tmp_path / "blend.json").exists() and (tmp_path / "blend_report.json").exists()
    blend.print_report(rep)


def test_by_period_splits_calls_in_time():
    ts = [{"close_ts": 1000 + i * 900, "pnl": 0.02 if i < 150 else -0.05, "edge": 0.06} for i in range(200)]
    per = blend.by_period(ts)
    assert [q["n"] for q in per] == [50, 50, 50, 50]
    assert [q["avg_pnl"] > 0 for q in per] == [True, True, True, False]
    assert blend.by_period(ts[:60]) == []                                   # too few calls to split
