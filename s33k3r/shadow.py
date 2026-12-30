"""Forward-only paper comparison. No order, alert, model or rule writes."""
from __future__ import annotations

import json
import sqlite3
import time
from collections import defaultdict, deque
from contextlib import closing

from . import config, proof
from .calls import fee_per_contract

CUTS = (("S", 95), ("A+", 90), ("A", 85), ("B+", 80), ("B", 75), ("C", 65), ("D", 0))
SCHEMA = """
CREATE TABLE IF NOT EXISTS shadow_v1 (
    call_id INTEGER PRIMARY KEY, first_view TEXT NOT NULL, pick TEXT
);
CREATE TABLE IF NOT EXISTS shadow_scan (
    id INTEGER PRIMARY KEY CHECK(id=1), ts REAL, closes REAL, snapshot TEXT
);
"""


def grade(score):
    return next(g for g, cut in CUTS if score >= cut)


def reversal(bars, side, spot):
    """Compare the last completed candle with the preceding ten, never a future bar."""
    last = bars[-1]
    prior = bars[-11:-1]
    if side == "YES":
        level = max(b["h"] for b in prior)
        if last["h"] > level and min(last["c"], spot) <= level:
            return "Failed upside breakout"
    else:
        level = min(b["l"] for b in prior)
        if last["l"] < level and max(last["c"], spot) >= level:
            return "Failed downside breakout"
    sign = 1 if side == "YES" else -1
    if sign * (spot - last["c"]) < 0 and sign * (last["c"] - prior[-1]["c"]) < 0:
        return "Two moves against the call"
    return None


def evaluate(m, st, signal, context, now):
    side = signal["signal"]
    yes = side == "YES"
    key = side.lower()
    price, bid = m.get(key + "_ask"), m.get(key + "_bid")
    size = m.get(key + "_ask_size") or 0
    spread = price - bid if None not in (price, bid) else None
    edge = signal.get("edge_" + key)
    regime = context["condition"]["label"]
    bars, spot = context["bars"], context["spot"]
    direction = "up" if yes else "down"
    sign = 1 if yes else -1
    ready = len(bars) >= 21 and regime in ("Mixed", "Sideways", "Uptrend", "Downtrend")
    risk = reversal(bars, side, spot) if ready else None
    counter = regime == ("Downtrend" if yes else "Uptrend")
    sideways = regime == "Sideways"
    trend = context["trends"]
    points = {
        "Edge /30": max(0, min(30, round((edge or 0) * 300))),
        "Trend /20": sum(10 for k in ("1m", "5m") if trend.get(k) == direction),
        "Momentum /15": 15 if ready and sign * (spot - bars[-3]["c"]) > 0 else 0,
        "Spread /10": 10 if spread is not None and 0 <= spread <= .02 + 1e-9 else 0,
        "Depth /10": 10 if size >= config.FEE_CONTRACTS else 0,
        "Regime /10": 0 if counter or sideways or not ready else 5 if regime == "Mixed" else 10,
        "VWAP /5": 5 if sign * (context.get("vs_vwap") or 0) > 0 else 0,
    }
    score = sum(points.values())
    # A skip at the first observation is final for this round. A wait can qualify on a later, cheaper snapshot.
    stops, waits = [], []
    if st["rules"].get("model") == "blend" and not signal.get("validated"):
        stops.append("Blend validation pending")
    if risk:
        stops.append(risk)
    if counter or sideways:
        stops.append("Opposing trend" if counter else "Sideways regime")
    if not ready:
        waits.append("Need fresh closed candles")
    if edge is None or edge < .06:
        waits.append("Edge below 6¢")
    if spread is None or not 0 <= spread <= .03 + 1e-9 or not price or price >= 1:
        waits.append("Missing or wide quote")
    if size < config.FEE_CONTRACTS:
        waits.append("Insufficient ask depth")
    if score < 85:
        waits.append("Score below 85")
    return {"strategy": st["id"], "name": st["name"], "side": side, "ts": now,
            "price": price, "edge": edge, "grade": grade(score), "score": score,
            "points": points, "regime": regime, "reasons": stops + waits,
            "decision": "Skip" if stops else "Wait" if waits else "Paper entry"}


def observe(engine, now, stale, spot, ind):
    db, m = engine.store.db, engine.market
    if not getattr(engine, "_shadow_ready", False):
        db.executescript(SCHEMA)
        engine._shadow_ready = True
    views = []
    active = [s for s in engine.strategies if s["active"] and
              engine.strat_state.get(s["id"], {}).get("signal") in ("YES", "NO")]
    if not stale and active and spot and m["close_ts"] > now:
        context = {"bars": (engine.tf_candles.get(60) or [])[:-1], "spot": spot,
                   "condition": engine._condition(now), "trends": engine._trends(),
                   "vs_vwap": (ind or {}).get("vs_vwap")}
        for st in active:
            signal = engine.strat_state[st["id"]]
            row = db.execute("""SELECT c.id, c.side, c.price, c.opened_ts, c.rules_sig, s.first_view, s.pick
                FROM calls c LEFT JOIN shadow_v1 s ON s.call_id=c.id
                WHERE c.ticker=? AND c.strategy=? LIMIT 1""", (m["ticker"], st["id"])).fetchone()
            if not row or row["side"] != signal["signal"] or row["rules_sig"] != proof.rules_sig(st["rules"]):
                continue
            if not row["first_view"] and row["opened_ts"] < now:
                continue  # never reconstruct the first tick of an older call
            view = evaluate(m, st, signal, context, now)
            first = json.loads(row["first_view"]) if row["first_view"] else view
            if row["first_view"] and first["decision"] == "Skip":
                views.append(first)
                continue
            if row["pick"]:
                if view["decision"] == "Paper entry":
                    view["recorded"] = True
                    views.append(view)
                continue
            if row["first_view"] and view["decision"] == "Paper entry" and view["price"] >= row["price"]:
                view.update(decision="Wait", reasons=["Waiting for a lower ask than the first call"])
            if not row["first_view"]:
                db.execute("INSERT INTO shadow_v1(call_id, first_view) VALUES (?,?)",
                           (row["id"], json.dumps(view)))
            if view["decision"] == "Paper entry":
                view["fee"] = fee_per_contract(view["price"], engine.calls.fee_rate)
                db.execute("UPDATE shadow_v1 SET pick=? WHERE call_id=? AND pick IS NULL",
                           (json.dumps(view), row["id"]))
            elif view["decision"] == "Skip" and row["first_view"]:
                # A later adverse tick is a temporary veto, never rewrite the initial observation.
                view["decision"] = "Wait"
            views.append(view)
    # Keep the latest candidate visible after the paper entry, but only while it is still qualified.
    db.execute("INSERT OR REPLACE INTO shadow_scan VALUES (1,?,?,?)",
               (now, m["close_ts"] if not stale else now, json.dumps(views)))
    db.commit()


def scanner(db, now):
    rows = []
    for coin in dict.fromkeys([config.COIN] + list(config.WATCH_COINS)):
        row = {"coin": coin.upper(), "status": "Offline"}
        try:
            if coin == config.COIN:
                snap = db.execute("SELECT * FROM shadow_scan").fetchone()
            elif config.SIM:
                snap = None
            else:
                path = proof.coin_dir(coin) / "s33k3r.db"
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.05)) as other:
                    other.row_factory = sqlite3.Row
                    snap = other.execute("SELECT * FROM shadow_scan").fetchone()
            if snap and 0 <= now - snap["ts"] < config.STALE_SECS and snap["closes"] > now:
                views = json.loads(snap["snapshot"])
                row["status"] = "No candidate"
                if views:
                    best = max(views, key=lambda v: (v["decision"] == "Paper entry", v["decision"] == "Wait", v["score"]))
                    row.update(status=best["decision"], best=best)
        except (sqlite3.Error, ValueError, OSError):
            pass
        rows.append(row)
    return sorted(rows, key=lambda r: (r["status"] == "Paper entry", r.get("best", {}).get("score", -1)), reverse=True)


def metrics(values):
    peak = equity = drawdown = wins = 0
    for pnl in values:
        equity += pnl
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
        wins += pnl > 0
    n = len(values)
    return {"n": n, "net": equity, "avg": equity / n if n else None,
            "win": wins / n if n else None, "dd": drawdown}


def learn_cut(samples):
    """Select on older first calls only. Screen the chosen cut on newer calls once."""
    if len(samples) < 60:
        return None
    split = len(samples) * 2 // 3
    older, newer = samples[:split], samples[split:]

    def gain(rows, cut):
        skipped = [p for score, p in rows if score < cut]
        if min(len(skipped), len(rows) - len(skipped)) < 10:
            return None
        return -sum(skipped)  # change vs retaining all first calls

    candidates = [(gain(older, cut), cut) for _, cut in CUTS if cut]
    best, cut = max(((v, c) for v, c in candidates if v is not None), default=(0, 0))
    check = gain(newer, cut)
    if best > 0 and check is not None and check > 0:
        return {"cut": cut, "older": best, "newer": check, "n": len(samples)}
    return None


def read_report(path):
    """Use a separate read-only connection so reporting never holds the market loop."""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        db.row_factory = sqlite3.Row
        return report(db)


def report(db, now=None):
    now = time.time() if now is None else now
    out = {"scan": scanner(db, now), "board": [], "recent": [], "reviews": [],
           "grades": [], "regimes": [], "filters": [], "days": 30}
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='shadow_v1'").fetchone():
        return out
    recent = deque(maxlen=12)
    pairs, grades, regimes, vetoes = (defaultdict(list) for _ in range(4))
    names = {}
    training = defaultdict(list)
    rows = db.execute("""SELECT s.first_view, s.pick, c.pnl, c.opened_ts, c.ticker,
                         c.result, c.side, c.strategy, c.rules_sig, c.close_ts
                         FROM shadow_v1 s JOIN calls c ON c.id=s.call_id
                         WHERE c.opened_ts>=? ORDER BY c.opened_ts,c.id""", (now - 30 * 86400,))
    for row in rows:
        first = json.loads(row["first_view"])
        pick = json.loads(row["pick"]) if row["pick"] else None
        settled = row["result"] in ("yes", "no") and row["pnl"] is not None
        baseline = row["pnl"] if settled else None
        paper = None
        if pick and settled:
            paper = int(row["side"].lower() == row["result"]) - pick["price"] - pick["fee"]
        recent.append({"ticker": row["ticker"], "first": first, "pick": pick,
                              "baseline": baseline, "paper": paper, "closed": now >= row["close_ts"]})
        if not settled:
            continue
        key = (row["strategy"], row["rules_sig"])
        names[key] = first["name"]
        pairs[key].append((baseline, paper))
        training[key].append((first["score"], baseline))
        grades[first["grade"]].append(baseline)
        regimes[key, first["regime"]].append(baseline)
        if not pick:
            for reason in first["reasons"]:
                vetoes[reason].append(baseline)
    out["recent"] = list(reversed(recent))
    for key, records in pairs.items():
        trial = learn_cut(training[key])
        if trial:
            out["reviews"].append(
                f"{names[key]} · {key[1][-5:]} · {trial['n']} calls. Test a {trial['cut']}-point minimum "
                f"on future first calls. Filtering added ${trial['older']:.2f} on the older two thirds "
                f"and ${trial['newer']:.2f} on the newer third vs taking every first call.")
        base = metrics([b for b, _ in records])
        paper = metrics([p for _, p in records if p is not None])
        out["board"].append({"name": names[key], "version": key[1][-5:], "base": base,
                             "paper": paper, "delta": paper["net"] - base["net"],
                             "avoided": sum(b < 0 and p is None for b, p in records),
                             "missed": sum(b > 0 and p is None for b, p in records)})
    out["board"].sort(key=lambda r: (r["paper"]["n"] > 0, r["paper"]["net"],
                                     -r["paper"]["dd"], r["paper"]["win"] or 0), reverse=True)
    out["grades"] = [{"grade": g, **metrics(grades[g])} for g, _ in CUTS]
    for (key, regime), values in regimes.items():
        stats = metrics(values)
        label = names[key] + " · " + key[1][-5:] + " · " + regime
        out["regimes"].append({"label": label, **stats})
        # Require consecutive halves to agree before suggesting a follow-up test.
        if len(values) >= 30 and regime not in ("Waiting for candles", "Paused"):
            split = len(values) // 2
            early, late = sum(values[:split]), sum(values[split:])
            if early < 0 and late < 0:
                out["reviews"].append(label + " lost in both halves. Test excluding this regime on new rounds.")
            elif early > 0 and late > 0:
                out["reviews"].append(label + " gained in both halves. Test this group separately on new rounds.")
    for reason, values in vetoes.items():
        out["filters"].append({"reason": reason, "missed": sum(b > 0 for b in values),
                               "avoided": sum(b < 0 for b in values), **metrics(values)})
    return out
