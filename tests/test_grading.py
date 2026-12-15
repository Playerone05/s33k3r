"""Candidate grade: safety margin, empirical calibration, and the two gates."""
import math

from s33k3r import grading as G


def _row(z, won, mid=0.6, move3=0.0, p=0.6):
    """A feature-row with a chosen signed safety-margin z (via the exact inversion)."""
    strike, sigma, left = 100000.0, 0.0005, 840
    spot = strike / (1 - z * sigma * math.sqrt(left))        # makes safety_z == z exactly
    return {"ticker": f"T{z:.3f}:{won}", "close_ts": 1000.0 + won, "left": left, "outcome": won,
            "spot": spot, "strike": strike, "sigma": sigma, "mid": mid, "move3": move3, "p": p,
            "yes_ask": 0.55, "yes_bid": 0.53}


def test_safety_z_sign_and_scale():
    assert G.safety_z(100100, 100000, 0.0005, 840) > 0          # price above target → favors UP
    assert G.safety_z(99900, 100000, 0.0005, 840) < 0           # below → favors DOWN
    assert abs(G.safety_z(100000, 100000, 0.0005, 840)) < 1e-9  # exactly on target


def test_lead_picks_the_leading_side():
    assert G._lead(_row(0.3, 1))[0] == "YES"
    no = G._lead(_row(-0.3, 1))                                 # outcome 1 = YES won, so NO lost
    assert no[0] == "NO" and no[2] == 0                         # the leading (NO) side lost


def test_calibration_learns_that_bigger_leads_win_more():
    # win only when the lead is large: the empirical table must reflect that
    train = [_row(0.02 + 0.98 * i / 200, 1 if (0.02 + 0.98 * i / 200) > 0.5 else 0) for i in range(200)]
    cal = G.calibrate(train, bins=10)
    assert G.win_rate(*cal, 0.9) > G.win_rate(*cal, 0.1)        # monotone: big safe leads won more
    assert G.win_rate(*cal, 0.9) > 0.8 and G.win_rate(*cal, 0.1) < 0.2


def test_gate_kalshi_blocks_when_it_disagrees():
    cal = ([0.0], [0.8], 0.8)
    assert G.grade_entry(_row(0.3, 1, mid=0.60), cal) is not None     # Kalshi agrees (UP)
    assert G.grade_entry(_row(0.3, 1, mid=0.40), cal) is None         # Kalshi says DOWN → blocked


def test_gate_fresh_move_against_blocks():
    cal = ([0.0], [0.8], 0.8)
    assert G.grade_entry(_row(0.3, 1, mid=0.6, move3=0.0), cal) is not None
    assert G.grade_entry(_row(0.3, 1, mid=0.6, move3=-0.01), cal) is None   # 1% down move into an UP call


def test_baseline_uses_model_edge_not_history():
    b = G.baseline_entry(_row(0.3, 1, p=0.70))                  # side UP, price 0.55
    assert b["side"] == "YES" and b["pnl"] == 1 - 0.55 - G._fee(0.55)
    assert b["edge"] > 0                                        # p 0.70 − price 0.55 − fee > 0
