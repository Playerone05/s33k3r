"""Read-only 15-minute replay. No live model, grade gate or strategy edits."""
from __future__ import annotations

import math
import sqlite3
import threading
from collections import defaultdict
from contextlib import closing

from . import blend, calibration, config, indicators, model, rules, shadow, strategies

DAY = 86400
LOCK = threading.Lock()
PRESETS = ("early_blend", "strong_momentum", "math")


def load(path, days, end):
    if not path.is_file():
        raise ValueError("No local database for this coin.")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        latest = db.execute("SELECT max(close_ts) FROM hist_windows WHERE result IN ('yes','no')").fetchone()[0]
        if not latest:
            raise ValueError("Download settled history first.")
        end = end or latest
        start = end - days * DAY
        windows = [dict(w) for w in db.execute(
            "SELECT * FROM hist_windows WHERE result IN ('yes','no') AND close_ts>? AND close_ts<=? ORDER BY close_ts",
            (start - 21 * DAY, end))]
        bars = {r["t"]: dict(r) for r in db.execute("SELECT * FROM btc_1m WHERE t BETWEEN ? AND ?",
                                                   (start - 21 * DAY - 7200, end))}
        quotes = defaultdict(dict)
        for r in db.execute("""SELECT q.ticker, secs_left, yes_bid, yes_ask FROM hist_quotes q
                JOIN hist_windows w ON w.ticker=q.ticker WHERE w.close_ts>? AND w.close_ts<=?
                AND 0 <= yes_bid AND yes_bid <= yes_ask AND yes_ask <= 1""", (start - 21 * DAY, end)):
            quotes[r["ticker"]][r["secs_left"]] = (r["yes_bid"], r["yes_ask"])
    return start, end, windows, bars, quotes


def snapshot(w, left, quote, bars):
    t = int(w["close_ts"] - left)
    strike = w["strike"]
    if not strike or t - 60 not in bars:
        return None
    hist = [bars[i] for i in range(t - 3660, t, 60) if i in bars]
    if len(hist) < 30:
        return None
    closes = [b["c"] for b in hist]
    spot = closes[-1]
    sigma = max(model.sigma_from_closes(closes) or 0, config.SIGMA_FLOOR)
    p = model.fair_prob_yes(spot, strike, sigma, left)
    bid, ask = quote
    mid = (bid + ask) / 2
    past = bars.get(t - 240)
    return dict(left=left, bid=bid, ask=ask, mid=mid, p=p, hist=hist,
                move=math.log(spot / strike), confirm=math.log(spot / past["c"]) if past else None,
                x=blend.features(p, mid, bid, ask, closes, sigma))


def condition(hist):
    if hist[-1]["t"] - hist[-21]["t"] != 1200:
        return "Unknown"
    chop = indicators.chop_series(hist[-15:])[-1]
    if chop is None or chop >= 62:
        return "Sideways"
    trend = indicators.trend_of([b["c"] for b in hist[-60:]])
    if chop <= 38 and trend in ("up", "down"):
        return "Uptrend" if trend == "up" else "Downtrend"
    return "Mixed"


def train(windows, bars, quotes, cutoff):
    rows = []
    for w in windows:
        if not cutoff - 14 * DAY < w["close_ts"] <= cutoff:
            continue
        q = quotes.get(w["ticker"], {}).get(840)
        r = snapshot(w, 840, q, bars) if q else None
        if r:
            rows.append(dict(left=840, x=r["x"], outcome=int(w["result"] == "yes")))
    # The live nearest checkpoint for 14, 13 and 12 minutes is 14 (ties go to 14).
    fitted = blend.fit_all(rows).get("840") if len(rows) >= 500 else None
    return fitted, len(rows)


def fit_weights(windows, bars, quotes, cutoff, settings):
    """The previous week calibrates predictions from a model frozen before that week."""
    boundary = cutoff - 7 * DAY
    prior, _ = train(windows, bars, quotes, boundary)
    fits = {sid: calibration.Fit() for sid in settings}
    for w in windows:
        if not boundary < w["close_ts"] <= cutoff:
            continue
        for left, quote in quotes.get(w["ticker"], {}).items():
            r = snapshot(w, left, quote, bars)
            if not r:
                continue
            for sid, spec in settings.items():
                if not spec["min_secs_left"] <= left <= spec["max_secs_left"]:
                    continue
                if sid == "early_blend":
                    if not prior:
                        continue
                    prediction = float(blend.predict(prior, [r["x"]])[0])
                else:
                    prediction = r["p"]
                fits[sid].add(w["ticker"], r["mid"], prediction, int(w["result"] == "yes"))
    return {sid: dict(weight=fit.weight(), rounds=len(fit.rounds)) for sid, fit in fits.items()}


def summarize(trades, size):
    values = [r["net"] for r in trades]
    stats = shadow.metrics(values)
    low, high = blend._ci(values)
    total = 0
    curve = []
    for row in trades:
        total += row["net"] * size
        curve.append([row["close"], round(total, 4)])
    return dict(n=stats["n"], win=stats["win"], avg=stats["avg"], total=total,
                dd=stats["dd"] * size, low=low, high=high, curve=curve,
                estimated=sum(r["edge"] for r in trades) / len(trades) if trades else None)


def replay(path, days=7, end=None, size=10, fee=7., slip=0., floor=0., cap=99., spread=100.,
           earliest=14, latest=1, regime="All", grade="Any", weight=100):
    start, end, windows, bars, quotes = load(path, days, end)
    tests = [w for w in windows if w["close_ts"] > start]
    if not tests or not bars or not any(quotes.get(w["ticker"]) for w in tests):
        raise ValueError("No matching settled rounds with candles and quotes. Refresh history for this period.")
    settings = {sid: strategies.preset_rules(sid) for sid in PRESETS}
    for spec in settings.values():
        spec["min_edge"] = max(spec["min_edge"], floor / 100, dict(rules.GRADE_CUTS).get(grade, 0))
        spec["max_spread"] = min(spec["max_spread"], spread / 100)
        spec["max_price"] = min(spec["max_price"], cap / 100)
    variants = {"Early Blend": "early_blend", "Early · 14m only": "early_blend",
                "Momentum": "strong_momentum", "Momentum · A only": "strong_momentum", "Math Edge": "math"}
    books = {name: [] for name in variants}
    scores = {sid: calibration.Scores() for sid in settings}
    paired = {sid: {"fixed": [], "learned": []} for sid in settings}
    folds, usable, complete, blend_rounds = [], 0, 0, 0
    cutoff = None
    for w in tests:
        boundary = start + int((w["close_ts"] - start - 1) // (7 * DAY)) * 7 * DAY
        if cutoff != boundary:
            cutoff = boundary
            fitted, n = train(windows, bars, quotes, cutoff)
            weights = fit_weights(windows, bars, quotes, cutoff, settings)
            folds.append({"cutoff": cutoff, "weights": weights, "training": n, "ready": fitted is not None})
        seen = set()
        usable_minutes = 0
        early = False
        for left in range(earliest * 60, latest * 60 - 1, -60):
            quote = quotes.get(w["ticker"], {}).get(left)
            r = snapshot(w, left, quote, bars) if quote else None
            if not r:
                continue
            usable_minutes += 1
            if left >= 720 and fitted:
                early = True
            if regime != "All" and condition(r["hist"]) != regime:
                continue
            q = float(blend.predict(fitted, [r["x"]])[0]) if fitted and left >= 720 else None
            forecasts = {}
            for sid, spec in settings.items():
                raw = q if sid == "early_blend" else r["p"]
                learned = weights[sid]["weight"]
                if raw is None or learned is None or not spec["min_secs_left"] <= left <= spec["max_secs_left"]:
                    continue
                fixed = calibration.mix(r["mid"], raw, weight / 100)
                adjusted = calibration.mix(r["mid"], raw, learned)
                scores[sid].add(w["ticker"], int(w["result"] == "yes"), r["mid"], raw, fixed, adjusted)
                forecasts[sid] = (fixed, adjusted)
            candidates = [(name, sid, books[name], None) for name, sid in variants.items()]
            for sid, (fixed, adjusted) in forecasts.items():
                candidates.extend([((sid, mode), sid, paired[sid][mode], value)
                                   for mode, value in (("fixed", fixed), ("learned", adjusted))])
            for name, sid, book, override in candidates:
                if name in seen or (name == "Early · 14m only" and left != 840):
                    continue
                spec = settings[sid]
                if not spec["min_secs_left"] <= left <= spec["max_secs_left"]:
                    continue
                p = q if sid == "early_blend" else r["p"]
                if p is None:
                    continue
                p = calibration.mix(r["mid"], p, weight / 100) if override is None else override
                ask, no = r["ask"], 1 - r["bid"]
                ey = model.edge(p, ask, size, fee / 100)
                en = model.edge(1-p, no, size, fee / 100)
                active = dict(spec, min_edge=max(.06, spec["min_edge"])) if name == "Momentum · A only" else spec
                side, _ = rules.evaluate(active, dict(p=p, secs_left=left, yes_bid=r["bid"], yes_ask=ask,
                    no_ask=no, edge_yes=ey, edge_no=en, ind={}, move=r["move"], confirm=r["confirm"],
                    recent_sides=[a["side"] for a in book[-10:]]))
                if side not in ("YES", "NO"):
                    continue
                # Slippage stresses the fill after signal selection, never changes the decision.
                price = min(1., (ask if side == "YES" else no) + slip / 100)
                win = side.lower() == w["result"]
                net = int(win) - price - model.taker_fee_per_contract(price, size, fee / 100)
                book.append(dict(close=w["close_ts"], side=side, net=net, edge=ey if side == "YES" else en))
                seen.add(name)
        usable += usable_minutes > 0
        complete += usable_minutes == earliest - latest + 1
        blend_rounds += early
    if not usable:
        raise ValueError("No matched quote and price history for the selected minutes.")
    comparison = {}
    for sid, score in scores.items():
        comparison[sid] = score.result()
        for mode, trades in paired[sid].items():
            stats = summarize(trades, size)
            comparison[sid][mode] = dict(n=stats["n"], total=stats["total"], avg=stats["avg"])
    return dict(calibration=comparison, fixed_weight=weight, start=start, end=end, rounds=len(tests), usable=usable, complete=complete,
                blend_rounds=blend_rounds, folds=folds, size=size,
                rows=[dict(name=name, **summarize(trades, size)) for name, trades in books.items()])
