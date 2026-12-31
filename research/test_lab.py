import sqlite3
import unittest
from research.lab import score,validate
P = dict(id=1,minutes=5,threshold=60,spread=4)


class Lab(unittest.TestCase):
    def test_plan(self):
        self.assertEqual(validate(P),P)
        for x in (1,13,False,"2"):
            with self.assertRaises(ValueError):
                validate(dict(P,minutes=x))

    def test_replay(self):
        db = sqlite3.connect(":memory:")
        db.executescript("""
        CREATE TABLE hist_windows(ticker,close_ts,result);
        CREATE TABLE hist_quotes(ticker,secs_left,yes_bid,yes_ask);
        INSERT INTO hist_windows VALUES ('KXBTC15M-A',0,'yes'),('KXBTC15M-B',900,'no');
        INSERT INTO hist_quotes VALUES ('KXBTC15M-A',300,.59,.61),
        ('KXBTC15M-A',240,.68,.70),('KXBTC15M-B',300,.30,.32);
        """)
        r = score(db,P,0,900)
        self.assertEqual(r["settled"],1)
        self.assertEqual(r["follow"]["net_cents"],27)
        self.assertEqual(r["fade"]["stress_cents"],-37)
        self.assertEqual(score(db,P,900,1800)["paired"],0)
        self.assertEqual(score(db,dict(P,spread=1),0,900)["signals"],0)
        db.execute("INSERT INTO hist_quotes VALUES ('KXBTC15M-B',240,.30,.32)")
        self.assertEqual(score(db,P,900,1800)["follow"]["net_cents"],27)

    def test_handoff(self):
        import base64, json, tempfile, os
        from pathlib import Path
        from unittest.mock import patch
        from research import lab
        sent = []
        def fake(*args,**kw):
            if args[0]=="claude":
                if args[1]=="auth":
                    return '{"authMethod":"claude.ai"}'
                self.assertNotIn("exploratory7",kw["data"])
                return "follow"
            if "PUT" in args:
                self.assertIn("branch=research/btc15-lab",args)
                sent.append(json.loads(base64.b64decode(args[-1][8:])))
                return ""
            return json.dumps(P)
        with tempfile.TemporaryDirectory() as t, patch.object(lab,"ROOT",Path(t)), patch.dict(os.environ), patch.object(lab,"run",fake), patch.object(lab.subprocess,"run"):
            db=sqlite3.connect(Path(t)/"history.db")
            db.executescript("""
            CREATE TABLE hist_windows(ticker,close_ts,result);
            CREATE TABLE hist_quotes(ticker,secs_left,yes_bid,yes_ask);
            """)
            for i in range(40):
                name="KXBTC15M-"+str(i)
                db.execute("INSERT INTO hist_windows VALUES (?,unixepoch('now','start of day')-?,'yes')",(name,(10 if i<35 else 2)*86400+i*900))
                db.execute("INSERT INTO hist_quotes VALUES (?,300,.60,.61)",(name,))
                db.execute("INSERT INTO hist_quotes VALUES (?,240,.60,.61)",(name,))
            db.commit()
            db.close()
            lab.main()
            self.assertEqual(sent[0]["claude"],"follow")
            self.assertEqual(sent[0]["exploratory7"]["paired"],5)
            with patch.object(lab,"run",side_effect=FileNotFoundError):
                self.assertEqual(lab.vote(P,{"paired":40}),"unavailable")
