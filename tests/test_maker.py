"""Maker backtest: fill rules, profit when the other side is noise, losses (adverse
selection) when the other side is informed, and the trade-tape download."""
import asyncio
import math
import random

import httpx

from s33k3r import maker, tape
from s33k3r.history import CHECKPOINTS


def test_fill_rules_through_vs_touch():
    times = [10.0, 20.0, 30.0]
    trades = [(10.0, 0.45, "no"), (20.0, 0.44, "no"), (30.0, 0.60, "yes")]
    tw = (times, trades)
    # resting YES bid at 45¢: a trade AT 45 only fills in touch mode; at 44 fills honestly
    assert maker.filled(tw, 0, 15, "YES", 0.45, "through") is None
    assert maker.filled(tw, 0, 15, "YES", 0.45, "touch") == 10.0
    assert maker.filled(tw, 0, 25, "YES", 0.45, "through") == 20.0
    # resting NO bid at 41¢ (= YES ask 59¢): a taker buying YES at 60¢ trades NO at 40¢ → through
    assert maker.filled(tw, 0, 35, "NO", 0.41, "through") == 30.0
    # orders only see trades after they were placed
    assert maker.filled(tw, 25, 35, "YES", 0.45, "touch") is None


def phi(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def world(informed: bool, n=1500, seed=3):
    """Kalshi quotes centered on the true chance with a 6¢ spread. Sellers of YES hit the bids:
    noise sellers at random times, or informed sellers only when the window will settle NO."""
    rnd = random.Random(seed)
    rows, tp, t = [], {}, 1_700_000_000.0
    for i in range(n):
        t += 900
        tk = f"W{i}"
        x, elapsed, recs = 0.0, 0.0, []
        for left in CHECKPOINTS:
            e = 900 - left
            x += rnd.gauss(0, math.sqrt((e - elapsed) / 900))
            elapsed = e
            recs.append((left, phi(x / math.sqrt(left / 900))))
        x += rnd.gauss(0, math.sqrt((900 - elapsed) / 900))
        outcome = 1 if x >= 0 else 0
        trades = []
        for left, true in recs:
            yb, ya = round(max(true - 0.03, 0.01), 2), round(min(true + 0.03, 0.99), 2)
            rows.append({"ticker": tk, "close_ts": t, "left": left, "outcome": outcome, "p": true,
                         "kalshi": (yb + ya) / 2, "yes_bid": yb, "yes_ask": ya})
            t0 = t - left
            sell = (outcome == 0) if informed else (rnd.random() < 0.5)
            if sell:
                trades.append((t0 + 30, max(yb - 0.01, 0.01), "no"))
        trades.sort()
        tp[tk] = ([a for a, _, _ in trades], trades)
    return rows, tp


def run_world(informed, n=1500):
    rows, tp = world(informed, n=n)
    orders = maker.simulate(rows, tp, "kalshi", "through", edge_min=0.01, hold=120, improve=True,
                            fee_rate=0.0175, contracts=10)
    return maker.stats(orders)


def test_noise_takers_make_limit_orders_profitable():
    s = run_world(informed=False, n=8000)
    assert s["fills"] > 2000
    assert abs(s["filled_won"] - s["fair_said"]) < 0.03          # no adverse selection
    assert abs(s["avg_pnl"] - s["expected_edge"]) < 0.012         # earns about what it expected
    assert s["ci_low"] > 0


def test_informed_takers_show_adverse_selection():
    s = run_world(informed=True)
    assert s["fills"] > 300
    assert s["filled_won"] < s["fair_said"] - 0.2          # filled orders lose far more than expected
    assert s["ci_high"] < 0


def test_parse_trade_and_download(tmp_path):
    import test_history as th
    from s33k3r import history

    assert tape.parse_trade({"created_time": "2026-12-01T00:00:05Z", "yes_price_dollars": "0.4400",
                             "count_fp": "3.00", "taker_outcome_side": "no"})[1:] == (0.44, 3.0, "no")
    assert tape.parse_trade({"created_time": "2026-12-01T00:00:05Z", "yes_price": 44, "count": 3,
                             "taker_side": "yes"})[1:] == (0.44, 3.0, "yes")
    assert tape.parse_trade({"yes_price_dollars": "0.5"}) is None

    def handler(req):
        if req.url.path.endswith("/trades"):
            tk = req.url.params["ticker"]
            close = int(tk.split("-")[1])
            page = req.url.params.get("cursor")
            trades = [{"created_time": th.iso(close - 600 + k + (50 if page else 0)), "yes_price_dollars": "0.5000",
                       "count_fp": "1.00", "taker_outcome_side": "yes" if k % 2 else "no"} for k in range(5)]
            return httpx.Response(200, json={"trades": trades, "cursor": "" if page else "p2"})
        return th.handler(req)

    db_path = tmp_path / "t.db"
    asyncio.run(history.run(days=1, transport=httpx.MockTransport(handler), db_path=db_path, now=th.NOW))
    res = asyncio.run(tape.run(days=1, transport=httpx.MockTransport(handler), db_path=db_path, now=th.NOW))
    assert res["windows"] >= 95 and res["trades"] == res["windows"] * 10    # both pages saved
    again = asyncio.run(tape.run(days=1, transport=httpx.MockTransport(handler), db_path=db_path, now=th.NOW))
    assert again == res                                                    # re-run: nothing duplicated
    rep = maker.run(db_path=db_path, min_train_days=0.3, test_days=0.3)
    assert rep["windows"] >= 95 and "kalshi/through" in rep["results"]
    assert (tmp_path / "maker_report.json").exists()
    maker.print_report(rep)
