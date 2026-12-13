"""Both pivots must describe the exact same events, including pending charges."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flow import ProjectFlow
from ledger import Ledger


class ModelFlowTests(unittest.TestCase):
    day = "2026-12-13"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = Ledger(Path(tmp.name))
        self.flow = ProjectFlow(self.ledger)

    def record(self, uid, source, project, tokens, cost, *, model="model-a",
               day=None, company="vendor-a", alias=None):
        payload = dict(total=tokens, model=alias or model, output=tokens, complete=True)
        with self.ledger.db() as db:
            db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (source,uid,day or self.day,model,project,"session",tokens,company,cost,json.dumps(payload)))
            db.execute("UPDATE meta SET v=v+1 WHERE k='revision'")

    def test_one_model_rolls_up_multiple_projects_and_tools(self):
        self.record("1","CLI","A",60,.6,alias="model-a-medium")
        self.record("2","App","A",10,.1)
        self.record("3","CLI","B",20,None,day="2026-12-12")
        self.record("4","App","B",5,None,model="model-b")
        self.record("5","SDK","A",1,0,company="vendor-b")
        self.record("6","CLI","C",500,None,day="2026-12-11")

        def quote(event,day):
            self.assertEqual(event["model"],"model-a")
            cost=0 if event["total"]==1 else event["total"]/100
            return dict(cost=cost,items=[dict(label="输出（含推理）",tokens=event["total"],cost=cost)])

        with patch("pricing.quote_row",side_effect=quote) as quotes:
            data = self.flow.read(self.day,2)
            self.assertEqual(quotes.call_count,3)
            self.assertIs(data,self.flow.read(self.day,2))
            self.assertEqual(quotes.call_count,3)
        self.assertEqual([(m["model"],m["company"]) for m in data["models"]],
                         [("model-a","vendor-a"),("model-b","vendor-a"),("model-a","vendor-b")])
        self.assertEqual(data["totals"]["tokens"],96)
        self.assertEqual(data["totals"]["pricedTokens"],71)
        self.assertAlmostEqual(data["totals"]["cost"],.70)
        for pivot in ("models","projects"):
            for field in ("tokens","pricedTokens","events","cost"):
                self.assertAlmostEqual(sum(group[field] for group in data[pivot]),data["totals"][field])
        main, pending, free = data["models"]
        self.assertEqual([(p["project"],p["tokens"]) for p in main["projects"]],[("A",70),("B",20)])
        self.assertEqual([(s["source"],s["tokens"]) for s in main["sources"]],[("CLI",80),("App",10)])
        for groups in ("projects","sources","items"):
            for field in ("tokens","pricedTokens","cost"):
                self.assertAlmostEqual(sum(row[field] for row in main[groups]),main[field])
        self.assertEqual(pending["pricedTokens"],0)
        self.assertEqual(free["pricedTokens"],1)
        self.assertEqual(free["cost"],0)
        self.assertEqual(data["projects"][0]["models"][0]["tokens"],70)

    def test_snapshot_unlocks_and_only_changed_days_are_requoted(self):
        self.record("1", "App", "A", 10, .1, day="2026-12-12")
        def quote(event, rate):
            self.assertFalse(self.ledger.price_lock.locked())
            return dict(cost=event["total"]/100)
        with patch("pricing.quote_row", side_effect=quote) as spy:
            old = self.flow.read("2026-12-12", 7)
            self.record("2", "App", "B", 20, .2)
            self.assertIs(self.flow.read("2026-12-12", 7), old)
            self.assertEqual(self.flow.read(self.day, 7)["totals"]["tokens"], 30)
            self.assertEqual(spy.call_count, 2)
            with self.ledger.db() as db:
                db.execute("UPDATE events SET day=?,project='C' WHERE uid='1'", (self.day,))
            self.assertFalse(self.flow.read("2026-12-12", 7)["projects"])
            self.assertEqual(len(self.flow.read(self.day, 1)["projects"]), 2)
            with self.ledger.db() as db:
                db.execute("DELETE FROM events WHERE uid='2'")
            self.assertEqual(self.flow.read(self.day, 7)["totals"]["tokens"], 10)

    def test_refresh_replaces_cached_range_and_keeps_empty_period(self):
        first = self.flow.read(self.day,1)
        self.assertEqual(first["models"],[])
        self.record("1","App","未归属项目",8,None)
        fresh = self.flow.read(self.day,1)
        self.assertEqual(fresh["models"][0]["projects"][0]["project"],"未归属项目")
        self.assertEqual(self.flow.read("2026-12-12",1)["models"],[])
        with self.ledger.db() as db:
            db.execute("UPDATE events SET project='B'")
            db.execute("UPDATE meta SET v=v+1 WHERE k='revision'")
        moved=self.flow.read(self.day,1)
        self.assertEqual(moved["models"][0]["projects"][0]["project"],"B")
        self.assertEqual(moved["totals"],fresh["totals"])
