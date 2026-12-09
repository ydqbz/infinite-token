import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import session_summaries
from session_summary_extras import read_extras


def read(source, path):
    return read_extras(source, path, session_summaries.Topics, session_summaries._title,
                       session_summaries._records)


class ExtraSessionSummaryTests(unittest.TestCase):
    def test_cursor_separates_dialogs_and_uses_title_for_missing_text(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "state.vscdb"
            rows = {
                "composerData:a": {"composerId": "a", "name": "旧的标题"},
                "bubbleId:a:1": {"type": 1, "text": "请设计图书馆预约界面", "createdAt": "2026-10-02"},
                "bubbleId:a:2": {"type": 2, "text": "助手中间结果不可显示"},
                "composerData:b": {"composerId": "b", "name": "相册备份计划"},
                "bubbleId:b:3": {"type": 1, "text": "继续"},
                "composerData:c": {"composerId": "wrong", "name": "其他会话标题"},
            }
            with closing(sqlite3.connect(path)) as db:
                db.execute("CREATE TABLE cursorDiskKV(key PRIMARY KEY, value)")
                db.executemany("INSERT INTO cursorDiskKV VALUES(?,?)",
                               [(k,json.dumps(v, ensure_ascii=False)) for k,v in rows.items()]
                               + [("bubbleId:a:broken", "partial")])
                db.commit()
            labels = read("Cursor", path)
            self.assertEqual(set(labels), {"a","b"})
            self.assertEqual(labels["a"][1], "summary")
            self.assertIn("图书馆", labels["a"][0])
            self.assertNotIn("助手", labels["a"][0])
            self.assertEqual(labels["b"], ("相册备份计划", "title"))

    def test_antigravity_reads_matching_user_request_without_metadata(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "conversations" / "session-a.db"
            path.parent.mkdir()
            path.touch()
            logs = Path(root) / "brain" / path.stem / ".system_generated" / "logs"
            logs.mkdir(parents=True)
            transcript = logs / "transcript_full.jsonl"
            rows = [
                {"type":"USER_INPUT","content":"<USER_REQUEST>请统计每周里程数</USER_REQUEST><ADDITIONAL_METADATA>不要保留的路径</ADDITIONAL_METADATA>"},
                {"type":"PLANNER_RESPONSE","content":"已导出完整路径"},
                {"type":"USER_INPUT","content":"<USER_REQUEST>未闭合的请求"},
            ]
            transcript.write_text("\n".join(json.dumps(v,ensure_ascii=False) for v in rows), encoding="utf8")
            expected = {"session-a": ("统计每周里程数", "summary")}
            self.assertEqual(read("Antigravity", transcript), expected)
            self.assertEqual(read("Antigravity", path), expected)
