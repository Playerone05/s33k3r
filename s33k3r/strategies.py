"""Strategies: named rule sets that make calls side by side on the same live data.

Saved in data/strategies.json (per coin). Each one has its own rules and its own call record
(was each call right?). Nothing here can place orders: you trade on Kalshi yourself.
"""
from __future__ import annotations

import json
import re

from . import config
from . import rules as rules_mod

PRESETS = {
    "math": {
        "name": "Math edge",
        "desc": "Our probability vs Kalshi's ask",
        "rules": {},
    },
    "strong_momentum": {
        "name": "Strong Momentum",
        "desc": "Buys the side BTC is already moving toward",
        # Rules from github.com/preceptress/btc-15-minute-prediction-model (idea, not code)
        "rules": {"min_secs_left": 120, "max_secs_left": 720, "min_price": 0.20, "max_price": 0.85,
                  "max_spread": 0.05, "min_edge": 0.03, "min_move": 0.0012, "confirm_minutes": 3,
                  "side_balance": True, "side_balance_n": 10, "side_balance_max": 0.80,
                  "est_strike_min_edge": 0.12},
    },
    "blend": {
        "name": "Blend",
        "desc": "Kalshi price + math + momentum, trained (only if it passes its test)",
        "rules": {"model": "blend"},
    },
    # The full-year walk-forward test (Dec 2026) found the blend's only clearly positive slices early in
    # the round (+1.6¢ at 14 min left) and at 5–10¢ edges (+1.9¢). Picked after looking, so it is a lead
    # to confirm on new rounds and other coins, not a proven edge: watch-only.
    "early_blend": {
        "name": "Early blend",
        "desc": "The trained blend, early in the round, 5¢+ edge. Not proven: watch only",
        "start_on": True,
        "rules": {"model": "blend", "watch_unproven": True, "min_secs_left": 720, "max_secs_left": 840,
                  "min_edge": 0.05},
    },
    # Common public strategies, added so the report card can test them on your own data.
    # A Bot for Kalshi study of 6,298 BTC windows found all of these slightly negative after fees.
    "leader": {
        "name": "Buy the leader",
        "desc": "Buys whichever side Kalshi prices above 50¢",
        "rules": {"entry": "leader", "min_secs_left": 120, "max_secs_left": 600, "min_price": 0.55,
                  "max_price": 0.85, "max_spread": 0.05},
    },
    "late_favorite": {
        "name": "Late favorite",
        "desc": "Buys the 90–99¢ favorite in the last 5 minutes",
        "rules": {"entry": "leader", "min_secs_left": 30, "max_secs_left": 300, "min_price": 0.90,
                  "max_price": 0.99, "max_spread": 0.03},
    },
    "fade": {
        "name": "Fade the leader",
        "desc": "Buys the cheaper side, betting the favorite is overpriced",
        "rules": {"entry": "fade", "min_secs_left": 120, "max_secs_left": 600, "min_price": 0.15,
                  "max_price": 0.45, "max_spread": 0.05},
    },
    "streak": {
        "name": "Streak",
        "desc": "Repeats the last 2 results when they agree",
        "rules": {"entry": "streak", "streak_n": 2, "min_secs_left": 600, "max_secs_left": 840,
                  "min_price": 0.30, "max_price": 0.70, "max_spread": 0.05},
    },
    # Chart setups from popular trading educators, as exact rules (see setups.py)
    "joovier": {
        "name": "Joovier superscalp",
        "desc": "1m Heikin Ashi + 100 EMA: clean pullback, then a high-volume doji",
        "rules": {"entry": "joovier", "setup_fresh_secs": 120, "min_secs_left": 120, "max_secs_left": 840,
                  "min_price": 0.25, "max_price": 0.80, "max_spread": 0.05},
    },
    "icc": {
        "name": "ICC (Trades by Sci)",
        "desc": "5m break, pullback, continuation, with the 1-hour trend",
        "rules": {"entry": "icc", "setup_fresh_secs": 300, "min_secs_left": 120, "max_secs_left": 840,
                  "min_price": 0.25, "max_price": 0.80, "max_spread": 0.05},
    },
    # New candle-based ideas to backtest (added after studying Trenches). Start switched off; the report
    # card grades them on your year of data and you flip on whatever clears zero.
    "sr_break": {
        "name": "S/R break",
        "desc": "Price closes through support/resistance (pivots), trading the break",
        "rules": {"entry": "sr_break", "setup_fresh_secs": 180, "min_secs_left": 120, "max_secs_left": 840,
                  "min_price": 0.20, "max_price": 0.85, "max_spread": 0.05},
    },
    "sr_bounce": {
        "name": "S/R bounce",
        "desc": "Price reaches support/resistance and turns away, trading the bounce",
        "rules": {"entry": "sr_bounce", "setup_fresh_secs": 180, "min_secs_left": 120, "max_secs_left": 840,
                  "min_price": 0.20, "max_price": 0.85, "max_spread": 0.05},
    },
    "breakout": {
        "name": "Breakout",
        "desc": "Price breaks the last 15 minutes' high or low",
        "rules": {"entry": "breakout", "setup_fresh_secs": 180, "min_secs_left": 120, "max_secs_left": 840,
                  "min_price": 0.20, "max_price": 0.85, "max_spread": 0.05},
    },
    "mean_reversion": {
        "name": "Mean reversion",
        "desc": "Fades a move stretched far from its recent average",
        "rules": {"entry": "revert", "setup_fresh_secs": 180, "min_secs_left": 120, "max_secs_left": 840,
                  "min_price": 0.20, "max_price": 0.85, "max_spread": 0.05},
    },
}
DEFAULT_ACTIVE = {"math": True, "strong_momentum": True, "early_blend": True}       # everything else starts switched off
RETIRED = {"leader", "late_favorite", "fade", "streak", "joovier", "icc",            # tested, all lose; kept in code, off the roster
           "sr_break", "sr_bounce", "breakout", "mean_reversion"}                   # candle ideas from the Trenches study — all lost on BTC too


def _path():
    return config.DB_PATH.parent / "strategies.json"


def preset_rules(preset: str) -> dict:
    return rules_mod.clean(PRESETS[preset]["rules"], dict(rules_mod.DEFAULTS))


def _defaults() -> list[dict]:
    out = []
    for sid, p in PRESETS.items():
        if sid in RETIRED:
            continue
        rules = preset_rules(sid)
        if sid == "math":  # keep rules the user already tuned on the single-rules dashboard
            try:
                rules = rules_mod.clean(json.loads(rules_mod.path().read_text()), rules)
            except (OSError, ValueError):
                pass
        out.append({"id": sid, "name": p["name"], "desc": p["desc"], "preset": sid,
                    "active": DEFAULT_ACTIVE.get(sid, False), "rules": rules})
    return out


def load() -> list[dict]:
    try:
        raw = json.loads(_path().read_text())
        data = raw["strategies"]
    except (OSError, ValueError, KeyError, TypeError):
        return _defaults()
    # presets added after this file was saved show up once, switched off (a deleted one stays deleted)
    seen = set(raw.get("presets_seen") or ["math", "strong_momentum", "blend"])
    have = {s.get("id") for s in data if isinstance(s, dict)}
    added = [sid for sid in PRESETS if sid not in seen and sid not in have and sid not in RETIRED]
    for sid in added:
        p = PRESETS[sid]
        data.append({"id": sid, "name": p["name"], "desc": p["desc"], "preset": sid, "active": bool(p.get("start_on")),
                     "rules": preset_rules(sid)})
    out = []
    dropped = False
    for s in data:
        if not isinstance(s, dict) or not s.get("id"):
            continue
        if s.get("id") in RETIRED and not s.get("active"):   # retire the losers, but keep one the user turned on
            dropped = True
            continue
        out.append({"id": str(s["id"]), "name": str(s.get("name") or s["id"]), "desc": str(s.get("desc") or ""),
                    "preset": s.get("preset") or "math", "active": bool(s.get("active")),
                    "rules": rules_mod.clean(s.get("rules") or {}, dict(rules_mod.DEFAULTS))})
    if out and (added or dropped or set(PRESETS) - seen):
        save(out)
    return out or _defaults()


def save(items: list[dict]) -> list[dict]:
    _path().parent.mkdir(parents=True, exist_ok=True)
    _path().write_text(json.dumps({"strategies": items, "presets_seen": list(PRESETS)}, indent=1))
    return items


def get(items: list[dict], sid: str) -> dict | None:
    return next((s for s in items if s["id"] == sid), None)


def update(sid: str, changes: dict) -> list[dict]:
    """Change a strategy's name, active switch and/or rules."""
    items = load()
    s = get(items, sid)
    if not s:
        raise KeyError(sid)
    if "name" in changes and str(changes["name"]).strip():
        s["name"] = str(changes["name"]).strip()[:60]
    if "active" in changes:
        s["active"] = bool(changes["active"])
    if isinstance(changes.get("rules"), dict):
        s["rules"] = rules_mod.clean(changes["rules"], s["rules"])
    return save(items)


def create(name: str, preset: str = "math", rules: dict | None = None, active: bool = False) -> list[dict]:
    """New strategy from a preset; starts OFF so nothing trades until you switch it on."""
    if preset not in PRESETS:
        raise KeyError(preset)
    items = load()
    base = re.sub(r"[^a-z0-9]+", "_", (name or preset).lower()).strip("_")[:30] or preset
    sid, n = base, 2
    while get(items, sid):
        sid, n = f"{base}_{n}", n + 1
    items.append({"id": sid, "name": (name or PRESETS[preset]["name"])[:60], "desc": PRESETS[preset]["desc"],
                  "preset": preset, "active": bool(active),
                  "rules": rules_mod.clean(rules or {}, preset_rules(preset))})
    return save(items)


def delete(sid: str) -> list[dict]:
    items = [s for s in load() if s["id"] != sid]
    if not items:
        return []                      # refuse to delete the last one (caller reports it)
    return save(items)
