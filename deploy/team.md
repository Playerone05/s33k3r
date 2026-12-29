# Your helpers: Watcher and Builder

Two Claude Code helpers that work on the bot from your laptop.

- **Watcher** checks the running bot and reports. It can't change anything.
- **Builder** fixes or improves the code in its own copy, tests it, and opens a pull request.

Nothing the Builder makes reaches the running bot until **you press Merge** on GitHub. After that, the laptop
picks it up within the hour (or run `s33k update`).

A third helper, the **Reviewer**, tries to break each change. The to-do list is `deploy/backlog.md`, and
`deploy/morning-run.md` says how one daily run works.

## Set up once

1. **Lock main on GitHub first.** In the repo: Settings → Rules → Rulesets → New ruleset → New branch ruleset.
   - Name it `lock main` and set Enforcement status to **Active**.
   - Target branches → Add target → **Include default branch**.
   - Turn on **Require a pull request before merging**. Leave required approvals at **0**: GitHub doesn't let you
     approve your own pull requests, so 1 would lock you out.
   - Turn on **Require status checks to pass** and add `tests` (it shows up after the first pull request has run).
   - Keep **Block force pushes** and **Restrict deletions** on. Leave the bypass list empty. Create.
2. **Install the tools** in a terminal:
   ```
   curl -fsSL https://claude.ai/install.sh | bash
   sudo apt install gh && gh auth login
   ```
3. **Get this version and start:**
   ```
   s33k update
   s33k doctor
   cd ~/s33k3r && claude
   ```
   Sign in, and choose to trust the folder when it asks. Type `/agents` to see both helpers.

## Use them

- `Use the watcher to check the bot`
- `Use the builder to fix <the problem>`
- `Use the watcher. If something is broken, tell me what the builder should fix, then wait for me.`
- From your phone: type `/remote-control` in that session. The laptop has to stay on.

## When it stops and asks you

| It just does it | It stops and asks | It never does it |
|---|---|---|
| Health checks, reading code, tests | Trading rules, grades, Proof, the model | Open your Kalshi key or `.env` |
| Dashboard and bug fixes in its own copy | Safety settings, deploy scripts | Place an order |
| Opening a pull request | Restarting the bot, retraining, `sudo` | Merge, or push to main |
| | Anything else it hasn't been cleared for | Delete recorded data |

The "asks" list of files is `.claude/protected.txt`. GitHub also labels each pull request's check
**MAJOR change** or **Normal change** on its summary page.

Be careful with "Yes, and don't ask again". For anything you're not sure about, pick plain "Yes" or "No".

**How strong is this?** The guard reads commands and catches mistakes, but it isn't a perfect wall. The GitHub lock is
the strong part, so do step 1 before you start the Builder.
