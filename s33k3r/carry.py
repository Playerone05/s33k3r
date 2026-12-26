"""Carry the downloaded history from one computer to another (laptop -> server).

    python -m s33k3r.carry export history.db      # on the laptop: only public market history goes in the file
    python -m s33k3r.carry import history.db      # on the server: adds what's missing, never overwrites or deletes

The live recordings, calls and account data are NOT in the file. Safe while the bot is running.
"""
from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

from . import config, history

TABLES = ("hist_windows", "hist_quotes", "btc_1m")
CHUNK = 20_000       # small steps, so the live bot is never kept waiting


def _copy(src: sqlite3.Connection, dst: sqlite3.Connection) -> dict:
    added = {}
    for t in TABLES:
        cols = [r[1] for r in dst.execute(f"PRAGMA table_info({t})")]
        names, marks = ",".join(cols), ",".join("?" * len(cols))
        before, last = dst.total_changes, 0
        while True:
            rows = src.execute(f"SELECT rowid, {names} FROM {t} WHERE rowid > ? ORDER BY rowid LIMIT ?", [last, CHUNK]).fetchall()
            if not rows:
                break
            last = rows[-1][0]
            dst.executemany(f"INSERT OR IGNORE INTO {t} ({names}) VALUES ({marks})", [tuple(r)[1:] for r in rows])
            dst.commit()
        added[t] = dst.total_changes - before
    # a round already known here but without prices can use the prices that just arrived
    dst.execute("UPDATE hist_windows SET quotes_done=1 WHERE quotes_done=0 AND ticker IN (SELECT ticker FROM hist_quotes)")
    dst.commit()
    return added


def export(out: Path) -> dict:
    if out.exists():
        raise SystemExit(f"{out} already exists. Delete it or pick another name.")
    src = history.connect()
    dst = history.connect(out)
    dst.execute("PRAGMA journal_mode=DELETE")        # one plain file, easy to copy
    added = _copy(src, dst)
    dst.close(); src.close()
    return added


def bring_in(path: Path) -> dict:
    if not path.exists():
        raise SystemExit(f"{path} isn't there.")
    src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    dst = history.connect()
    added = _copy(src, dst)
    dst.close(); src.close()
    return added


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("export", "import"))
    ap.add_argument("file", type=Path)
    ap.add_argument("--coin", default=config.COIN, choices=list(config.COINS))
    a = ap.parse_args()
    config.use_coin(a.coin)
    n = export(a.file) if a.what == "export" else bring_in(a.file)
    print(f"{a.coin.upper()} {a.what}: {n['hist_windows']:,} rounds, {n['hist_quotes']:,} Kalshi prices, {n['btc_1m']:,} price minutes")


if __name__ == "__main__":
    main()
