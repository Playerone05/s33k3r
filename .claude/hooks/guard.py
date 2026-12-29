#!/usr/bin/env python3
"""Checks every command and file edit before Claude Code runs it, helpers included.

  deny = never (keys, orders, deleting data, putting code on main)
  ask  = stops until Quincy says yes (trading rules, Proof, model, settings, the running bot)
  nothing printed = Claude Code's normal permission flow decides

This catches mistakes. It reads text, so it is not a wall against a determined program: the wall is GitHub's
lock on main, which keeps code off the laptop until Quincy presses Merge. If this script breaks, it blocks.
"""
import fnmatch
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SECRET = re.compile(r"\.env(?!\.example)(?![\w-])|\.kalshi\b|\.pem\b|\$\{?KALSHI_|\bprintenv\b|/proc/\S*environ"
                    r"|(?:^|[;&|(]\s*)(?:env|export|set)\s*(?:$|[;&|])")
ORDERS = re.compile(r"portfolio/(?:events/)?orders|create_order|batch_?cancel|/orders\b", re.I)
DATA = r"(?:\bdata/|\bdata\b(?=\s*(?:$|[;&|]))|\.db\b)"
WIPE = re.compile(rf"\b(?:rm|mv|shred|truncate|unlink|dd|rmdir)\b[^;&|]*{DATA}|{DATA}[^;&|]*-delete\b"
                  r"|\bgit\b[^;&|]*\bclean\b|\b(?:drop\s+table|delete\s+from)\b|(?<!>)>\s*\S*\.db\b|\bgit\b[^;&|]*\s--output\b", re.I)
GH_NEVER = re.compile(r"\bgh\b[^;&|]*\b(?:pr\s+merge|repo\s+(?:edit|delete)|secret|ruleset|auth\s+token)\b")
LIVE = re.compile(r"\bsystemctl\b[^;&|]*\b(?:start|stop|restart|enable|disable|kill|mask|daemon-reload)\b"
                  r"|\bs33k\s+(?:start|stop|restart|update|watch|install|blend)\b"
                  r"|\bdeploy/(?:install|update|setup)\.sh\b|\bs33k3r\.(?:retrain|blend)\b|\bcrontab\b|\bgh\s+api\b|\bsudo\b")
# the watcher only looks: these commands and nothing else, one at a time
WATCHER = re.compile(r"(?:\S*/)?s33k (?:doctor|status|proof)"
                     r"|git (?:status|fetch(?: origin)?|log(?: [\w./=%-]+)*)(?: --?[\w=-]+)*"
                     r"|journalctl --user -u s33k3r(?:-[\w-]+)?(?:\.service)? --since [\"']?[\w :-]+[\"']? --no-pager")


def protected() -> list[str]:
    lines = (ROOT / ".claude/protected.txt").read_text().splitlines()
    return [x.strip() for x in lines if x.strip() and not x.startswith("#")]


def git(cwd: str, *args: str) -> str:
    return subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=10).stdout.strip()


def check_push(cmd: str, cwd: str) -> tuple[str, str] | None:
    for part in re.split(r"&&|\|\||[;|\n]", cmd):
        m = re.search(r"\bgit\b(.*?)\bpush\b(.*)", part)
        if not m or "commit" in m.group(1):
            continue
        words = m.group(2).split()
        flags, rest = [w for w in words if w.startswith("-")], [w for w in words if not w.startswith("-")]
        if any(f.startswith(("--force", "--mirror", "--all", "--delete", "--prune")) or re.fullmatch(r"-\w*[fd]\w*", f) for f in flags):
            return "deny", "No force-pushing or deleting branches."
        refs = rest[1:] or [git(cwd, "branch", "--show-current") or "HEAD"]
        for ref in refs:
            target = ref.lstrip("+").split(":")[-1].removeprefix("refs/heads/").strip("'\"")
            if ref.startswith(("+", ":")) or not target.startswith("team/"):
                return "deny", "Helpers only push branches named team/<short-name>. Main goes live, so it changes by pull request."
    return None


def check_command(cmd: str, cwd: str, agent: str) -> tuple[str, str] | None:
    if SECRET.search(cmd):
        return "deny", "This could show the Kalshi key or .env. Never open those, whatever the reason."
    if ORDERS.search(cmd):
        return "deny", "s33k3r never places orders."
    if WIPE.search(cmd):
        return "deny", "This could delete or overwrite recorded data, which can't be downloaded again."
    if GH_NEVER.search(cmd):
        return "deny", "Only Quincy merges and changes the repository's settings."
    if agent == "watcher" and not WATCHER.fullmatch(cmd.strip()):
        return "deny", "The watcher only runs: s33k doctor, s33k status, s33k proof, git status/fetch/log, journalctl for s33k3r."
    bad = check_push(cmd, cwd)
    if bad:
        return bad
    if LIVE.search(cmd):
        return "ask", "This changes the running bot, the trained model or the system. Quincy decides."
    return None


def check_edit(path: str, cwd: str, agent: str) -> tuple[str, str] | None:
    p = Path(path)
    p = (p if p.is_absolute() else Path(cwd) / p).resolve()
    if SECRET.search(str(p)):
        return "deny", "Never touch the Kalshi key or .env."
    if agent == "watcher":
        return "deny", "The watcher only looks. It never changes files."
    trees = ROOT / ".claude" / "worktrees"
    if p.is_relative_to(trees):
        rel = Path(*p.relative_to(trees).parts[1:])                 # inside a helper's own copy
    elif p.is_relative_to(ROOT):
        rel = p.relative_to(ROOT)
        if agent:
            return "deny", "That's the live bot's folder. Work in your own copy (worktree) instead."
    else:
        folder = p.parent
        while not folder.exists():
            folder = folder.parent
        top = git(str(folder), "rev-parse", "--show-toplevel")
        if not top or not p.is_relative_to(top):
            return None
        rel = p.relative_to(top)
    if rel.suffix == ".db" or (rel.parts[:1] == ("data",) and rel.as_posix() != "data/blend.json"):
        return "deny", "Recorded data is never edited by hand."
    if any(fnmatch.fnmatch(rel.as_posix(), pat) for pat in protected()):
        return "ask", f"MAJOR change: {rel} affects trading rules, the Proof record, the model or safety settings."
    return None


def main() -> None:
    e = json.load(sys.stdin)
    tool, inp, cwd = e["tool_name"], e["tool_input"], e.get("cwd") or str(ROOT)
    agent = (e.get("agent_type") or "").lower()
    if tool in ("Bash", "Monitor"):
        out = check_command(inp.get("command") or "", cwd, agent)
    elif tool in ("Edit", "Write", "NotebookEdit"):
        out = check_edit(inp.get("file_path") or inp.get("notebook_path") or "", cwd, agent)
    else:                                                           # Read, Grep, Glob: where they look
        keys = ("file_path", "path", "glob") + (("pattern",) if tool == "Glob" else ())
        where = " ".join(str(inp.get(k) or "") for k in keys)
        out = ("deny", "Never open the Kalshi key or .env.") if SECRET.search(where) else None
    if out:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": out[0],
                                                 "permissionDecisionReason": out[1]}}))


if __name__ == "__main__":
    try:
        main()
    except Exception as err:  # noqa: BLE001
        print(f"Safety check failed, so this was blocked: {type(err).__name__}: {err}", file=sys.stderr)
        sys.exit(2)
