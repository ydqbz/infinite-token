"""Exercise append-only detection with the same cursors that power the live meter."""
import datetime as dt
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from live_usage import LiveUsage


class StripSignals(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.now = int(time.time()) + .1230004  # ISO timestamps round this down.
        self.log = self.root / "a.jsonl"
        self.log.touch()
        self.other = self.root / "b.jsonl"
        self.other.touch()
        self.meter = LiveUsage(self.root, roots={"Codex": [self.root]},
                               clock=lambda: self.now, monotonic=lambda: self.now)
        self.addCleanup(self.meter.stop)

    def write(self, event, path=None, kind="event_msg", age=0, **payload):
        t = dt.datetime.fromtimestamp(self.now-age, dt.timezone.utc)
        data = dict(type=kind, timestamp=t.isoformat(), payload=dict(type=event, **payload))
        with (path or self.log).open("a", encoding="utf8") as stream:
            stream.write(json.dumps(data) + "\n")

    def tick(self, n=1):
        self.now += n
        self.frame = self.meter.sample()
        return self.frame["activity"].get("Codex", {})

    def test_two_chats_on_one_tool_and_fresh_ids(self):
        self.write("task_complete", turn_id="old")
        self.assertFalse(self.tick())
        self.write("task_started", turn_id="turn-secret", model="gpt-test")
        self.write("task_started", self.other, turn_id="t2")
        self.assertEqual(self.tick()["running"], 2)
        self.write("task_complete", turn_id="turn-secret", last_agent_message="PRIVATE")
        act = self.tick()
        self.assertEqual((act["running"], act["completed"]), (1, 1))
        self.assertNotIn("PRIVATE", json.dumps(self.frame))
        self.assertNotIn("turn-secret", json.dumps(self.frame))
        self.write("task_complete", turn_id="turn-secret")
        self.assertEqual(self.tick()["doneId"], act["doneId"])
        self.assertNotIn("doneId", self.tick(4))
        self.assertEqual(self.tick(10)["completed"], 0)
        self.write("turn_aborted", self.other, turn_id="t2")
        self.write("task_complete", self.other, turn_id="t2")
        self.assertFalse(self.tick())

    def test_question_and_tokens_can_coexist_until_real_reply(self):
        self.tick()
        self.write("task_started", turn_id="abc")
        self.write("function_call", kind="response_item", name="request_user_input_async", call_id="secret-call")
        self.write("item_completed", item=dict(type="AgentMessage", questions=[dict(text="PRIVATE")], id="secret-call"))
        self.write("function_call_output", kind="response_item", call_id="secret-call", output='{"accepted":true}')
        act = self.tick()
        self.assertTrue(act["askId"])
        self.assertEqual(act["waiting"], 1)
        self.write("token", kind="token_usage_record", turn_id="abc", response_id="r",
                   usage={"input_tokens": 10, "total_tokens": 10}, model="test-model")
        act = self.tick()
        self.assertEqual((act["running"], act["waiting"]), (1, 1))
        self.assertEqual(self.frame["points"][-1]["tokens"], 10)
        self.assertNotIn("secret-call", json.dumps(self.frame))
        self.write("task_complete", turn_id="abc")
        act = self.tick(6)
        self.assertEqual(act["waiting"], 1)
        self.assertEqual(act["completed"], 0)
        self.assertNotIn("askId", act)
        self.write("task_started", turn_id="new")
        def answer(call):
            body = json.dumps([dict(questionItemId=json.dumps(["request_user_input_async", call, 0]))])
            self.write("item_completed", item=dict(type="UserMessage", content=[
                dict(type="text", text="<send_user_message_question_reply>"+body+"</send_user_message_question_reply>")]))
        answer("wrong")
        self.assertEqual(self.tick()["waiting"], 1)
        answer("secret-call")
        self.assertEqual(self.tick()["waiting"], 0)
        self.write("task_complete", turn_id="new", error={"reason":"PRIVATE"})
        self.assertFalse(self.tick())

    def test_no_finish_on_silence_resume_or_replay(self):
        self.tick()
        self.write("task_started", turn_id="one")
        self.assertEqual(self.tick()["running"], 1)
        self.assertEqual(self.tick(9)["completed"], 0)
        self.write("task_complete", turn_id="one")
        self.assertFalse(self.tick(11))
        self.write("task_complete", turn_id="past", age=40)
        self.assertFalse(self.tick())
        self.write("token", kind="token_usage_record", turn_id="two", response_id="r",
                   usage={"input_tokens": 10, "total_tokens": 10}, model="demo")
        self.assertEqual(self.tick()["running"], 1)
        self.assertFalse(self.tick(8))

    def test_child_header_ignored_for_signals_only(self):
        self.write("meta", kind="session_meta", id="child", source={"subagent": {}})
        self.write("meta", kind="session_meta", id="parent", source="desktop")
        self.tick()
        self.write("task_started", turn_id="turn")
        self.write("token", kind="token_usage_record", turn_id="turn", response_id="r",
                   usage={"input_tokens": 13, "total_tokens": 13}, model="demo")
        self.write("task_complete", turn_id="turn")
        self.assertFalse(self.tick())
        self.assertEqual(self.frame["points"][-1]["tokens"], 13)

    def test_claude_question_cost_and_duplicate_end_turn(self):
        self.meter.config = {"Claude Code": [self.root]}
        self.tick()
        def send(kind, content, uid, reason=None):
            stamp = dt.datetime.fromtimestamp(self.now, dt.timezone.utc).isoformat()
            msg = dict(content=content, id=uid, stop_reason=reason, model="sonnet")
            if kind == "assistant":
                msg["usage"] = dict(input_tokens=6, output_tokens=2)
            with self.log.open("a", encoding="utf8") as fp:
                fp.write(json.dumps(dict(type=kind, timestamp=stamp, sessionId="example",
                                         promptId="prompt", message=msg)) + "\n")
        send("user", "PRIVATE", "start")
        send("assistant", [dict(type="tool_use", name="AskUserQuestion", id="q")], "question")
        self.tick()
        act = self.frame["activity"]["Claude Code"]
        self.assertEqual((act["waiting"], act["running"]), (1, 0))
        self.assertEqual(self.frame["points"][-1]["tokens"], 8)
        send("user", [dict(type="tool_result", tool_use_id="q")], "reply")
        self.tick()
        self.assertEqual(self.frame["activity"]["Claude Code"]["running"], 1)
        send("assistant", [], "answer", "end_turn")
        self.tick()
        act = self.frame["activity"]["Claude Code"]
        self.assertEqual((act["completed"], act["running"]), (1, 0))
        send("assistant", [], "answer", "end_turn")
        self.tick()
        self.assertEqual(act["doneId"], self.frame["activity"]["Claude Code"]["doneId"])
