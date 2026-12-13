"""Joovier superscalp and ICC (Trades by Sci) as exact rules."""
from s33k3r import rules as R, setups, strategies as S

T0 = 1_700_000_000 // 3600 * 3600


def bars_from(path, vols=None, t0=T0):
    """1-minute bars from a list of (open, high, low, close)."""
    out = []
    for i, (o, h, l, c) in enumerate(path):
        out.append({"t": t0 + 60 * i, "o": o, "h": h, "l": l, "c": c, "v": (vols or {}).get(i, 10.0)})
    return out


def uptrend_then_setup(doji_vol=40.0, pullback=3):
    """130 minutes of steady climb (swing lows well above the 100 EMA), a clean pullback, a big-volume doji."""
    path, p = [], 100.0
    for i in range(130):
        step = 0.30 if i % 6 else -0.90                 # dips make swing lows
        o, c = p, p + step
        path.append((o, max(o, c) + 0.05, min(o, c) - 0.05, c))
        p = c
    for _ in range(pullback):                            # red candles that open at their high (no upper wick)
        o, c = p, p - 0.6
        path.append((o, o, c - 0.1, c))
        p = c
    # a doji in Heikin Ashi terms: the bar's average lands on the HA open (HA lags normal candles)
    ha = setups.heikin_ashi(bars_from(path))
    ha_open = (ha[-1][0] + ha[-1][3]) / 2
    c = 2 * ha_open - p
    path.append((p, max(p, c) + 0.5, min(p, c) - 0.5, c))
    return bars_from(path, {len(path) - 1: doji_vol})


def test_heikin_ashi_basics():
    ha = setups.heikin_ashi(bars_from([(10, 12, 9, 11), (11, 13, 10, 12)]))
    assert ha[0][3] == (10 + 12 + 9 + 11) / 4 and ha[1][0] == (ha[0][0] + ha[0][3]) / 2


def test_joovier_fires_up_on_its_pattern():
    ev = setups.joovier(uptrend_then_setup())
    assert ev and ev[-1][1] == "YES" and "doji" in ev[-1][2]
    assert ev[-1][0] == uptrend_then_setup()[-1]["t"] + 60          # known when the doji closes


def test_joovier_needs_volume_and_a_pullback():
    last = uptrend_then_setup()[-1]["t"] + 60
    assert not [e for e in setups.joovier(uptrend_then_setup(doji_vol=10.0)) if e[0] == last]
    assert not [e for e in setups.joovier(uptrend_then_setup(pullback=1)) if e[0] == last]


def test_joovier_mirror_down():
    up = uptrend_then_setup()
    down = [{**b, "o": 200 - b["o"], "h": 200 - b["l"], "l": 200 - b["h"], "c": 200 - b["c"]} for b in up]
    ev = setups.joovier(down)
    assert ev and ev[-1][1] == "NO" and ev[-1][0] == up[-1]["t"] + 60


def five_min(path5, t0=T0):
    """1-minute bars that roll up into the given 5-minute bars (o, h, l, c)."""
    out = []
    for k, (o, h, l, c) in enumerate(path5):
        mids = [o, h, l, (l + c) / 2, c] if c >= o else [o, l, h, (h + c) / 2, c]
        prev = o
        for m in range(5):
            x = mids[m]
            out.append({"t": t0 + 300 * k + 60 * m, "o": prev, "h": max(prev, x), "l": min(prev, x),
                        "c": x, "v": 5.0})
            prev = x
    return out


def icc_path():
    """Rising hours, a swing high at 110, a break above it, a pullback to it, and a push back up."""
    p5 = []
    p = 100.0
    for _ in range(24):                  # two hours of gentle climb
        p5.append((p, p + 0.6, p - 0.2, p + 0.4)); p += 0.4
    base = p
    p5 += [(base, base + 1, base - 0.5, base + 0.8),            # swing high forms at base+3
           (base + 0.8, base + 3, base + 0.5, base + 2),
           (base + 2, base + 2.2, base + 0.6, base + 1),
           (base + 1, base + 1.5, base + 0.2, base + 0.6),         # swing low around here
           (base + 0.6, base + 1.4, base + 0.1, base + 1.2),
           (base + 1.2, base + 4, base + 1.1, base + 3.8),         # INDICATION: closes above base+3
           (base + 3.8, base + 4.2, base + 2.8, base + 3.0),       # CORRECTION: back to the level
           (base + 3.0, base + 5, base + 2.9, base + 4.8)]         # CONTINUATION: closes back above, green
    return five_min(p5)


def test_icc_break_pullback_continue():
    bars = icc_path()
    ev = setups.icc(bars)
    assert ev and ev[-1][1] == "YES" and "pulled back" in ev[-1][2]
    assert ev[-1][0] == bars[-1]["t"] + 60                          # known when the 5-minute bar closes


def test_icc_respects_the_hour_filter():
    bars = icc_path()
    flipped = [{**b, "o": 300 - b["o"], "h": 300 - b["l"], "l": 300 - b["h"], "c": 300 - b["c"]} for b in bars]
    ev = setups.icc(flipped)
    assert ev and ev[-1][1] == "NO"                                  # mirror image works the other way
    # same continuation but against the hourly trend: filtered out, unless the filter is off
    assert setups.icc(bars[:-5] + flipped[-5:]) == [] or setups.icc(bars[:-5] + flipped[-5:])[-1][0] != bars[-1]["t"] + 60
    assert setups.icc(bars, use_htf=False)


def test_rules_use_fresh_setups_only():
    r = S.preset_rules("joovier")
    c = {"p": 0.6, "secs_left": 500, "yes_bid": 0.55, "yes_ask": 0.57, "no_ask": 0.45, "edge_yes": -0.01,
         "edge_no": -0.02, "ind": {}, "move": 0.0, "confirm": 0.0, "strike_est": False, "recent_sides": [],
         "now": 10_000, "setups": {"joovier": (10_000 - 60, "YES", "doji after 3 clean red candles")}}
    assert R.evaluate(r, c)[0] == "YES"
    c["setups"]["joovier"] = (10_000 - 600, "YES", "old")
    sig, notes = R.evaluate(r, c)
    assert sig == "NO TRADE" and "10 min ago" in notes[0]
    c["setups"] = {}
    assert "no Joovier superscalp setup yet" in R.evaluate(r, c)[1][0]


def test_latest_lookup():
    ev = [(10, "YES", "a"), (20, "NO", "b")]
    look = setups.Lookup(ev)
    assert look.at(5) is None and look.at(15)[2] == "a" and look.at(25)[2] == "b"
    assert setups.latest(ev, 20)[2] == "b"
