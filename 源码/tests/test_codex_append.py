"""Codex append checkpoints must agree with the authoritative importer."""
import json
import os
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import adapters
import pricing
from ledger import Ledger


def lines(*records):
    return b"".join((json.dumps(row, ensure_ascii=False) + "\n").encode() for row in records)


def context(turn="a", model="gpt-6.2-astra"):
    return dict(type="turn_context", payload=dict(turn_id=turn, model=model))


def usage(n):
    return dict(input_tokens=n*10, cached_input_tokens=n*2, output_tokens=n, total_tokens=n*11)


def native(key, n, turn="a"):
    return dict(type="token_usage_record", timestamp=pricing.SNAPSHOT+"T03:00:00Z",
                payload=dict(thread_id="s", turn_id=turn, response_id=key, usage=usage(n)))


def report(n, sec, last=None):
    info = dict(total_token_usage=usage(n))
    if last is not None:
        info["last_token_usage"] = usage(last)
    return dict(type="event_msg", timestamp=pricing.SNAPSHOT+f"T03:01:{sec:02}Z",
                payload=dict(type="token_count", info=info))


class AppendTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.path = self.root / "synthetic.jsonl"
        self.app = Ledger(self.root/"isolated")
        self.header = dict(type="session_meta", payload=dict(id="s", cwd="/synthetic", source="cli"))
        self.path.write_bytes(lines(self.header, context()))

    def append(self, data):
        with self.path.open("ab") as out:
            out.write(data)
        self.app._sync_live_files({("Codex", self.path)})

    def rows(self):
        with self.app.db() as db:
            return list(db.execute("SELECT * FROM events ORDER BY uid"))

    def compare(self):
        expected = {r["key"]: r for r in adapters.parse_file("Codex",self.path)}
        rows = self.rows()
        self.assertEqual(sorted(expected), [r["uid"] for r in rows])
        for row in rows:
            data = expected[row["uid"]]
            self.assertEqual(json.loads(row["payload"]), dict(data, source="Codex"))
            self.assertEqual(row["tokens"], data["total"])
            self.assertEqual(row["cost"], self.app.quote_event(data,row["day"])["cost"])

    def test_scan_seeds_checkpoint_and_large_append_reads_only_new_record(self):
        padding = lines(dict(type="response_item", payload={"content": "x"*65536}))*24
        self.path.write_bytes(self.path.read_bytes()+padding+lines(native("1", 500)))
        stat = self.path.stat()
        self.app._import_file("Codex",self.path,stat,self.app._file_version("Codex",self.path,stat))
        prior = self.path.stat().st_size
        starts = []
        records = adapters._records

        def trace(*args, **kwargs):
            starts.append(kwargs["opened"].tell())
            yield from records(*args, **kwargs)

        with patch("adapters._records", side_effect=trace), patch.object(self.app, "_price", wraps=self.app._price) as price:
            self.append(lines(native("2",600)))
            self.append(b"")
            self.assertEqual(starts, [prior])
            self.assertEqual(price.call_count,1)
        self.compare()

    def test_scheduled_scan_resumes_both_usage_and_topic_after_a_partial_tail(self):
        msg = lambda text: dict(type="event_msg",payload=dict(type="user_message",message=text))
        with self.path.open("ab") as f:
            f.write(lines(msg("统计每周销量"),native("1",500)))
        with patch.dict(os.environ, {"CODEX_HOME":str(self.root)}), \
                patch("adapters.discover",return_value={"Codex":[self.path]}), \
                patch("extra_sources.discover",return_value={}):
            self.app._scan(incremental=True)
            prior = self.path.stat().st_size
            self.assertEqual(self.app._topic_cursors[self.path].offset,prior)
            latest = lines(msg("比较退货数量"))
            with self.path.open("ab") as f:
                f.write(lines(native("2",600))+latest[:-6])
            starts=[]
            original=adapters.AppendCheckpoint.begin
            def trace(checkpoint, stream):
                original(checkpoint,stream)
                starts.append(stream.tell())
            with patch.object(adapters.AppendCheckpoint,"begin",trace):
                self.app._scan(incremental=True)
            self.assertEqual(starts,[prior,prior])
            self.assertNotIn(self.path,self.app._topic_cursors)
            with self.path.open("ab") as f:
                f.write(latest[-6:]+lines(native("3",100)))
            self.app._scan(incremental=True)
            self.compare()
            with self.app.db() as db:
                self.assertIn("退货数量",db.execute("SELECT summary FROM session_descriptions WHERE session='s'").fetchone()[0])
            with self.path.open("ab") as f:
                f.write(lines(native("4",120)))
            starts.clear()
            with patch.object(adapters.AppendCheckpoint,"begin",trace):
                self.app._scan()
            self.assertEqual(starts,[0])
            self.compare()

    def test_newest_logs_keep_checkpoints_in_a_large_scan(self):
        paths=[]
        for n in range(15):
            path=self.root/f"log-{n}.jsonl"
            path.write_bytes(lines(self.header,context(),native(str(n),n+1)))
            os.utime(path,(1700000000+n,1700000000+n))
            paths.append(path)
        with patch.dict(os.environ, {"CODEX_HOME":str(self.root)}), \
                patch("adapters.discover",return_value={"Codex":paths}), \
                patch("extra_sources.discover",return_value={}):
            self.app._scan(incremental=True)
        self.assertEqual(set(self.app._codex_cursors),set(paths[-12:]))
        self.assertEqual(set(self.app._topic_cursors),set(paths[-12:]))

    def test_context_cumulative_reset_and_restart(self):
        for block in [(report(4,1),), (context("b","gpt-5.5"),report(4,2),report(9,3)),
                      (report(2,4),)]:
            self.append(lines(*block))
            self.compare()
        self.app = Ledger(self.root/"isolated")
        self.append(lines(report(6,5)))
        self.compare()
        self.assertEqual(sorted(r["tokens"] for r in self.rows()),[22,44,44,55])

    def test_forward_reverse_equal_usage_different_turn_and_duplicate(self):
        for event in [report(2,1,2), native("1",2), native("1",2),
                      native("2",3), report(5,2,3), context("b"), native("3",2,"b")]:
            self.append(lines(event))
            self.compare()
        self.assertEqual(len(self.rows()),3)
        # A stale export cannot resurrect a summary replaced by a real response.
        export = self.root/"other.jsonl"
        export.write_bytes(lines(self.header,context(),report(2,1,2)))
        self.app._sync_live_files({("Codex", export)})
        self.compare()

    def test_residual_interval_spanning_appends(self):
        for event in [report(10,1),native("1",6),report(18,2)]:
            self.append(lines(event))
            self.compare()
        self.assertEqual(sorted(r["tokens"] for r in self.rows()),[22,66,110])

    def test_partial_lines_and_irrelevant_long_message(self):
        self.append(lines(report(5,1)))
        for record in (dict(type="response_item",payload=dict(text="测"*300000)), report(8,2)):
            blob = lines(record)
            self.append(blob[:-8])
            self.assertEqual(len(self.rows()),1)
            self.append(blob[-8:])
            self.compare()
        self.assertEqual(len(self.rows()),2)

    def test_rewrite_truncate_and_replace_replay_with_new_context(self):
        self.append(lines(native("1",2)))
        for index, operation in enumerate(["regrow","truncate","replace"],2):
            content = lines(self.header, context(model="gpt-5.5"),native(str(index),4))
            if operation == "truncate":
                self.path.write_bytes(b"")
                self.app._sync_live_files({("Codex",self.path)})
                self.path.write_bytes(content)
            elif operation == "replace":
                other = self.root/"replacement"
                other.write_bytes(content + lines(native("extra",2)))
                other.replace(self.path)
            else:
                self.path.write_bytes(content + b" "*1000 + b"\n")
            self.app._sync_live_files({("Codex",self.path)})
            # Prior ledger history survives rotation, only new rows change.
            self.assertEqual(len(self.rows()),index+int(operation=="replace"))
            self.assertEqual(sum(row["model"]=="gpt-6.2-astra" for row in self.rows()),1)

    def test_rotation_can_preserve_size_and_mtime(self):
        self.append(lines(native("1",2)))
        stat = self.path.stat()
        other = self.root/"new.jsonl"
        other.write_bytes(lines(self.header, context(), native("2",3)))
        os.utime(other, ns=(stat.st_atime_ns,stat.st_mtime_ns))
        other.replace(self.path)
        self.app._sync_live_files({("Codex",self.path)})
        self.assertEqual(sorted(row["tokens"] for row in self.rows()),[22,33])

    def test_complete_final_row_without_newline_is_not_lost_or_repeated(self):
        self.append(lines(report(4,1)).rstrip(b"\n"))
        self.compare()
        self.append(b"\n"+lines(report(8,2)))
        self.compare()
        self.assertEqual(len(self.rows()),2)

    def test_fork_replay_and_pending_response_across_chunks(self):
        self.header["payload"].update(forked_from_id="parent", subagent_history_start_ordinal=4)
        self.path.write_bytes(lines(self.header,context(),dict(type="session_meta",payload=dict(id="parent"))))
        self.append(b"")
        self.append(lines(dict(report(3,1),ordinal=3)))
        self.assertFalse(self.rows())
        self.append(lines(native("1",4)))
        self.append(lines(report(4,2,4)))
        self.compare()
        self.assertEqual(len(self.rows()),1)

    def test_reverse_pair_cannot_spend_native_twice(self):
        for event, expected in [(report(2,1,2),22), (native("b",2),22), (report(4,2,2),44)]:
            self.append(lines(event))
            self.compare()
            self.assertEqual(sum(r["tokens"] for r in self.rows()), expected)
        stat = self.path.stat()
        self.app._import_file("Codex", self.path, stat, self.app._file_version("Codex",self.path,stat))
        self.compare()
        with self.app.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM codex_pairs").fetchone()[0],1)
        self.app = Ledger(self.root/"isolated")
        export = self.root/"stale.jsonl"
        export.write_bytes(lines(self.header,context(),report(2,1,2),native("b",2)))
        self.app._sync_live_files({("Codex",export)})
        self.compare()

    def test_reverse_pair_followed_by_cumulative_residual(self):
        for event in [report(2,1,2), native("a",2), report(5,2)]:
            self.append(lines(event))
            self.compare()
        self.assertEqual(sorted(r["tokens"] for r in self.rows()),[11,22,22])

    def test_equal_native_batch_reassigns_old_unordered_pairs(self):
        self.append(lines(report(2,1,2), report(4,2,2)))
        self.append(lines(native("1",2), native("2",2)))
        self.compare()
        with self.app.db() as db:
            # Simulate the opposite assignment left by the old unordered set.
            db.execute("""UPDATE codex_pairs SET native_uid=CASE native_uid
                          WHEN ? THEN ? ELSE ? END""", (
                adapters._key("codex-response","1"), adapters._key("codex-response","2"),
                adapters._key("codex-response","1")))
        self.append(lines(report(6,3,2)))
        self.compare()
        self.assertEqual(sum(r["tokens"] for r in self.rows()),66)
        with self.app.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM codex_pairs").fetchone()[0],2)

    def test_random_chunks_with_restarts_match_full_scan(self):
        rng = random.Random(58)
        events = []
        total = 0
        for i in range(45):
            n = rng.choice([1,1,2,2,3])
            if rng.random() < .5:
                events.append(native(str(i),n))
            else:
                total += n
                events.append(report(total,i,rng.choice([None,n,n])))
        while events:
            size = rng.choice([1,1,2,3,4])
            if rng.random() < .2:
                self.app = Ledger(self.root/"isolated")
            self.append(lines(*events[:size]))
            events = events[size:]
            self.compare()

    def test_recheck_only_sessions_with_persisted_pairs_once(self):
        self.append(lines(report(2,1,2),native("b",2)))
        with self.path.open("ab") as out:
            out.write(lines(report(4,2,2)))
        stat = self.path.stat()
        version = self.app._file_version("Codex",self.path,stat)
        with self.app.db() as db:
            db.execute("UPDATE files SET size=?,mtime=?", (stat.st_size,version))
            db.execute("INSERT INTO files VALUES('Codex','unrelated.jsonl',1,'unchanged','',1)")
            db.execute("INSERT INTO session_descriptions VALUES('Codex',?,'s','Synthetic','title',1,1)",
                       (str(self.path),))
            db.execute("DELETE FROM meta WHERE k='codex_pair_recheck_v2'")
        self.app = Ledger(self.root/"isolated")
        with self.app.db() as db:
            self.assertEqual(dict(db.execute("SELECT path,mtime FROM files")), {
                str(self.path):'recheck:'+version, 'unrelated.jsonl':'unchanged'})
        self.assertEqual(len(self.rows()),1)
        self.append(b"")
        self.compare()
        self.assertEqual(sum(r["tokens"] for r in self.rows()),44)
        self.app = Ledger(self.root/"isolated")
        with self.app.db() as db:
            self.assertEqual(db.execute("SELECT mtime FROM files WHERE path=?",(str(self.path),)).fetchone()[0],
                             version)

    def test_failed_commit_rolls_back_checkpoint_and_retries(self):
        self.append(lines(report(10,1)))
        with patch.object(self.app,"_price",side_effect=ValueError("injected")):
            self.append(lines(report(15,2)))
        self.assertNotIn(self.path,self.app._codex_cursors)
        self.assertEqual(len(self.rows()),1)
        self.append(b"")
        self.compare()
        self.assertEqual(len(self.rows()),2)
