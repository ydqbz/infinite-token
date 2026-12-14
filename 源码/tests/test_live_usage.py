"""Regression tests for metering observed while the Boost interface is open."""
import datetime as dt
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from live_usage import LiveMonitors, LiveUsage

def write(path, *records, mode="ab"):
    with path.open(mode) as f:
        for record in records:
            f.write(json.dumps(record).encode() + b"\n")

def counts(n):
    return {"total_tokens":n,"input_tokens":n,"output_tokens":0}

class LiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now = int(time.time())
        self.c, self.a = [self.root / s for s in ("c","a")]
        self.c.mkdir()
        self.a.mkdir()
        self.roll, self.chat = self.c/"test.jsonl", self.a/"chat.jsonl"
        self.live = LiveUsage(self.root,roots={"Codex":[self.c],"Claude Code":[self.a]},
                              clock=lambda:self.now,monotonic=lambda:self.now)

    def stamp(self, bias=0):
        return dt.datetime.fromtimestamp(self.now+bias,dt.timezone.utc).isoformat()

    def native(self, key, n, model="gpt-1",bias=0):
        return {"timestamp":self.stamp(bias), "type":"token_usage_record",
                "payload":{"thread_id":"owner","turn_id":"turn","response_id":key,"usage":counts(n),"model":model}}

    def legacy(self, total, last=None):
        info = {"total_token_usage":counts(total)}
        if last is not None:
            info["last_token_usage"] = counts(last)
        return {"timestamp":self.stamp(),"type":"event_msg","payload":{"type":"token_count","info":info}}

    def assistant(self,n,model="sonnet",session="chat",bias=0):
        return {"timestamp":self.stamp(bias),"type":"assistant","sessionId":session,
                "message":{"id":"reply","model":model,"usage":{"input_tokens":10,"output_tokens":n},
                           "content":"MUST NEVER LEAVE THIS PROCESS"}}

    def tick(self, n=1):
        self.now += n
        return self.live.sample()["points"][-1]

    def test_existing_native_and_claude_revisions_concurrently(self):
        write(self.roll,self.native("old",90))
        write(self.chat,self.assistant(1,bias=-60))
        self.assertEqual(self.live.sample()["points"][-1]["tokens"],0)
        write(self.roll,self.native("one",15),self.native("one",15))
        write(self.chat,self.assistant(4,bias=-60))
        point=self.tick()
        self.assertEqual(point["tokens"],18)
        self.assertEqual({m["model"]:m["tokens"] for m in point["models"]},{"gpt-1":15,"sonnet":3})
        self.assertNotIn("MUST NEVER",json.dumps(self.live.sample()))
        consumed=self.live.bytes_read
        self.assertEqual(self.tick()["tokens"],0)
        self.assertEqual(consumed,self.live.bytes_read)
        write(self.chat,self.assistant(4),self.assistant(8))
        self.assertEqual(self.tick()["tokens"],4)

    def test_cumulative_only_and_counter_reset(self):
        write(self.roll,self.legacy(105))
        self.live.sample()
        write(self.roll,self.legacy(124),self.legacy(124))
        self.assertEqual(self.tick()["tokens"],19)
        write(self.roll,self.legacy(3))
        self.assertEqual(self.tick()["tokens"],3)

    def test_cumulative_without_baseline_does_not_charge_previous_session(self):
        self.roll.touch()
        self.live.sample()
        write(self.roll,self.legacy(90000))
        self.assertEqual(self.tick()["tokens"],0)
        write(self.roll,self.legacy(90025))
        self.assertEqual(self.tick()["tokens"],25)

    def test_native_legacy_both_orders_after_enable(self):
        write(self.roll,{"type":"session_meta","payload":{"id":"owner"}},
              {"type":"turn_context","payload":{"turn_id":"turn","model":"gpt-1"}},self.legacy(100))
        self.live.sample()
        write(self.roll,self.native("n1",7))
        self.assertEqual(self.tick()["tokens"],7)
        write(self.roll,self.legacy(107,7))
        self.assertEqual(self.tick()["tokens"],0)
        write(self.roll,self.legacy(110,3))
        self.assertEqual(self.tick()["tokens"],3)
        write(self.roll,self.native("n2",3))
        self.assertEqual(self.tick()["tokens"],0)
        write(self.roll,self.native("n3",3))
        self.assertEqual(self.tick()["tokens"],3)

    def test_identical_counts_from_different_turns_still_arrive(self):
        write(self.roll, {"type":"session_meta","payload":{"id":"owner"}})
        self.live.sample()
        write(self.roll,self.native("first",37))
        self.assertEqual(self.tick()["tokens"],37)
        write(self.roll,{"type":"turn_context","payload":{"turn_id":"another"}},self.legacy(74,37))
        self.assertEqual(self.tick()["tokens"],37)

    def test_new_session_header_anchors_its_first_total(self):
        self.live.sample()
        write(self.roll,{"type":"session_meta","payload":{"id":"owner","timestamp":self.stamp()}},
              self.legacy(31))
        self.assertEqual(self.tick(8)["tokens"],31)

    def test_incomplete_truncated_and_replaced_file(self):
        write(self.roll,self.native("old",80))
        self.live.sample()
        raw=json.dumps(self.native("one",45)).encode()
        with self.roll.open("ab") as f:f.write(raw[:70])
        self.assertEqual(self.tick()["tokens"],0)
        with self.roll.open("ab") as f:f.write(raw[70:]+b"\n")
        self.assertEqual(self.tick()["tokens"],45)
        write(self.roll,self.native("two",31),mode="wb")
        self.assertEqual(self.tick()["tokens"],31)
        tmp=self.root/"incoming"
        write(tmp,self.native("two",31),self.native("three",37))
        os.replace(tmp,self.roll)
        self.assertEqual(self.tick()["tokens"],37)

    def test_historical_copy_is_not_an_arrival_new_sessions_count(self):
        self.live.sample()
        write(self.chat,self.assistant(1,bias=-90),self.assistant(5,bias=-90),self.assistant(7))
        write(self.roll,self.native("old",100,bias=-100),self.native("new",50))
        # The timestamp of a reply may be the same across its revisions.
        # An old copy establishes a baseline but doesn't contribute history.
        self.assertEqual(self.tick(8)["tokens"],52)
        another=self.c/"two.jsonl"
        copy=self.native("other",21)
        copy["payload"]["thread_id"]="second"
        write(another,copy)
        write(self.roll,self.native("parallel",39))
        point=self.tick(8)
        self.assertEqual(point["tokens"],60)
        self.assertEqual(point["models"][0]["sessions"],2)

    def test_gaps_and_stopped_period(self):
        self.roll.touch()
        self.live.sample()
        self.tick(3)
        self.assertEqual(len(self.live.sample()["points"]),2)
        self.live.stop()
        write(self.roll,self.native("before",120))
        self.assertEqual(self.tick(2)["tokens"],0)
        write(self.roll,self.native("detached",190))
        self.assertEqual(self.tick(15)["tokens"],0)

    def test_activity_in_cold_files_and_directories_arrives_each_second(self):
        old_dir = self.c / "older"
        old_dir.mkdir()
        resumed = old_dir / "resumed.jsonl"
        direct = self.root / "standalone.jsonl"
        started = self.now
        for file in (resumed, direct):
            write(file, self.native("old-" + file.name, 100, bias=-600))
            os.utime(file, (started - 600, started - 600))
        self.live.config["Codex"].append(direct)
        self.assertEqual(self.live.sample()["points"][-1]["tokens"], 0)
        new_dir = old_dir / "new" / "nested"
        new_dir.mkdir(parents=True)
        fresh = old_dir / "fresh.jsonl"
        nested = new_dir / "new.jsonl"
        archived = old_dir / "archived_sessions"
        archived.mkdir()
        for index in range(1, 12):
            self.now = started + index
            for tokens, file in ((1, resumed), (10, fresh), (100, nested), (1000, direct),
                                 (10000, archived / "archived.jsonl")):
                write(file, self.native(file.name + str(index), tokens))
            point = self.live.sample()["points"][-1]
            self.assertEqual(point["tokens"], 1111)
            self.assertEqual(self.live.sample()["points"][-1], point)

    def test_long_lived_writer_can_resume_a_cold_file_without_closing(self):
        self.roll.touch()
        os.utime(self.roll, (self.now - 600, self.now - 600))
        self.live.sample()
        with self.roll.open("ab") as writer:
            for index in range(1, 4):
                self.now += 1
                writer.write(json.dumps(self.native(str(index), 100)).encode() + b"\n")
                writer.flush()
                self.assertEqual(self.live.sample()["points"][-1]["tokens"], 100)

    @unittest.skipUnless(os.name == "nt", "Windows directory notifications")
    def test_idle_skips_tree_and_releases_root_handles(self):
        for i in range(12):
            (self.c / str(i)).mkdir()
        self.live.sample()
        watch = self.live._watch
        self.assertEqual(len(watch.handles), 2)
        with patch("live_usage.os.scandir", side_effect=AssertionError("rescanned idle tree")):
            self.assertEqual(self.tick()["tokens"], 0)
        write(self.c / "11" / "new.jsonl", self.native("new", 15))
        self.assertEqual(self.tick()["tokens"], 15)
        self.tick(8)
        self.assertEqual(watch.handles, [])
        replacement = self.live._watch
        self.live.stop()
        self.assertEqual(replacement.handles, [])

    @unittest.skipUnless(os.name == "nt", "Windows directory notifications")
    def test_failed_notification_resumes_enumeration_immediately(self):
        self.live.sample()
        watch = self.live._watch
        write(self.roll, self.native("new", 13))
        with patch.object(watch.kernel, "WaitForSingleObject", return_value=-1):
            self.assertEqual(self.tick()["tokens"], 13)
        self.assertEqual(watch.handles, [])
        write(self.c / "another.jsonl", self.native("another", 27))
        self.assertEqual(self.tick()["tokens"], 27)

    def test_disappearing_entry_does_not_hide_resumed_sibling(self):
        self.roll.touch()
        os.utime(self.roll, (self.now - 600, self.now - 600))
        self.live.sample()
        self.now += 1
        write(self.roll, self.native("resumed", 100))
        vanished = self.c / "vanished.jsonl"
        vanished.touch()
        with os.scandir(self.c) as listing:
            entries = {entry.name: entry for entry in listing}
        vanished.unlink()

        scandir = os.scandir
        def ordered_listing(folder):
            if folder == self.c:
                return nullcontext([entries[vanished.name], entries[self.roll.name]])
            return scandir(folder)

        with patch("live_usage.os.scandir", side_effect=ordered_listing):
            self.assertEqual(self.live.sample()["points"][-1]["tokens"], 100)

    def test_partial_second_survives_subsequent_successful_polls(self):
        self.chat.touch()
        self.live.sample()
        with self.chat.open("ab") as stream:
            stream.write(b"{invalid json}\n")
        write(self.chat, self.assistant(7))
        point = self.tick()
        self.assertTrue(point["partial"])
        self.assertEqual(point["tokens"], 17)
        retry = self.live.sample()
        self.assertFalse(retry["partial"])
        self.assertEqual(retry["points"][-1], point)
        self.assertFalse(self.tick()["partial"])
        self.assertEqual(self.live.sample()["points"][-2], point)

    def test_forked_context_does_not_block_metering_on_other_sessions(self):
        self.roll.touch()
        self.live.sample()
        fork = self.c / "fork.jsonl"
        write(fork, {"type":"session_meta", "payload":{"id":"child", "forked_from_id":"owner"}},
              {"type":"compacted", "payload":{"history":"x" * (11 * 1024 * 1024)}})
        child = self.native("child-response", 120, "child-model")
        child["payload"]["thread_id"] = "child"
        write(fork, child)
        write(self.roll, self.native("main-response", 80))
        point = self.tick()
        self.assertFalse(point["partial"])
        self.assertEqual(point["tokens"], 200)
        self.assertEqual(self.tick()["tokens"], 0)

    def test_stream_keeps_intermediate_samples_until_window_polls_again(self):
        registry = LiveMonitors(self.root, roots=self.live.config)
        self.addCleanup(registry.shutdown)
        self.roll.touch()
        key = "a" * 32
        first = registry.sample(key, after=-1)
        write(self.roll, self.native("one", 42, bias=2))
        with registry.condition:
            reader = registry.clients[key][1]
            self.assertTrue(registry.condition.wait_for(
                lambda: registry.frames[reader]["second"] >= first["second"] + 2, timeout=4))
        latest = registry.sample(key, after=first["second"])
        self.assertEqual([p["second"] for p in latest["points"]],
                         list(range(first["second"], latest["second"] + 1)))
        self.assertEqual([p["tokens"] for p in latest["points"] if p["tokens"]], [42])
        registry.stop(key)
        self.assertFalse(registry.frames)

    def test_concurrent_subscriptions_and_rapid_reentry(self):
        registry=LiveMonitors(self.root, roots=self.live.config,clock=lambda:self.now,monotonic=lambda:self.now)
        a,b,c=["%032x"%i for i in range(3)]
        self.roll.touch()
        registry.sample(a)
        write(self.roll,self.native("one",20))
        registry.sample(b)
        self.now+=1
        self.assertEqual(registry.sample(a)["points"][-1]["tokens"],20)
        self.assertEqual(registry.sample(b)["points"][-1]["tokens"],0)
        registry.stop(a)
        write(self.roll,self.native("two",42))
        self.assertEqual(registry.sample(c)["points"][-1]["tokens"],0)
        self.assertEqual(registry.sample(b)["points"][-1]["tokens"],42)
        with self.assertRaises(ValueError):
            registry.sample(a)
        with self.assertRaises(ValueError):
            registry.sample("../not-an-id")
        self.now+=40
        registry.sample()
        self.assertEqual(set(registry.clients),{"legacy"})
        self.assertEqual(registry.closed,{})

    def test_registry_enforces_cap_without_evicting_active_window(self):
        registry=LiveMonitors(self.root,roots=self.live.config)
        for i in range(registry.MAX_CLIENTS):
            registry.sample("%032x"%i)
        with self.assertRaises(ValueError):
            registry.sample("f"*32)
        registry.stop("0"*32)
        registry.sample("f"*32)
        self.assertEqual(len(registry.clients),registry.MAX_CLIENTS)

if __name__ == "__main__":
    unittest.main()
