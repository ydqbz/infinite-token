"""Exercise quota rollover using only temporary logs and a temporary ledger."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app import Handler
from insights import Insights, RECENT_FILES, TAIL_BYTES
from ledger import Ledger


class QuotaRefreshTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.base = Path(work.name)
        env = patch.dict(os.environ, CODEX_HOME=str(self.base / "profile"))
        env.start()
        self.addCleanup(env.stop)
        self.ledger = Ledger(self.base / "data")
        self.insights = Insights(self.ledger, None)
        self.now = int(time.time())
        self.order = 0

    def event(self, used, age=60, reset=600):
        primary = dict(used_percent=used, window_minutes=300, resets_at=self.now + reset)
        return dict(type="event_msg", timestamp=self.now-age,
                    payload=dict(type="token_count", rate_limits=dict(primary=primary)))

    def log(self, *events, source="Codex"):
        self.order += 1
        path = self.base / f"test-session-{self.order}.jsonl"
        path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
        os.utime(path, (self.now, self.now - 300 + self.order))
        stat = path.stat()
        with self.ledger.db() as db:
            db.execute("INSERT INTO files VALUES(?,?,?,?,?,?)",
                       (source, str(path), stat.st_size, f"1:{stat.st_mtime_ns}", "", 1))
        return path

    def test_newer_sessions_without_limits_do_not_displace_last_snapshot(self):
        valid = self.log(self.event(67), {"payload": "private-message"})
        for _ in range(10):
            self.log({"type": "event_msg", "payload": {"type": "token_count"}})
        row, = self.insights.quotas()["windows"]
        self.assertEqual((row["remaining"], row["observedAt"], row["origin"]), (33, self.now-60, "local"))
        for _ in range(RECENT_FILES):
            self.log({})
        self.assertEqual(self.insights.quotas(force=True)["windows"], [row])
        cache = self.insights.local_cache.read_text(encoding="utf-8")
        self.assertNotIn("private-message", cache)
        self.assertNotIn(valid.name, cache)
        reopened = Insights(self.ledger, None)
        self.assertEqual(reopened.quotas()["windows"], [row])
        valid.write_text("{}\n", encoding="utf-8")
        self.assertEqual(reopened.quotas(force=True)["windows"], [])

    def test_history_survives_tail_rollover_and_restart_but_resets_for_new_cycle(self):
        valid = self.log(self.event(51, 300, -5), self.event(53, 180, -5))
        previous, = self.insights.quotas()["windows"]
        self.assertLess(previous["resetAt"], self.now)
        self.assertAlmostEqual(previous["ratePerSecond"], 2/120)
        with valid.open("ab") as stream:
            stream.write(b"x" * TAIL_BYTES + b"\n")
        self.assertEqual(Insights(self.ledger, None).quotas()["windows"], [previous])
        self.log(self.event(12, 1))
        latest, = self.insights.quotas(force=True)["windows"]
        self.assertEqual((latest["remaining"], latest["rateSpan"]), (88, 0))
        self.assertNotIn("ratePerSecond", latest)

    def test_restart_reads_other_windows_in_the_same_log_after_newer_log_removed(self):
        older = self.event(51)
        older["payload"]["rate_limits"]["secondary"] = dict(used_percent=75, window_minutes=10080)
        self.log(older)
        newer = self.log(self.event(72, 30))
        self.assertEqual({r["remaining"] for r in self.insights.quotas()["windows"]}, {28, 25})
        newer.unlink()
        rows = Insights(self.ledger, None).quotas()["windows"]
        self.assertEqual({r["remaining"] for r in rows}, {49, 25})

    def test_forced_api_read_bypasses_cache_without_changing_observation_times(self):
        self.log(self.event(40))
        handler = Handler.__new__(Handler)
        handler.server = type("Server", (), {"insights": self.insights, "address": "localhost"})()
        handler.headers = {"Host": "localhost"}
        handler.result = lambda data: data
        handler.path = "/api/quotas"
        before = handler.do_GET()
        self.log(self.event(70, 5))
        self.assertEqual(handler.do_GET(), before)
        handler.path = "/api/quotas?refresh=1"
        with patch("insights.time.time", return_value=self.now+1):
            after = handler.do_GET()
        self.assertEqual(after["checked"], self.now+1)
        self.assertEqual(after["windows"][0]["observedAt"], self.now-5)
        self.assertEqual(after["windows"][0]["remaining"], 30)

    def test_partial_read_and_database_failure_keep_existing_values_and_show_warning(self):
        valid = self.log(self.event(42))
        self.log({"timestamp": self.now-10, "rate_limits": {"five_hour": {"used_percentage": 70}}},
                 source="Claude Code")
        before = self.insights.quotas()
        with valid.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(self.event(80, 10)) + "\n")
        with patch("insights.tail_snapshot", side_effect=PermissionError):
            after = self.insights.quotas(force=True)
        self.assertIn("Codex", after["warning"])
        self.assertCountEqual(before["windows"], after["windows"])
        self.assertEqual(before["checked"], after["checked"])
        with patch.object(Insights, "_paths", side_effect=OSError):
            reopen = Insights(self.ledger, None).quotas()
        self.assertIn("失败", reopen["warning"])
        self.assertCountEqual(reopen["windows"], before["windows"])
        latest = self.insights.quotas(force=True)
        self.assertFalse(latest["warning"])
        self.assertEqual({r["provider"]:r["remaining"] for r in latest["windows"]}, {"Codex":20, "Claude Code":30})

    def test_manual_records_are_independent_and_unreadable_file_is_not_overwritten(self):
        self.log(self.event(31))
        entry = dict(provider="Codex", window="5小时额度", remaining=88, unit="%")
        original = self.insights.save_quota(entry)
        self.assertEqual({r["origin"]:r["remaining"] for r in original["windows"]}, {"manual":88, "local":69})
        self.insights.manual.write_bytes(b"{")
        after = self.insights.quotas(force=True)
        self.assertIn("失败", after["warning"])
        self.assertEqual(original["windows"], after["windows"])
        with self.assertRaises(ValueError):
            self.insights.save_quota(entry)
        self.assertEqual(self.insights.manual.read_bytes(), b"{")
