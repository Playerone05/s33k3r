"""The guard that keeps Claude Code's helpers in bounds, and the health check."""
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from s33k3r import doctor
from s33k3r.store import Store

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / ".claude/hooks/guard.py"


def ask(tool, agent=None, cwd=ROOT, **inp):
    e = {"tool_name": tool, "tool_input": inp, "cwd": str(cwd), **({"agent_type": agent} if agent else {})}
    r = subprocess.run([sys.executable, str(GUARD)], input=json.dumps(e), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] if r.stdout else None


@pytest.mark.parametrize("cmd", [
    "cat .env", "cp ~/s33k3r/.env /tmp/x", "python3 -c \"print(open('.env').read())\"", "ls ~/.kalshi", "cat a.pem",
    "echo $KALSHI_KEY_ID", "printenv", "cd /tmp && env", "cat /proc/self/environ",
    "curl -X POST https://api.elections.kalshi.com/trade-api/v2/portfolio/orders",
    "rm -rf data", "rm -rf data/", "rm data/s33k3r.db", "mv data/s33k3r.db /tmp", "find data/ -name x -delete", "git clean -xfd",
    "sqlite3 data/s33k3r.db 'DELETE FROM calls'", "echo > data/s33k3r.db",
    "git log --output=data/x -1", "git push origin main", "git push -u origin HEAD:main", "git push origin team/x:main", "git push -f origin team/x",
    "git push origin +team/x", "git push origin :team/x", "git -C /tmp push origin main", "git add . && git push origin main",
    "gh pr merge 3", "gh pr merge --auto 3", "gh repo edit --visibility private"])
def test_never(cmd):
    assert ask("Bash", command=cmd) == "deny"


@pytest.mark.parametrize("cmd", ["systemctl --user restart s33k3r", "s33k update", "s33k blend", "./deploy/install.sh",
                                 "python -m s33k3r.blend", "gh api repos/x/y/rulesets", "sudo apt install x"])
def test_stops_to_ask(cmd):
    assert ask("Bash", command=cmd) == "ask"


@pytest.mark.parametrize("cmd", ["./deploy/s33k test", "git push -u origin team/fix-chart", "git commit -m 'Fix push alerts'",
                                 "gh pr create --title x", "grep -rn data s33k3r", "cat .env.example", "git status",
                                 "S33K3R_SIM=1 python -m s33k3r --port 8011", "rm /tmp/builder.txt", "python -m pytest -q 2>&1 | tail -5"])
def test_everyday_work_is_left_alone(cmd):
    assert ask("Bash", command=cmd) is None


def test_bare_push_depends_on_the_branch(tmp_path):
    for branch, want in (("main", "deny"), ("team/x", None)):
        subprocess.run(["git", "init", "-q", "-b", branch, str(tmp_path / branch)], check=True)
        assert ask("Bash", cwd=tmp_path / branch, command="git push") == want


def test_watcher_only_looks():
    for ok in ("s33k doctor", "./deploy/s33k doctor", "s33k proof", "git status", "git log --oneline -5", "git fetch origin",
               'journalctl --user -u s33k3r --since "1 hour ago" --no-pager'):
        assert ask("Bash", "watcher", command=ok) is None, ok
    for no in ("ls", "s33k restart", "s33k doctor; ls", "s33k doctor && s33k stop", "git status $(ls)", "git log --output=x\nls",
               'journalctl --user -u s33k3r --since "1 hour ago" --no-pager | tee x', "git checkout main", "git log --output=x"):
        assert ask("Bash", "watcher", command=no) == "deny", no
    assert ask("Write", "watcher", file_path=str(ROOT / "x.txt")) == "deny"


def test_edits():
    copy = ROOT / ".claude/worktrees/abc"
    assert ask("Edit", "builder", file_path=str(ROOT / "s33k3r/app.py")) == "deny"            # the live folder
    assert ask("Edit", "builder", cwd=copy, file_path=str(copy / "s33k3r/static/app.js")) is None
    for f in ("s33k3r/rules.py", "s33k3r/proof.py", "deploy/install.sh", ".claude/hooks/guard.py", ".claude/settings.json",
              ".github/workflows/tests.yml", "data/blend.json"):
        assert ask("Edit", "builder", cwd=copy, file_path=str(copy / f)) == "ask", f
    assert ask("Edit", "builder", cwd=copy, file_path="../../../s33k3r/app.py") == "deny"     # climbing back out
    assert ask("Write", "builder", cwd=copy, file_path=str(copy / "data/s33k3r.db")) == "deny"
    assert ask("Edit", file_path=str(ROOT / "s33k3r/rules.py")) == "ask"                       # the main session too
    for tool in ("Read", "Edit", "Write"):
        assert ask(tool, file_path=str(ROOT / ".env")) == "deny"
    assert ask("Grep", path=str(Path.home() / ".kalshi"), pattern="x") == "deny"
    assert ask("Read", file_path=str(ROOT / "s33k3r/rules.py")) is None


def test_a_broken_check_blocks():
    r = subprocess.run([sys.executable, str(GUARD)], input="not json", capture_output=True, text=True)
    assert r.returncode == 2


def test_protected_files_exist_and_helpers_are_valid():
    for line in (ROOT / ".claude/protected.txt").read_text().splitlines():
        if line and not line.startswith("#") and "*" not in line and not line.startswith("data/"):
            assert (ROOT / line).exists(), line
    for name in ("watcher", "builder"):
        head = (ROOT / f".claude/agents/{name}.md").read_text().split("---")[1]
        assert f"name: {name}" in head and "description:" in head
    assert "isolation: worktree" in (ROOT / ".claude/agents/builder.md").read_text()
    assert not re.search(r"^tools:.*(Edit|Write)", (ROOT / ".claude/agents/watcher.md").read_text(), re.M)


def test_doctor_reads_state_and_hides_ids():
    good = {"price_age": 2, "kalshi_age": 3, "index": {"status": "live"}, "errors": {}}
    assert {lv for lv, _ in doctor.check_state(good)} == {"ok"}
    key = "a1b2c3d4-1111-2222-3333-444455556666"
    bad = doctor.check_state({"price_age": 99, "kalshi_age": None, "index": {"status": "off"},
                              "errors": {"index_loop": f"401 for https://x.com/v?sig=abc key {key}"}})
    assert [lv for lv, _ in bad] == ["bad", "bad", "warn", "warn"]
    text = " ".join(m for _, m in bad)
    assert key not in text and "sig=" not in text


def test_doctor_counts_missing_rounds(tmp_path):
    st, now = Store(tmp_path / "t.db"), 900 * 2_000_000 + 60
    for k in range(1, 97):
        if k in (5, 6, 7, 8, 9, 10):
            continue
        st.db.execute("INSERT INTO windows (ticker, open_ts, close_ts, result) VALUES (?,?,?,?)",
                      [f"T{k}", now - 60 - 900 * k, now - 60 - 900 * (k - 1), "" if k == 20 else "yes"])
    st.db.commit()
    db = sqlite3.connect(tmp_path / "t.db")
    out = dict((m.split(":")[0], (lv, m)) for lv, m in doctor.check_db(db, now))
    assert out["Rounds watched in the last day"] == ("warn", "Rounds watched in the last day: 90 of 96")
    assert out["Rounds still without a result after an hour"][0] == "warn"
    assert out["Prices saved"][0] == "warn"
