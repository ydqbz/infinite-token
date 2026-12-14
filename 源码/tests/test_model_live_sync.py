import datetime as dt
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import adapters
import pricing
from ledger import Ledger, ZONE
from live_usage import LiveUsage


class ModelLedgerSyncTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = self.root / "antigravity/brain/session/.system_generated/logs/transcript_full.jsonl"
        self.log.parent.mkdir(parents=True)
        self.log.touch()
        self.app = Ledger(self.root / "ledger")
        self.now = dt.datetime.now(ZONE)
        self.today = self.now.date().isoformat()

    def record(self, **counts):
        item = dict(type="PLANNER_RESPONSE", response_id="qa", model_id="models/gemini-9-qa",
                    created_at=self.now.isoformat(), **counts)
        self.log.write_text(json.dumps(item)+"\n", encoding="utf8")

    def scan(self):
        with patch("adapters.discover",return_value={"Antigravity":[self.log]}), \
                patch("extra_sources.discover",return_value={}), \
                patch.object(self.app, "_index_session_summaries", return_value=0):
            self.app._scan()
        self.assertNotIn("扫描中断", self.app.status()["message"])

    def test_live_changes_reach_models_once_and_never_publish_paths(self):
        live = LiveUsage(self.root, roots={"Antigravity":[self.root/"antigravity"]},
                         clock=self.now.timestamp,on_usage=self.app.live_usage)
        live.sample()
        self.record(input_tokens=99,output_tokens=7)
        frame = live.sample()
        self.assertEqual(frame["points"][-1]["tokens"],106)
        self.assertNotIn(str(self.root),str(frame))
        self.assertTrue(self.app.new_model_check.is_set())
        self.assertTrue(self.app.flush_live())
        deadline=time.monotonic()+5
        while self.app.live_busy and time.monotonic()<deadline:
            time.sleep(.02)
        self.assertFalse(self.app.live_busy)
        self.assertFalse(self.app.flush_live())
        data=self.app.data(self.today,7)
        self.assertGreater(data["status"]["changeId"],0)
        self.assertEqual((data["models"][0]["company"],data["models"][0]["model"]),("Google","gemini-9-qa"))
        self.assertEqual(data["totals"]["tokens"],106)
        self.assertEqual(data["totals"]["pricedTokens"],0)
        self.scan()
        self.assertEqual(self.app.data(self.today,7)["totals"]["tokens"],106)

    def test_model_hint_is_shown_separately_and_cleared_when_measured(self):
        self.record()
        self.scan()
        data=self.app.data(self.today,7)
        self.assertEqual(data["unmeteredAntigravity"],["gemini-9-qa"])
        self.assertFalse(data["models"])
        self.assertTrue(self.app.new_model_check.is_set())
        self.record(input_tokens=888,output_tokens=1)
        self.scan()
        self.assertEqual(self.app.data(self.today,7)["unmeteredAntigravity"],[])

    def test_antigravity_thinking_levels_only_for_documented_model(self):
        for base in ("gemini-4-hydrogen", "gemini-4-argon", "gemini-4-carbon", "gemini-4-neon", "gemini-3.6-flash"):
            for level in ("low", "medium", "high", "xhigh", "extra"):
                label = base + "-" + level
                self.assertEqual(adapters.antigravity_model_id(label), base)
                self.assertEqual(pricing.canonical_model(label), label)
        self.assertEqual(adapters.antigravity_model_id("Gemini 4 Hydrogen (XHigh)"), "gemini-4-hydrogen")
        self.assertEqual(adapters.antigravity_model_id("Claude Sonnet 4.6 (Thinking)"), "claude-sonnet-4-6")
        base = "gemini-4-hydrogen"
        for label in (base + "-medium-preview", "gemini-99-demo-medium", base + "-lite"):
            self.assertEqual(adapters.antigravity_model_id(label), label)
        self.log.write_text(json.dumps(dict(type="PLANNER_RESPONSE", created_at=self.now.isoformat(),
            model_id=base+"-medium", input_tokens=32, output_tokens=2))+"\n", encoding="utf8")
        self.assertEqual(adapters.antigravity_models(self.log), {base})
        self.assertEqual(next(adapters.parse_file("Antigravity", self.log))["model"], base)

    def test_antigravity_incremental_import_preserves_unchanged_flow_revisions(self):
        self.record(input_tokens=40, output_tokens=10)
        self.scan()
        with self.app.db() as db:
            rev1 = db.execute("SELECT revision FROM flow_days WHERE day=?", (self.today,)).fetchone()[0]
        second = dict(type="PLANNER_RESPONSE", response_id="qb", model_id="gemini-4-argon-high",
                      created_at=self.now.isoformat(), input_tokens=20, output_tokens=5)
        self.log.write_text(self.log.read_text("utf8") + json.dumps(second) + "\n", encoding="utf8")
        self.scan()
        with self.app.db() as db:
            rev2 = db.execute("SELECT revision FROM flow_days WHERE day=?", (self.today,)).fetchone()[0]
        self.assertEqual(rev2 - rev1, 1)

    def test_requote_legacy_antigravity_without_source_file(self):
        base = "gemini-4-hydrogen"
        rate = dict(pricing._gemini_schema(base), checked=self.today, input=1.5,
                    cached=.075, output=7.5, threshold=None, long=None)
        self.app.rate_book = pricing.RateBook(self.app.directory, [rate])
        payload = json.dumps(dict(model=base+"-medium", input=32, cached=0, output=2,
                                  total=34, complete=True, single_request=True))
        with self.app.db() as db:
            for source in ("Antigravity", "Other"):
                db.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (source,"old",self.today,base+"-medium","p","s",34,"未知",None,payload))
            self.app._sync_rates(db)
            self.app._sync_rates(db)
            rows = db.execute("SELECT source,model,cost,payload FROM events ORDER BY source").fetchall()
            self.assertEqual(len(rows), 2)
            self.assertEqual((rows[0]["model"],rows[0]["payload"]), (base,payload))
            self.assertAlmostEqual(rows[0]["cost"], .000063)
            self.assertIsNone(rows[1]["cost"])
        receipt = self.app.receipt(self.today,model=base)["rows"][0]
        self.assertEqual(receipt["pricedTokens"], 34)
        self.assertAlmostEqual(sum(piece["cost"] for piece in receipt["items"]), .000063)

    def test_vendor_wakeup_is_coalesced(self):
        for name in ("gemini-9-qa","deepseek-v99-test","claude-sonnet-99","gpt-99-test"):
            self.app.notice_models([name])
            self.assertTrue(self.app.new_model_check.is_set())
            self.app.new_model_check.clear()
            self.app.notice_models([name])
            self.assertFalse(self.app.new_model_check.is_set())
        self.app.notice_models(["private label", "https://localhost", None])
        self.assertFalse(self.app.new_model_check.is_set())
