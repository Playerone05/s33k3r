"""Public KXBTC15M research. Plan fields are integers. Increase id for each new test.
minutes = 2..12 left, threshold = 51..90 cents, spread = 1..10 cents.
Compare following the favorite vs fading it. No order endpoint.
"""
import base64
import datetime as dt
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
API = "repos/Playerone05/s33k3r/contents/research/"
BRANCH = "research/btc15-lab"
DAY = 86400


def run(*args, data=None, timeout=90):
    return subprocess.run(args, input=data, capture_output=True, text=True,
                          check=True, timeout=timeout, cwd=ROOT).stdout.strip()


def validate(p):
    limits = dict(id=(1, 99999999), minutes=(2, 12), threshold=(51, 90), spread=(1, 10))
    if type(p) != dict or p.keys() != limits.keys() or any(
            type(p[k]) != int or not lo <= p[k] <= hi for k, (lo, hi) in limits.items()):
        raise ValueError("Invalid plan")
    return p


def score(db, plan, start, end):
    left = plan["minutes"] * 60
    rows = db.execute("""SELECT w.result,a.yes_bid,a.yes_ask,b.yes_bid,b.yes_ask
      FROM hist_windows w LEFT JOIN hist_quotes a ON a.ticker=w.ticker AND a.secs_left=?
      LEFT JOIN hist_quotes b ON b.ticker=w.ticker AND b.secs_left=?
      WHERE w.close_ts>=? AND w.close_ts<? AND w.result IN ('yes','no')
      AND w.ticker LIKE 'KXBTC15M-%' ORDER BY w.close_ts""", (left,left-60,start,end))
    out = dict(expected=(end-start)//900, settled=0, quoted=0, signals=0, paired=0)
    series = {"follow": [], "fade": []}
    for result,bid,ask,b2,a2 in rows:
        out["settled"] += 1
        if not (bid and ask and 0 < bid <= ask < 1):
            continue
        out["quoted"] += 1
        mid = (bid+ask)*50
        if (ask-bid)*100 > plan["spread"]+1e-8 or max(mid,100-mid)+1e-8 < plan["threshold"]:
            continue
        out["signals"] += 1
        if not (b2 and a2 and 0 < b2 <= a2 < 1):
            continue
        out["paired"] += 1
        for key,yes in (("follow",mid>50),("fade",mid<50)):
            # Next minute ask, rounded against buyer. One contract to settlement.
            import math
            c = math.ceil(100*(a2 if yes else 1-b2)-1e-8)
            fee = (7*c*(100-c)+9999)//10000
            series[key].append(100*int(yes == (result=="yes"))-c-fee)
    for key,values in series.items():
        net = peak = dd = 0
        for v in values:
            net += v-1
            peak = max(net,peak)
            dd = max(dd,peak-net)
        out[key] = dict(net_cents=net, stress_cents=net-2*len(values), drawdown_cents=dd)
    return out


def vote(plan, train):
    if train["paired"] < 30:
        return "insufficient"
    try:
        if json.loads(run("claude","auth","status"))["authMethod"] != "claude.ai":
            return "subscription_required"
        prompt = ("Choose one hypothesis for exploratory BTC 15m testing from training only. "
                  "Follow buys favorite, fade buys opposite. Next minute asks, one contract, "
                  "fees plus 1 cent cost, stress 3 cents. Reject weak evidence. "
                  "Reply with exactly follow, fade or reject. "+json.dumps([plan,train]))
        v = run("claude","--safe-mode","-p","--tools","","--disallowedTools","mcp__*",
                "--strict-mcp-config","--mcp-config",'{"mcpServers":{}}',
                "--no-session-persistence","--max-turns","1",data=prompt,timeout=180).lower()
        return v if v in ("follow","fade","reject") else "invalid_reply"
    except (OSError,ValueError,KeyError,subprocess.SubprocessError):
        return "unavailable"


def main():
    os.umask(0o077)
    day = dt.datetime.now(dt.timezone.utc).date()
    end = (day-dt.date(1970,1,1)).days*DAY
    path = ROOT / (str(day)+".json")
    endpoint = API+"results/"+path.name
    if not path.exists():
        p = validate(json.loads(run("gh","api",API+"plan.json?ref="+BRANCH,
                                    "-H","Accept: application/vnd.github.raw+json")))
        os.environ["S33K3R_DB"] = str(ROOT/"history.db")
        subprocess.run([sys.executable,"-m","s33k3r.history","--coin","btc","--days","29"],
                       check=True,cwd=ROOT,timeout=2700)
        with sqlite3.connect((ROOT/"history.db").as_uri()+"?mode=ro",uri=True) as db:
            train = score(db,p,end-28*DAY,end-7*DAY)
            pick = vote(p,train)
            test = score(db,p,end-7*DAY,end)
        if not train["quoted"] or not test["quoted"]:
            raise RuntimeError("Missing quote coverage")
        result = dict(utc_end_exclusive=str(day),plan=p,train21=train,claude=pick,
                      exploratory7=test,method="minute-proxy-v1")
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(result,indent=2)+"\n")
        temp.replace(path)
    raw = path.read_bytes()
    try:
        run("gh","api",endpoint,"-X","PUT","-f","branch="+BRANCH,"-f",
            "message=Record public BTC simulation "+str(day),"-f",
            "content="+base64.b64encode(raw).decode())
    except subprocess.CalledProcessError:
        if run("gh","api",endpoint+"?ref="+BRANCH,"-H","Accept: application/vnd.github.raw+json") != raw.decode().strip():
            raise RuntimeError("Publication conflict")
    print("Published",path.name,"Claude vote",json.loads(raw)["claude"])


if __name__ == "__main__":
    main()
