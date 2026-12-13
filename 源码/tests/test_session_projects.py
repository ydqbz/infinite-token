"""Antigravity workspace resolution and reversible assignment of unowned usage."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from flow import ProjectFlow
from ledger import Ledger
import session_projects as projects

DAY = "2026-12-13"
AG = "Antigravity"


class SessionProjectsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = Ledger(self.root / "ledger")
        self.log = self.root / "brain/s/.system_generated/logs/transcript_full.jsonl"
        self.log.parent.mkdir(parents=True)
        self.index = self.root / "conversation_summaries.db"
        self.append("r1")
        self.append("r2", "2026-12-12")

    def append(self, rid, day=DAY):
        with self.log.open("a", encoding="utf8") as f:
            print(json.dumps(dict(type="PLANNER_RESPONSE", response_id=rid,
                    created_at=day+"T01:07:02Z", model_id="gemini-4-hydrogen",
                    input_tokens=22, output_tokens=8)), file=f)

    def metadata(self, raw="", marker="outside-of-project", sid="s"):
        with closing(sqlite3.connect(self.index)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS conversation_summaries(conversation_id TEXT PRIMARY KEY,workspace_uris TEXT,project_id TEXT)")
            db.execute("INSERT OR REPLACE INTO conversation_summaries VALUES(?,?,?)", (sid, raw, marker))

    def scan(self):
        with patch("adapters.discover", return_value={AG:[self.log]}), \
                patch("extra_sources.discover", return_value={}), \
                patch.object(self.app, "_index_session_summaries", return_value=0):
            self.app._scan()
        self.assertNotIn("扫描中断", self.app.status()["message"])

    def row(self, day=DAY):
        return self.app.data(day,7)["sessions"][0]

    def test_workspace_backfill_when_only_index_changed(self):
        self.metadata("file:///D:/Other", "p", "another")
        self.scan()
        self.assertEqual(self.row()["assignment"], "missing")
        flow = ProjectFlow(self.app)
        before = flow.read(DAY,2)
        self.metadata('["file:///E%3A/Work/Team%20QA"]',"p")
        self.scan()
        after = flow.read(DAY,2)
        self.assertEqual(before["totals"],after["totals"])
        self.assertEqual(after["projects"][0]["project"],r"E:\Work\Team QA")
        self.assertNotIn("assignment", self.row())
        with self.assertRaises(ValueError):
            self.app.assign_project(AG, "s", "override")
        self.index.unlink()
        self.scan()
        self.assertEqual(self.row()["project"], r"E:\Work\Team QA")

    def test_independent_chat_manual_reassign_and_undo(self):
        self.metadata()
        self.scan()
        self.assertEqual(self.row()["project"], projects.STANDALONE)
        self.assertEqual(self.row()["assignment"], "standalone")
        self.app.assign_project(AG, "s", "研究")
        self.assertEqual(self.app.recent_projects(), ["研究"])
        self.assertEqual(self.row("2026-12-12")["project"], "研究")
        self.assertEqual(self.row()["assignment"], "manual")
        self.append("r3")
        self.app = Ledger(self.root/"ledger")
        self.scan()
        self.assertEqual(self.row()["tokens"], 60)
        self.assertEqual(self.row()["project"], "研究")
        self.app.assign_project(AG,"s","开发")
        self.metadata("file:///D:/confirmed","known")
        self.scan()
        self.assertEqual(self.row()["project"], "开发")
        self.app.assign_project(AG,"s","")
        self.assertEqual(self.row()["project"], r"D:\confirmed")
        self.assertEqual(self.row()["tokens"], 60)
        self.assertNotIn("assignment", self.row())

    def test_live_import_and_multiple_workspaces(self):
        self.metadata('["file:///D:/a","file:///D:/b"]', "p")
        self.app._sync_live_files({(AG,self.log)})
        self.assertEqual(self.row()["assignment"], "multiple")
        self.assertEqual(self.row()["project"], projects.UNKNOWN)
        self.app.assign_project(AG, "s", "移入")
        self.app.assign_project(AG, "s", "")
        self.assertEqual(self.row()["project"], projects.UNKNOWN)
        self.assertEqual(self.row()["assignment"], "multiple")

    def test_opaque_legacy_summaries_have_a_human_readable_label(self):
        self.scan()
        with self.app.db() as db:
            db.execute("INSERT INTO session_descriptions VALUES(?,?,?,?,?,?,?)",
                       (AG, "legacy","s","Z398OIbUW-1kw:_GJA7-0OQsD67G…","summary",3,10))
        self.assertEqual(self.row()["summary"],"Antigravity会话 · 09:07")
        with self.app.db() as db:
            db.execute("UPDATE session_descriptions SET summary='请介绍你自己'")
        self.assertEqual(self.row()["summary"],"请介绍你自己")

    def test_invalid_names_do_not_change_usage(self):
        self.scan()
        with self.assertRaises(ValueError):
            self.app.assign_project("Other", "s", "test")
        for target in (None, " 未保存 ", "名字\n行", "未归属项目", "独立会话", "a"*1025,""):
            with self.assertRaises(ValueError):
                self.app.assign_project(AG,"s",target)
        self.assertEqual(self.row()["project"], projects.UNKNOWN)
        self.assertEqual(self.row()["tokens"], 30)

    def test_reject_ambiguous_or_invalid_workspace_paths(self):
        self.assertEqual(projects._workspace('[]','outside-of-project'),(projects.STANDALONE,"standalone"))
        for raw in ("file:///C:/x\nfile:///D:/y", "file:///E:/%2e%2e/secret", "file://host/share",
                    "https://example.test", "project-id", "file:///C:/path%00"):
            self.assertEqual(projects._workspace(raw,"id")[0], projects.UNKNOWN)
