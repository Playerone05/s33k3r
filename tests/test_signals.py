"""New candle-based strategies (S/R, breakout, mean reversion) and the A/B/C call grade."""
from s33k3r import rules as R, setups

T0 = 1_700_000_000 // 60 * 60


def bars(path, t0=T0):
    out = []
    for i, (o, h, l, c) in enumerate(path):
        out.append({"t": t0 + 60 * i, "o": o, "h": h, "l": l, "c": c, "v": 10.0})
    return out


def flat(n, price=100.0, wiggle=0.2):
    # a calm series that makes clean pivots: small alternating steps
    out = []
    for i in range(n):
        c = price + (wiggle if i % 2 else -wiggle)
        out.append((price, max(price, c) + 0.05, min(price, c) - 0.05, c))
    return out


def test_breakout_fires_on_new_high_and_low():
    path = flat(15, 100.0) + [(100.0, 100.1, 99.9, 100.0)] * 0
    path += [(100.0, 103.0, 100.0, 102.5)]                      # clear break above the 15-min high
    ev = setups.breakout(bars(path), lookback=15)
    assert ev and ev[-1][1] == "YES" and "high" in ev[-1][2]
    down = [(200 - o, 200 - l, 200 - h, 200 - c) for (o, h, l, c) in path]
    evd = setups.breakout(bars(down), lookback=15)
    assert evd and evd[-1][1] == "NO" and "low" in evd[-1][2]


def test_breakout_quiet_market_no_signal():
    assert setups.breakout(bars(flat(40, 100.0, wiggle=0.1)), lookback=15) == []


def test_revert_fades_a_spike():
    path = flat(20, 100.0)
    path.append((100.0, 106.0, 100.0, 105.5))                   # a big spike up far from the 20-min average
    ev = setups.revert(bars(path), window=20, k=1.8)
    assert ev and ev[-1][1] == "NO" and "above" in ev[-1][2]    # fade the spike → DOWN
    down = [(200 - o, 200 - l, 200 - h, 200 - c) for (o, h, l, c) in path]
    evd = setups.revert(bars(down), window=20, k=1.8)
    assert evd and evd[-1][1] == "YES"


def test_sr_break_through_resistance():
    # build a resistance pivot high around bar 5, then break above it later
    path = [(100, 100.5, 99.5, 100)] * 3
    path += [(100, 104, 100, 101)]          # pivot-high bar (high 104)
    path += [(101, 101.5, 100.5, 101)] * 4  # pull back, confirm the pivot
    path += [(101, 105, 101, 104.8)]        # close above the 104 resistance
    ev = setups.sr_break(bars(path))
    assert any(e[1] == "YES" and "resistance" in e[2] for e in ev)


def test_sr_bounce_off_support():
    path = [(100, 100.5, 99.5, 100)] * 3
    path += [(100, 100.5, 96, 100)]         # pivot-low bar (low 96)
    path += [(100, 100.5, 99.5, 100)] * 4   # confirm it
    path += [(99, 99.5, 96.0, 99.3)]        # dip to ~support and close green above it
    ev = setups.sr_bounce(bars(path))
    assert any(e[1] == "YES" and "support" in e[2] for e in ev)


def test_setups_all_registered():
    for name in ("joovier", "icc", "sr_break", "sr_bounce", "breakout", "revert"):
        assert name in setups.SETUPS and name in setups.NAMES


def test_grade_ignores_agreement():
    assert R.grade(0.07) == "A"
    assert R.grade(0.045) == "B"
    assert R.grade(0.025) == "C"
    assert R.grade(0.01) == "D"
    assert R.grade(None) is None
    assert R.grade(0.045, agree=2) == "B"
    assert R.grade(0.03, agree=0) == "C" and R.grade(0.03, agree=1) == "C"


def test_new_entry_runs_through_evaluate():
    r = R.clean({"entry": "breakout", "setup_fresh_secs": 180, "min_price": 0.2, "max_price": 0.85},
                dict(R.DEFAULTS))
    c = {"p": 0.6, "secs_left": 400, "yes_bid": 0.55, "yes_ask": 0.57, "no_ask": 0.45, "edge_yes": 0.02,
         "edge_no": -0.02, "ind": {}, "now": 10_000, "setups": {"breakout": (10_000 - 60, "YES", "broke the 15-min high")}}
    assert R.evaluate(r, c)[0] == "YES"
    c["setups"]["breakout"] = (10_000 - 600, "YES", "old")
    assert R.evaluate(r, c)[0] == "NO TRADE"                      # setup went stale
    c["setups"] = {}
    assert "no Breakout setup yet" in R.evaluate(r, c)[1][0]


def test_headline_requires_validation_and_grade_a():
    from s33k3r.engine import Engine

    bot = Engine.__new__(Engine)
    bot.market = None
    bot.strategies = [{"id": Engine.HEADLINE, "name": "Early blend", "active": True}]
    state = {"signal": "YES", "egrade": "A"}
    bot.strat_state = {Engine.HEADLINE: state}
    assert not bot._headline()["take"]
    state["validated"] = False
    assert not bot._headline()["take"]
    state["validated"] = True
    assert bot._headline()["take"]
    state["egrade"] = "B"
    assert not bot._headline()["take"]
