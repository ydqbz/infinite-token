import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import adapters
import pricing
from ledger import Ledger, ZONE


def context(turn):
    return dict(type="turn_context", payload=dict(turn_id=turn, model="gpt-6.2-astra"))


def usage(n):
    return dict(input_tokens=n-1000, output_tokens=1000, total_tokens=n, cached_input_tokens=0)


def summary(stamp, n=23000):
    return dict(type="event_msg", timestamp=stamp, payload=dict(
        type="token_count", info=dict(last_token_usage=usage(n), total_token_usage=usage(n))))


def measured(stamp, key="first", turn="turn", n=23000):
    return dict(type="token_usage_record", timestamp=stamp, payload=dict(
        thread_id="owner", turn_id=turn, response_id=key, model="gpt-6.2-astra", usage=usage(n)))


class CodexReconciliationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = self.root / "usage.jsonl"
        self.app = Ledger(self.root)
        self.old = summary(pricing.SNAPSHOT+"T01:00:00Z")
        self.new = measured(pricing.SNAPSHOT+"T01:00:01Z")

    def write(self, *events, path=None):
        path = path or self.log
        records = [dict(type="session_meta",payload=dict(id="owner")), context("turn"), *events]
        path.write_text("".join(json.dumps(r)+"\n" for r in records), encoding="utf-8")
        return path

    def scan(self, *events, path=None):
        path = self.write(*events, path=path)
        stat = path.stat()
        self.app._import_file("Codex", path, stat, "1.0.1:"+str(stat.st_mtime_ns))

    def totals(self):
        with self.app.db() as db:
            return tuple(db.execute("SELECT COUNT(*), SUM(tokens), SUM(cost) FROM events").fetchone())

    def test_reverse_order_across_scans_matches_one_pass_and_stale_export(self):
        self.scan(self.old)
        before = self.totals()
        self.assertEqual(before[:2], (1,23000))
        self.assertGreater(before[2], 0)
        self.scan(self.old, self.new)
        self.assertEqual(self.totals(), before)
        self.app = Ledger(self.root)
        self.scan(self.old, path=self.root/"stale.jsonl")
        self.scan(self.old, self.new, self.new)
        self.assertEqual(self.totals(), before)
        with self.app.db() as db:
            self.assertEqual(db.execute("SELECT uid FROM events").fetchone()[0],
                             adapters._key("codex-response","first"))

    def test_forward_order_and_two_different_response_ids_with_equal_usage(self):
        self.scan(self.new)
        self.scan(self.new, self.old)
        self.assertEqual(self.totals()[:2], (1,23000))
        second = measured("2026-12-10T01:02:00Z", key="second")
        self.scan(self.new, self.old, second)
        self.assertEqual(self.totals()[:2], (2,46000))

    def test_equal_usage_in_two_turns_is_not_a_duplicate(self):
        for events in [(self.old,context("other"),measured(self.new["timestamp"],turn="other")),
                       (self.new,context("other"),self.old)]:
            with self.subTest(first=events[0]["type"]):
                rows = list(adapters.parse_file("Codex",self.write(*events)))
                self.assertEqual(len(rows),2)

    def test_failed_import_preserves_original(self):
        self.scan(self.old)
        bad = measured("2026-12-10T01:02:00Z", key="bad")
        bad["payload"]["usage"]["total_tokens"] = "not-a-token-count"
        with self.assertRaises(adapters.UnsupportedFormat):
            self.scan(self.old, self.new, bad)
        self.assertEqual(self.totals()[:2], (1,23000))
        self.scan(self.old, self.new)
        self.assertEqual(self.totals()[:2], (1,23000))

    def test_upgrade_rechecks_suspect_files_only_once(self):
        self.scan(self.old)
        self.scan(self.new)
        self.assertEqual(self.totals()[:2], (2,46000))
        self.write(self.old,self.new)
        with self.app.db() as db:
            db.execute("DELETE FROM meta WHERE k='codex_pair_check'")
            stat = self.log.stat()
            db.execute("UPDATE files SET size=?,mtime=?", (stat.st_size,"1.0.1:"+str(stat.st_mtime_ns)))
        with patch("adapters.discover",return_value={"Codex":[self.log]}), patch("extra_sources.discover",return_value={}):
            self.app = Ledger(self.root)
            self.app._scan()
            self.assertEqual(self.totals()[:2], (1,23000))
            self.app = Ledger(self.root)
            with patch("adapters.parse_file", wraps=adapters.parse_file) as parse:
                self.app._scan()
                parse.assert_not_called()

    def test_visible_trend_and_today_are_refreshed_together(self):
        today = dt.datetime.now(ZONE).date()
        yesterday = today-dt.timedelta(days=1)
        a = measured(yesterday.isoformat()+"T01:00:00Z")
        b = measured(today.isoformat()+"T01:00:00Z",key="second",n=12000)
        self.scan(a)
        def query():
            return self.app.data(yesterday.isoformat(), 7, trend_end=today.isoformat())
        initial = query()
        self.assertEqual(initial["trend"][-1]["tokens"],0)
        self.scan(a,b)
        after = query()
        self.assertEqual(after["totals"]["tokens"],23000)
        self.assertEqual(len(after["trend"]),7)
        self.assertEqual(after["trend"][-1]["date"],today.isoformat())
        for key in ("tokens","pricedTokens","cost","events"):
            self.assertEqual(after["todayTotals"][key],after["trend"][-1][key])
        self.assertEqual(after["todayTotals"]["tokens"],12000)
        prior = self.app.data(yesterday.isoformat(),7)
        self.assertEqual(prior["trend"][-1]["date"], yesterday.isoformat())
        self.assertEqual(prior["todayTotals"]["tokens"],12000)
