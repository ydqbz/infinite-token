import datetime as dt
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import codex_quota
from insights import Insights, quota_rows, tail_snapshot
from ledger import Ledger
from preferences import Preferences


def codex(stamp, percent, reset):
    return dict(type="event_msg", timestamp=stamp, payload=dict(type="token_count", rate_limits={
        "limit_id": "codex", "primary": {"window_minutes": 10080, "used_percent": percent,
                                       "resets_at": reset}}))


class InsightsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.prefs = Preferences(self.folder)
        self.ledger = Ledger(self.folder)
        self.insights = Insights(self.ledger, self.prefs)
        env = patch.dict(os.environ, CODEX_HOME=str(self.folder / "codex"))
        env.start()
        self.addCleanup(env.stop)

    def test_codex_panel_and_log_follow_observation_time_not_last_check(self):
        now = int(time.time())
        old, = quota_rows("Codex", codex(now-39660, 45, now+4*86400))
        old.update(rateSpan=300, ratePerSecond=.002)
        other = dict(old, window="5小时额度")
        self.insights._observed = [old, other]
        self.insights._last_check = time.monotonic()
        self.insights._checked_at = now
        panel = codex_quota.parse_reading(b"100 10080\n", now-3)
        self.insights._codex_update(panel)
        self.insights._codex_update(codex_quota.parse_reading(b"55 5760", now-4))
        result = self.insights.quotas()
        self.assertEqual(result["windows"], [other, panel])
        self.assertEqual(result["checked"], now)
        self.assertEqual(panel["resetAt"], now-3+604800)
        self.assertNotIn("ratePerSecond", panel)
        self.assertEqual(Insights(self.ledger, self.prefs)._codex_panel, panel)
        fresher, = quota_rows("Codex", codex(now-1, 1, now+604800))
        self.insights._observed = [fresher, other]
        self.assertEqual(self.insights.quotas()["windows"], [fresher, other])

    def test_codex_meter_strict_values_and_no_invented_reset(self):
        now = int(time.time())
        empty = codex_quota.parse_reading(b"0 0", now)
        self.assertIsNone(empty["resetAt"])
        self.assertEqual(empty["remaining"], 0)
        for raw in [b"101 1", b"-1 1", b"80 10081", b"100% 5", b"100 5\n50 1", b"plan 100"]:
            with self.assertRaises(ValueError):
                codex_quota.parse_reading(raw, now)
        cache = self.folder / "codex-weekly.json"
        for text in ["[]", "null", "[false,0,1]", "[100,0,NaN]", "[50,1,1]"]:
            cache.write_text(text, encoding="utf-8")
            self.assertIsNone(codex_quota.read_cache(cache, now))
        self.assertEqual(codex_quota.with_panel([], empty, now+604801), [])

    def test_codex_uses_logged_window_and_handles_exhaustion(self):
        event = codex("2026-12-10T05:30:00Z", 100, 1797493288)
        row, = quota_rows("Codex", event)
        self.assertEqual((row["window"],row["remaining"],row["resetAt"]),("7天额度",0,1797493288))
        event["payload"]["rate_limits"]["primary"]["used_percent"] = -9
        self.assertEqual(quota_rows("Codex",event), [])
        event["type"]="response_item"
        self.assertEqual(quota_rows("Codex",event), [])

    def test_claude_statusline_percentage_and_missing_timestamp(self):
        explicit={"timestamp":"2026-12-10T05:30:00Z","rate_limits":{
            "five_hour":{"used_percentage":15.1, "resets_at":1797493288}}}
        row, = quota_rows("Claude Code", explicit)
        self.assertAlmostEqual(row["remaining"],84.9)
        self.assertEqual(row["window"], "5小时额度")
        self.assertFalse(quota_rows("Claude Code", {**explicit, "type":"user"}))
        self.assertFalse(quota_rows("Claude Code", {**explicit, "timestamp":None}))

    def test_snapshot_dedup_cache_and_partial_tail(self):
        f=self.folder/"events.jsonl"
        events=[codex("2026-12-10T05:30:00Z", 48, 1797493288), codex("2026-12-10T05:29:00Z", 22, 1797493288)]
        f.write_bytes(b"".join(json.dumps(e).encode()+b"\n" for e in events)+b'{"incomplete":')
        self.assertEqual(tail_snapshot(f,"Codex")[0]["remaining"],52)
        with self.ledger.db() as db:
            db.execute("INSERT INTO files VALUES(?,?,?,?,?,?)",("Codex",str(f),f.stat().st_size,"1:"+str(f.stat().st_mtime_ns),"",1))
        data=self.insights.quotas()
        self.assertEqual(len(data["windows"]),1)
        self.assertEqual(data["windows"][0]["origin"],"local")
        with patch("insights.tail_snapshot", side_effect=AssertionError("cached files must not be reread")):
            self.assertEqual(self.insights.quotas()["windows"], data["windows"])
            self.insights._last_check=float("-inf")
            self.assertEqual(self.insights.quotas()["windows"], data["windows"])
        with f.open("ab") as stream:
            stream.write(b"x" * 800000 + b"\n")
        self.insights._last_check=float("-inf")
        self.assertEqual(self.insights.quotas()["windows"], data["windows"])
        f.write_bytes(b"{}\n")
        self.insights._last_check=float("-inf")
        self.assertEqual(self.insights.quotas()["windows"], [])

    def test_manual_real_units_replacement_survival_and_delete(self):
        entry={"provider":"TRAE CN","window":"月度","unit":"积分","remaining":432,"resetAt":time.time()+90000}
        self.insights.save_quota(entry)
        updated=self.insights.save_quota({**entry, "remaining":400})
        self.assertEqual(len(updated["windows"]),1)
        row,=Insights(self.ledger,self.prefs).quotas()["windows"]
        self.assertEqual((row["remaining"],row["unit"],row["origin"]),(400,"积分","manual"))
        with self.assertRaises(ValueError): self.insights.save_quota({**entry, "unit":"%"})
        with self.assertRaises(ValueError): self.insights.save_quota({**entry, "resetAt":1})
        self.assertEqual(self.insights.save_quota({**entry, "remove":True})["windows"],[])

    def test_habits_counts_only_requested_window_and_respects_opt_out(self):
        with self.ledger.db() as db:
            for i,(stamp,day,model,tokens) in enumerate([
                ("2026-12-09T16:03:00Z","2026-12-10","A",60),
                (1796832180,"2026-12-10","B",30),
                ("2026-11-01T13:00:00Z","2026-11-01","C",999)]):
                if i==1:stamp=dt.datetime.fromisoformat("2026-12-09T16:03:00+00:00").timestamp()
                db.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?)",("Codex",str(i),day,model,"p","s",tokens,"c",None,json.dumps({"ts":stamp})))
        result=self.insights.habits("2026-12-10")
        self.assertEqual(result["heat"][-1][0],2)
        self.assertEqual((result["totalTokens"],result["sameSecondModels"],result["totalRecords"]),(90,2,2))
        self.assertEqual([r["model"] for r in result["models"]],["A","B"])
        self.prefs.save({"habitsEnabled":False})
        with patch.object(self.ledger, "db", side_effect=AssertionError("opt-out must bypass DB")):
            self.assertEqual(self.insights.habits("2026-12-10"),{"enabled":False})


    def test_report_filters_compare_previous_period_and_leave_goal_unfiltered(self):
        today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date()
        items = [(0,"Codex","A",100),(0,"Claude Code","B",40),
                 (7,"Codex","A",20),(29,"Codex","A",10),
                 (30,"Codex","A",5),(60,"Codex","A",999)]
        with self.ledger.db() as db:
            for i, (offset, source, model, tokens) in enumerate(items):
                day = (today - dt.timedelta(days=offset)).isoformat()
                db.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (source,str(i),day,model,"p","s",tokens,"c",None,json.dumps({"ts":day+"T07:01:00+08:00"})))
        seven = self.insights.habits(today.isoformat(), 7, "Codex", "A")
        self.assertEqual((seven["totalTokens"],seven["activeDays"],seven["previous"]["tokens"]),(100,1,20))
        self.assertEqual((seven["week"]["tokens"],seven["week"]["elapsedDays"]),(140,today.weekday()+1))
        self.assertEqual(seven["modelOptions"], ["A"])
        thirty = self.insights.habits(today.isoformat(), 30, "Codex", "A")
        self.assertEqual((thirty["totalTokens"],thirty["previous"]["tokens"],len(thirty["heat"])),(130,5,30))
        empty = self.insights.habits(today.isoformat(), 30, "other", "A")
        self.assertEqual((empty["totalRecords"],empty["previous"]["tokens"],empty["week"]["tokens"]),(0,0,140))
        self.assertEqual(sorted(empty["sources"]), ["Claude Code","Codex"])

    def test_habit_preferences_are_opt_in_and_survive_reopening(self):
        self.assertNotIn("weeklyTokenGoal", self.prefs.get())
        saved = {"habitDays":30,"weeklyTokenGoal":1000,"habitSource":"Codex","habitModel":"A"}
        self.prefs.save(saved)
        self.assertEqual(Preferences(self.folder).get(), saved)
        for bad in (-1, True, 1.5, 10**15+1):
            with self.assertRaises(ValueError):
                self.prefs.save({"weeklyTokenGoal":bad})
        with self.assertRaises(ValueError):
            self.insights.habits(days=8)
        self.prefs.save({"weeklyTokenGoal":0})
        self.assertEqual(Preferences(self.folder).get()["weeklyTokenGoal"],0)


if __name__ == "__main__":
    unittest.main()
