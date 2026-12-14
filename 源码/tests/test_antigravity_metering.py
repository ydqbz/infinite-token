"""Sanitized wire-format fixtures for Antigravity App and its Boost cursor."""
import datetime as dt
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import adapters
from live_usage import LiveUsage


def variable(value):
    data = bytearray()
    while value >= 128:
        data.append(128 + value % 128)
        value //= 128
    return bytes(data) + bytes([value])


def field(tag, value):
    if isinstance(value, int):
        return variable(tag*8) + variable(value)
    return variable(tag*8+2) + variable(len(value)) + value


def usage(rid, inputs=29):
    return (field(1, 1526) + field(2, inputs) + field(3, 7) +
            field(9, 4) + field(10, 3) + field(11, rid))


def generation(raw, original=None):
    timing = field(2, 2**64-1) if original is None else field(4, field(1, original))
    return field(1, field(4, raw) + field(9, timing) +
                 field(19, b"gemini-4-hydrogen") + field(21, b"Gemini 4 Hydrogen (Medium)"))


def step(raw, rid, finish, other=None):
    stamp = field(1, finish) + field(2, 123456789)
    end = stamp if not other else field(1, other)
    return (field(1, field(1, finish-5)) + field(7, stamp) + field(8, end) +
            field(9, raw) + field(32, end) + field(35, rid))


class AntigravityMeteringTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "antigravity"
        self.file = self.root / "conversations/test.db"
        self.file.parent.mkdir(parents=True)
        self.now = int(dt.datetime.now().timestamp())
        self.live = LiveUsage(self.root, roots={"Antigravity": [self.root]},
                              clock=lambda:self.now, monotonic=lambda:self.now)

    def create(self):
        conn = sqlite3.connect(self.file)
        self.addCleanup(conn.close)
        conn.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE gen_metadata(idx INTEGER PRIMARY KEY, data BLOB);
            CREATE TABLE steps(idx INTEGER PRIMARY KEY, metadata BLOB);
        """)
        return conn

    def write(self, conn, raw, metadata):
        with conn:
            conn.execute("INSERT INTO gen_metadata(data) VALUES(?)", (generation(raw),))
            if metadata:
                conn.execute("INSERT INTO steps(metadata) VALUES(?)", (metadata,))

    def parse(self):
        return list(adapters.parse_file("Antigravity", self.file))

    def tick(self):
        self.now += 1
        return self.live.sample()["points"][-1]

    def test_unmeasured_model_is_a_hint_not_a_charge(self):
        self.write(self.create(), field(1, 1526), None)
        self.assertEqual(adapters.antigravity_models(self.file), {"gemini-4-hydrogen"})
        with self.assertRaises(adapters.NoMeasuredUsage):
            self.parse()

    def test_missing_chat_timestamp_joins_only_exact_completed_step(self):
        db = self.create()
        raw = usage(b"one")
        self.write(db, raw, step(raw, b"other", self.now))
        with db:
            db.executemany("INSERT INTO steps(metadata) VALUES(?)", [
                (step(usage(b"one", 999), b"one", self.now-2),),
                (step(raw, b"one", self.now-3, self.now-6),),
            ])
        with self.assertRaises(adapters.UnsupportedFormat):
            self.parse()
        with db:
            db.execute("INSERT INTO steps(metadata) VALUES(?)", (step(raw, b"one", self.now),))
        event, = self.parse()
        self.assertEqual((event["model"], event["total"], event["output"]),
                         ("gemini-4-hydrogen", 36, 7))
        self.assertAlmostEqual(dt.datetime.fromisoformat(event["ts"]).timestamp(), self.now+.123456, places=5)
        with db:
            db.execute("INSERT INTO steps(metadata) VALUES(?)", (step(raw, b"one", self.now+5),))
        with self.assertRaises(adapters.UnsupportedFormat):
            self.parse()

    def test_db_wal_change_and_repeated_response_count_once(self):
        db = self.create()
        self.write(db, usage(b"old"), step(usage(b"old"), b"old", self.now+1))
        self.assertEqual(self.tick()["tokens"], 0)
        before = self.file.stat().st_mtime_ns
        self.write(db, usage(b"one"), step(usage(b"one"), b"one", self.now))
        self.assertEqual(self.file.stat().st_mtime_ns, before)
        sample = self.tick()
        self.assertEqual(sample["tokens"], 36)
        self.assertEqual(sample["models"][0]["source"], "Antigravity")
        self.assertEqual(sample["models"][0]["model"], "gemini-4-hydrogen")
        self.assertNotIn("_path", str(sample))
        self.write(db, usage(b"one"), None)
        self.assertEqual(self.tick()["tokens"], 0)
        self.assertEqual(len(self.parse()), 2)
        with patch.object(adapters, "_ag_open", side_effect=AssertionError("idle read")):
            self.assertEqual(self.tick()["tokens"], 0)

    def test_new_conversation_step_committed_later_and_resuming_db(self):
        self.tick()
        db = self.create()
        self.write(db, usage(b"a"), None)
        self.assertEqual(self.tick()["tokens"], 0)
        self.write(db, usage(b"b", 17), step(usage(b"b", 17), b"b", self.now))
        self.assertEqual(self.tick()["tokens"], 24)
        with db:
            db.execute("INSERT INTO steps(metadata) VALUES(?)", (step(usage(b"a"), b"a", self.now),))
        self.assertEqual(self.tick()["tokens"], 36)
        self.assertEqual(self.tick()["tokens"], 0)
        self.live.stop()
        self.assertEqual(self.tick()["tokens"], 0)

    def test_unmetered_placeholder_can_receive_its_counts_in_place(self):
        db = self.create()
        self.tick()
        self.write(db, field(1, 1526), None)
        self.assertEqual(self.tick()["tokens"], 0)
        with db:
            db.execute("UPDATE gen_metadata SET data=?", (generation(usage(b"a")),))
            db.execute("INSERT INTO steps(metadata) VALUES(?)", (step(usage(b"a"), b"a", self.now),))
        self.assertEqual(self.tick()["tokens"], 36)
        self.assertEqual(self.tick()["tokens"], 0)

    def test_database_owns_live_session_beside_duplicate_transcript(self):
        self.tick()
        self.write(self.create(), usage(b"a"), step(usage(b"a"), b"a", self.now))
        log = self.root / "brain/test/.system_generated/logs/transcript_full.jsonl"
        log.parent.mkdir(parents=True)
        log.write_text("invalid transcript should not be read\n", encoding="utf-8")
        (self.root / "preferences.db").write_text("unrelated", encoding="utf-8")
        self.assertEqual(self.tick()["tokens"], 36)
        self.assertEqual(self.live.ag.watching, 1)
        self.assertFalse(self.live.ag.partial)

    def test_resumed_cold_session_does_not_replay_history(self):
        db = self.create()
        with db:
            db.executemany("INSERT INTO gen_metadata(data) VALUES(?)", [
                (generation(usage(str(i).encode()), self.now-600),) for i in range(110)
            ])
        self.now += 3600
        with patch.object(adapters, "_ag_open", side_effect=AssertionError("opened cold db")):
            self.tick()
        self.write(db, usage(b"a"), step(usage(b"a"), b"a", self.now))
        self.assertEqual(self.tick()["tokens"], 36)
        self.assertEqual(self.tick()["tokens"], 0)

    def test_log_without_db_uses_incremental_complete_lines(self):
        log = self.root / "brain/test/.system_generated/logs/transcript_full.jsonl"
        log.parent.mkdir(parents=True)
        log.write_bytes(b"")
        self.tick()
        data = dict(type="PLANNER_RESPONSE", model_id="gemini-test", response_id="one",
                    created_at=dt.datetime.fromtimestamp(self.now, dt.timezone.utc).isoformat(),
                    input_tokens=70, output_tokens=9)
        log.write_bytes(json.dumps(data).encode())
        self.assertEqual(self.tick()["tokens"], 0)
        with log.open("ab") as stream:
            stream.write(b"\n")
        self.assertEqual(self.tick()["tokens"], 79)
        self.assertEqual(self.tick()["tokens"], 0)

    def test_custom_root_watch_and_direct_path_returned_only_internally(self):
        with patch.dict(os.environ, GEMINI_CLI_HOME=str(self.root.parent)):
            self.assertIn(self.root, adapters.antigravity_roots())
        watcher = adapters.AntigravityTail()
        roots = [self.file, self.root]
        self.assertEqual(watcher.poll(roots, self.now, True), [])
        self.write(self.create(), usage(b"a"), step(usage(b"a"), b"a", self.now))
        event, = watcher.poll(roots, self.now, False)
        self.assertEqual(event["_path"], self.file)
        self.assertEqual(event["total"], 36)
        self.assertEqual(watcher.poll(roots, self.now, False), [])

    def test_valid_rows_survive_single_incomplete_generation_and_existing_placeholder(self):
        db = self.create()
        self.write(db, usage(b"done"), step(usage(b"done"), b"done", self.now))
        self.write(db, usage(b"pending", 11), None)
        rows = self.parse()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["total"], 36)

        with db:
            db.execute("INSERT INTO gen_metadata(data) VALUES(?)", (generation(field(1, 1526)),))
        self.assertEqual(self.tick()["tokens"], 0)
        with db:
            db.execute("UPDATE gen_metadata SET data=? WHERE idx=3", (generation(usage(b"late", 19)),))
            db.execute("INSERT INTO steps(metadata) VALUES(?)", (step(usage(b"late", 19), b"late", self.now),))
        self.assertEqual(self.tick()["tokens"], 26)
        self.assertEqual(self.tick()["tokens"], 0)


if __name__ == "__main__":
    unittest.main()
