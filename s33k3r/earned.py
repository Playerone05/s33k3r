"""Earned grades: each setup (a strategy on one coin) keeps its own record and earns its grade from new live calls.

This runs BESIDE the A/B/C on each call (rules.grade), which only says how big the gap to Kalshi's price is. Nothing here
changes a call, a rule, the old grades or the Proof record, and nothing reads these grades to make a call.

  C        Testing    everyone starts here
  B        Promising  ahead so far, but it could still be luck
  A        Proven     200+ rounds and clearly ahead after fees
  retired  Retired    clearly behind after fees

What keeps it honest (agreed Dec 29, 2026, before any call counted; change a line only by raising "version" and "start"):
* Only calls made after "start" count, on real order book prices, under the setup's current rules. New rules, new record.
* A grade can only change at set round counts: 100, 200, 400, 800... Looking after every call lets luck through.
* The margin of error is never smaller than the one a fairly priced contract has. Without that, a run of 95¢ favorites
  that happened not to lose yet looks certain.
* The newer half of the rounds has to be ahead too, so an edge that has faded can't live on old wins.
* Between those counts, an A or B goes back to C if its latest 100 rounds clearly lost.
* A call is filed under the grade its setup had WHEN IT WAS MADE, from the rounds that had settled by then. Filing by
  today's grade would hand A the lucky run that earned it.
* Changing or deleting a setup keeps its old calls and their grades. Otherwise tidying up a loser would flatter A.
* A record belongs to the rules, not the name: a copy with the same rules shares the same record.
"""
from __future__ import annotations

import bisect
import json
import math
import sqlite3
import threading
import time

from . import config, proof, strategies
from . import rules as rules_mod

LINES = {
    "version": 1,
    "start": 1798610400,     # Dec 30, 2026, midnight Central. Every setup starts at C with an empty record
    "first": 100,            # first count at which a grade can change; then it doubles
    "a_from": 200,           # an A needs at least this many rounds
    "a_margin": 3.0,         # average must be this many standard errors above zero
    "b_margin": 1.0,
    "out_margin": 2.0,       # retired when it's this many below zero
    "recent": 100,           # the latest rounds that can take an A or B away between counts
}
NAMES = {"A": "Proven", "B": "Promising", "C": "Testing", "retired": "Retired"}
QUIET_DAYS = 28


def margin(rows: list[dict]) -> tuple[float, float]:
    """(average result, its standard error). The error is the larger of what was seen and what fair prices would give."""
    n = len(rows)
    avg = sum(r["pnl"] for r in rows) / n
    seen = sum((r["pnl"] - avg) ** 2 for r in rows) / max(1, n - 1)
    fair = sum(r["price"] * (1 - r["price"]) for r in rows) / n
    return avg, math.sqrt(max(seen, fair) / n)


def next_look(n: int) -> int:
    c = LINES["first"]
    while c <= n:
        c *= 2
    return c


def judge(rows: list[dict]) -> str:
    """The grade at a set count, from every round so far."""
    L, n = LINES, len(rows)
    avg, se = margin(rows)
    if avg + L["out_margin"] * se < 0:
        return "retired"
    newer = rows[n // 2:]
    if sum(r["pnl"] for r in newer) <= 0:
        return "C"
    if n >= L["a_from"] and avg - L["a_margin"] * se > 0:
        return "A"
    return "B" if avg - L["b_margin"] * se > 0 else "C"


def _settled(r: dict) -> float:
    return r.get("settled_ts") or r.get("close_ts") or r["opened_ts"]


def walk(rows: list[dict]) -> tuple[str, bool]:
    """Go through one record in the order its rounds settled. Writes on each call the grade held when it was made, and
    returns today's grade and whether an A or B was lost on the way to it. A late result can't change older grades."""
    done = sorted(rows, key=lambda r: (_settled(r), r["opened_ts"]))
    grade, lost, look = "C", False, LINES["first"]
    when, held = [float("-inf")], ["C"]
    for i, r in enumerate(done, 1):
        was = grade
        if i == look:
            grade, look = judge(done[:i]), look * 2
        elif grade in ("A", "B"):
            avg, se = margin(done[max(0, i - LINES["recent"]):i])
            if avg + LINES["out_margin"] * se < 0:
                grade = "C"
        if grade != was:
            lost = grade == "C"
            when.append(_settled(r)); held.append(grade)
        if grade == "retired":
            break                                       # for good, under these rules
    for r in rows:
        r["earned"] = held[bisect.bisect_left(when, r["opened_ts"]) - 1]
    return grade, lost


def why(grade: str, n: int, lost: bool = False) -> str:
    more = next_look(n) - n
    ahead = f"Next check in {more:,} round{'' if more == 1 else 's'}."
    if grade == "retired":
        return "Clearly behind after fees. Only new rules get a new chance."
    return {"A": "Clearly ahead after fees at its last check.", "B": "Ahead at its last check, but it could still be luck.",
            "C": "No finished rounds yet." if not n else "Lost its grade: the newer rounds weren't ahead." if lost else
                 "Not enough to say yet." if n < LINES["first"] else "No clear edge so far."}[grade] + " " + ahead


_good: dict[str, list[dict]] = {}        # the last setups read for each coin, in case a file is caught half-written


def setups(coin: str) -> list[dict]:
    """The strategies a coin's bot is running, with the fingerprint of their rules. Follows strategies.load() (built-in
    ones when nothing was saved, missing rules filled in) but never writes: another bot may own that folder."""
    home = _dir(coin)
    if coin != config.COIN and not any((home / f).exists() for f in ("s33k3r.db", "strategies.json")):
        return []                                       # no bot has run for this coin
    base, out = dict(rules_mod.DEFAULTS), []
    try:
        raw = json.loads((home / "strategies.json").read_text())["strategies"]
        for s in raw:
            if isinstance(s, dict) and s.get("id"):
                out.append((str(s["id"]), str(s.get("name") or s["id"]), bool(s.get("active")), rules_mod.clean(s.get("rules") or {}, dict(base))))
    except OSError:
        pass
    except (ValueError, KeyError, TypeError, AttributeError):
        if coin in _good:
            return _good[coin]
    if not out:
        for sid, p in strategies.PRESETS.items():
            if sid in strategies.RETIRED:
                continue
            rules = strategies.preset_rules(sid)
            if sid == "math":
                try:
                    rules = rules_mod.clean(json.loads((home / rules_mod.path().name).read_text()), rules)
                except (OSError, ValueError):
                    pass
            out.append((sid, p["name"], strategies.DEFAULT_ACTIVE.get(sid, False), rules))
    _good[coin] = [{"id": i, "name": n, "active": a, "sig": proof.rules_sig(r)} for i, n, a, r in out]
    return _good[coin]


def _dir(coin: str):
    return config.DB_PATH.parent if coin == config.COIN else proof.coin_dir(coin)


def finished(coin: str) -> list[dict]:
    """Every settled call for a coin on real order book prices, oldest first. Opens its own read-only copy of the
    database, so a visitor to the page never makes the bot's own thread wait."""
    path = config.DB_PATH if coin == config.COIN else _dir(coin) / "s33k3r.db"
    if not path.exists():
        return []
    db = None
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        db.row_factory = sqlite3.Row
        return [{**dict(r), "coin": coin} for r in db.execute(
            "SELECT ticker, opened_ts, close_ts, settled_ts, side, price, secs_left, result, pnl, strategy, rules_sig "
            "FROM calls WHERE result!='' AND pnl IS NOT NULL AND rules_sig LIKE ? ORDER BY opened_ts, id", [proof.QUOTES + "%"])]
    except sqlite3.Error:
        return []
    finally:
        if db:
            db.close()


def score(rows: list[dict]) -> dict:
    """Calls, wins and cents per contract. Calls in the same round move together, so the range is worked out by round,
    and like the grades it is never narrower than fairly priced contracts would give."""
    n = len(rows)
    if not n:
        return {"n": 0, "wins": 0, "avg": None, "lo": None, "hi": None, "total": 0.0}
    avg, by = sum(r["pnl"] for r in rows) / n, {}
    for r in rows:
        k = round(r["close_ts"] or r["opened_ts"])
        by[k] = by.get(k, 0.0) + r["pnl"] - avg
    g = len(by)
    half = None
    if g > 1:
        seen, fair = sum(x * x for x in by.values()) * g / (g - 1), sum(r["price"] * (1 - r["price"]) for r in rows)
        half = 1.96 * math.sqrt(max(seen, fair)) / n
    return {"n": n, "wins": sum(1 for r in rows if r["pnl"] > 0), "avg": avg, "total": round(sum(r["pnl"] for r in rows), 4),
            "lo": None if half is None else avg - half, "hi": None if half is None else avg + half}


def records(rows: list[dict]) -> dict[str, dict]:
    """One coin's calls since the start, as one record per set of rules, old and deleted ones included. Two setups with
    the same rules make the same call, so a round counts once."""
    by: dict[str, dict[str, list[dict]]] = {}
    for r in rows:
        if r["opened_ts"] >= LINES["start"]:
            by.setdefault(r["rules_sig"], {}).setdefault(r["ticker"], []).append(r)
    out = {}
    for sig, rounds in by.items():
        first = [rs[0] for rs in rounds.values()]
        grade, lost = walk(first)
        for rs in rounds.values():
            for r in rs[1:]:
                r["earned"] = rs[0]["earned"]
        out[sig] = {"rows": first, "grade": grade, "lost": lost}
    return out


def build(coins: list[str], now: float | None = None) -> dict:
    """Every setup with its grade, and every finished call with the grade its setup had at the time."""
    now, calls, board, empty = now or time.time(), [], [], {"rows": [], "grade": "C", "lost": False}
    names: dict[str, str] = {}
    for coin in coins:
        rows, saved = finished(coin), setups(coin)
        recs = records(rows)
        for st in saved:
            names.setdefault(st["id"], st["name"])
            mine = [r for r in rows if r["strategy"] == st["id"]]
            rec = recs.get(st["sig"], empty)
            if not (st["active"] or mine):
                continue
            n, last = len(rec["rows"]), mine[-1]["opened_ts"] if mine else None
            board.append({"id": st["id"], "name": st["name"], "coin": coin, "active": st["active"], "grade": rec["grade"],
                          "label": NAMES[rec["grade"]], "why": why(rec["grade"], n, rec["lost"]), "next": next_look(n), "last": last,
                          "quiet": st["active"] and now - (last or LINES["start"]) > QUIET_DAYS * 86400, **score(rec["rows"])})
        calls += rows
    for r in calls:
        names.setdefault(r["strategy"], r["strategy"].replace("_", " ").capitalize())      # deleted since
    order = {g: i for i, g in enumerate(NAMES)}
    board.sort(key=lambda b: (order[b["grade"]], not b["active"], -b["n"], b["name"]))
    calls.sort(key=lambda r: r["opened_ts"])
    return {"board": board, "calls": calls, "names": names, "now": now}


_lock, _saved = threading.Lock(), {"at": 0.0, "key": None, "data": None}


def results(coins: list[str], days: int = 0, coin: str = "", grade: str = "", setup: str = "") -> dict:
    """What the Results page shows. The heavy part is kept for 20 seconds."""
    with _lock:
        key = (tuple(coins), str(config.DB_PATH))
        if _saved["key"] != key or time.monotonic() - _saved["at"] > 20:
            _saved.update(data=build(coins), key=key, at=time.monotonic())
        d = _saved["data"]
    rows = [r for r in d["calls"] if (not days or r["opened_ts"] >= d["now"] - days * 86400) and (not coin or r["coin"] == coin)
            and (not grade or r.get("earned") == grade) and (not setup or r["strategy"] == setup)]
    run, curve = 0.0, [0.0]
    for r in rows:
        run += r["pnl"]
        curve.append(round(run, 4))
    step = max(1, math.ceil(len(curve) / 300))
    points = [[i, curve[i]] for i in range(0, len(curve), step)]
    if points[-1][0] != len(curve) - 1:
        points.append([len(curve) - 1, curve[-1]])
    keep = ("coin", "opened_ts", "side", "price", "secs_left", "result", "pnl", "strategy")
    names, used = d["names"], {r["strategy"] for r in d["calls"]}
    return {"lines": LINES, "board": d["board"], "score": score(rows), "curve": points, "coins": coins,
            "setups": [{"id": k, "name": v} for k, v in sorted(names.items(), key=lambda x: x[1]) if k in used],
            "calls": [{**{k: r[k] for k in keep}, "name": names[r["strategy"]], "earned": r.get("earned")}
                      for r in rows[-100:][::-1]]}
