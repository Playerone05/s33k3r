# The morning run (planner → builder → tester → reviewer)

1. Planner: read `deploy/backlog.md` and the open pull requests. Take the first unchecked task that has no open
   pull request. If three helper pull requests are already waiting, or the task needs Quincy's decision, stop and say so.
2. Builder: follow `.claude/agents/builder.md`, on a branch `team/<short-name>` from main. Tick the task in the same change.
3. Tester: run `python -m pytest -q`. Everything must pass.
4. Reviewer: a separate helper follows `.claude/agents/reviewer.md`. Fix what it finds, or report it.
5. Open a pull request. Never merge. End with a short plain-English summary: what changed, what wasn't tested,
   MAJOR yes/no, and the link.

One task per run. Never trade, touch keys, or change trading rules or payment code without Quincy's yes.
