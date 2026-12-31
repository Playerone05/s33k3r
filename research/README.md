# BTC 15-minute research

This branch stays separate from main. Only aggregate simulations from public data, a categorical Claude vote and numeric plans belong here. Never commit databases, account data, logs or prompts.

## Local setup on Ubuntu

Use your existing ~/s33k3r virtual environment, authenticated GitHub CLI with repository write access and current Claude Code signed in via claude.ai. Turn off paid extra usage first. Only install from a reviewed commit. Extract s33k3r and research from that commit with git archive to a fresh ~/.local/share/s33k3r-btc15, then run bash research/install.sh there. No sudo. This installs a user timer and starts one run. The laptop must be awake with the user session active. Missed timer runs catch up when the timer starts. Use systemctl --user list-timers s33k3r-lab.timer and journalctl --user -u s33k3r-lab.service -n 30 to check it. Stop with systemctl --user disable --now s33k3r-lab.timer and systemctl --user stop s33k3r-lab.service. The ChatGPT schedule is separate.

## Daily protocol

At 04:15 America/Chicago the local runner reads only the numeric plan from this branch. Code stays pinned. It downloads public history into its own database and calls Claude with tool access disabled on aggregate training scores only. An unavailable vote does not prevent reporting. The fixed simulator publishes one JSON per UTC day. A cached report is reused on same-day retry. At 08:00 Central ChatGPT reviews results and can revise the next numeric plan. Run python3 -m unittest research.test_lab from the extracted root for synthetic tests.

Initial hypothesis tests whether following a favorite with at least 60% YES or NO midpoint and at most 4 cents spread five minutes before settlement beats fading it. Both use a hypothetical one-contract purchase at the next minute's ask through settlement. Each side pays an assumed general taker fee rounded up to cents plus 1 cent friction, or 3 cents under stress. Verify series fees before interpreting. Net and drawdown are in cents. Missing quote pairs are skipped. Check settled, quoted, signals and paired counts for bias.

Train on 21 full UTC days then inspect the following 7. Repeated windows overlap. Both directions are reported, so this is exploratory. Candle quotes do not establish fills, depth or latency. Require fresh forward data and an execution audit before considering any strategy. No promotion, deployment or order submission.
