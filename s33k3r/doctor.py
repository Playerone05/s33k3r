"""python -m s33k3r.doctor  (s33k doctor): is the running bot healthy?

Reads only. Prints counts, ages and our own results: no keys, no balances, no account data, no raw
market feeds, so the output is safe to paste into a chat. Exit code 1 when something needs a look.
"""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import subprocess
import time
import urllib.request

from . import config, proof

PRICE_OLD, KALSHI_OLD = 15, 30                  # seconds, the same limits the dashboard uses


def ago(secs: float | None) -> str:
    if secs is None:
        return "never"
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if secs >= size:
            return f"{secs / size:.0f}{unit}"
    return f"{max(secs, 0):.0f}s"


def scrub(text: str) -> str:
    """Error text can carry web addresses and ids: keep what failed, drop the rest."""
    text = re.sub(r"\?\S*", "", str(text))
    return re.sub(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F-]{20,}|\b[A-Za-z0-9+/_=-]{40,}", "[hidden]", text)[:160]


def check_state(s: dict) -> list[tuple[str, str]]:
    """(level, message) from the bot's own snapshot. Levels: ok, warn, bad."""
    out = []
    for key, name, limit in (("price_age", "Exchange prices", PRICE_OLD), ("kalshi_age", "Kalshi quotes", KALSHI_OLD)):
        age = s.get(key)
        out.append(("ok" if age is not None and age <= limit else "bad", f"{name}: last one {ago(age)} ago"))
    ix = (s.get("index") or {}).get("status") or "off"
    out.append(("ok" if ix == "live" else "warn", f"Settlement index: {scrub(ix)}"))
    for name, err in (s.get("errors") or {}).items():
        out.append(("warn", f"Error in {name}: {scrub(err)}"))
    return out


def check_db(db: sqlite3.Connection, now: float) -> list[tuple[str, str]]:
    out = []
    for table, name, limit in (("ticks", "Prices saved", 120), ("flow", "Trade flow saved", 900), ("orderbook", "Order books saved", 900)):
        last = db.execute(f"SELECT MAX(ts) FROM {table}").fetchone()[0]
        out.append(("ok" if last and now - last <= limit else "warn", f"{name}: last one {ago(now - last if last else None)} ago"))
    first = db.execute("SELECT MIN(open_ts) FROM windows").fetchone()[0]
    end = now // 900 * 900
    start = max(end - 86400, -(-(first or end) // 900) * 900)
    want = int((end - start) // 900)
    have = db.execute("SELECT COUNT(*) FROM windows WHERE open_ts >= ? AND close_ts <= ?", [start, end]).fetchone()[0]
    if want > 0:
        out.append(("ok" if have >= want * .95 else "warn", f"Rounds watched in the last day: {have} of {want}"))
    late = db.execute("SELECT COUNT(*) FROM windows WHERE result='' AND close_ts BETWEEN ? AND ?", [now - 7 * 86400, now - 3600]).fetchone()[0]
    out.append(("warn" if late else "ok", f"Rounds still without a result after an hour: {late}"))
    return out


def fetch_state(port: int) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5) as r:
            return json.load(r)
    except (OSError, ValueError):
        return None


def git(*args: str) -> str:
    try:
        return subprocess.run(["git", "-C", str(config.ROOT), *args], capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def coins() -> list[str]:
    try:
        saved = (config.ROOT / "data" / ".watch_coins").read_text().strip().split(",")
    except OSError:
        saved = config.WATCH_COINS
    rest = [c for c in saved if c in config.COINS and c != "btc"]
    return ["btc", *rest]                       # install.sh gives them ports 8000, 8001, … in this order


def main() -> int:
    now, worst, mark = time.time(), "ok", {"ok": "  ok  ", "warn": " LOOK ", "bad": " BAD  "}

    def say(items: list[tuple[str, str]]) -> None:
        nonlocal worst
        for level, text in items:
            worst = max(worst, level, key=("ok", "warn", "bad").index)
            print(f"[{mark[level]}] {text}")

    print(f"s33k3r health check · {time.strftime('%Y-%m-%d %H:%M')}")
    behind = git("rev-list", "--count", "HEAD..origin/main") or "0"
    branch = git("branch", "--show-current")
    say([("ok" if branch == "main" else "warn", f"Code: {git('rev-parse', '--short', 'HEAD') or 'unknown'} on {branch or 'no branch'}"
          + (f", {behind} updates behind" if behind != "0" else ""))])
    if git("status", "--porcelain", "--untracked-files=no"):
        say([("warn", "The live code has unsaved local edits, so automatic updates are paused")])

    for i, c in enumerate(coins()):
        print(f"\n{config.COINS[c]['name']}")
        folder = proof.coin_dir(c)
        s = fetch_state(config.PORT + i)
        if s is None:
            say([("bad", f"The bot isn't answering on port {config.PORT + i}")])
        elif s.get("coin") != c:
            say([("warn", f"Port {config.PORT + i} is running {s.get('coin')}, expected {c}")])
        else:
            if s.get("mode") == "SIM":
                say([("warn", "Running on FAKE data (sim mode)")])
            say(check_state(s))
        model = folder / "blend.json"
        say([("ok", f"Model trained {ago(now - model.stat().st_mtime)} ago") if model.exists()
             else ("warn", "No trained model, so Early blend can't make calls (s33k blend)")])
        path = folder / "s33k3r.db"
        if not path.exists():
            say([("warn", "No database yet")])
            continue
        try:
            db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
            say(check_db(db, now))
            db.close()
        except sqlite3.Error as e:
            say([("bad", f"Can't read the database: {scrub(e)}")])

    d = proof.build("early_blend", coins(), own_coin="")
    cents = lambda v: "–" if v is None else f"{v * 100:+.1f}¢"  # noqa: E731
    print(f"\nProof: {d['verdict']['label']} · {d['n']} grade-A calls · {cents(d['avg'])} per contract"
          f" · 95% range {cents(d['lo'])} to {cents(d['hi'])}")
    size = sum(f.stat().st_size for f in (config.ROOT / "data").rglob("*") if f.is_file()) if (config.ROOT / "data").exists() else 0
    free = shutil.disk_usage(config.ROOT).free
    say([("ok" if free > 5e9 else "warn", f"Disk: data uses {size / 1e9:.1f} GB, {free / 1e9:.0f} GB free")])
    print("\n" + {"ok": "All good.", "warn": "Running, but look at the lines marked LOOK.", "bad": "Something is broken: see the lines marked BAD."}[worst])
    return 0 if worst == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
