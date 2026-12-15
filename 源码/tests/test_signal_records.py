"""Synthetic lifecycle records only. No user logs are read by these tests."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from signal_records import SignalRecords


STAMP = "2026-12-14T00:00:00.250Z"
SECONDS = 1797206400.25
BODY = "DO NOT RETURN OR RETAIN THIS TEXT"


class SignalTests(unittest.TestCase):
    def setUp(self):
        self.reader = SignalRecords()

    def codex(self, kind="event_msg", **payload):
        record = {"timestamp": STAMP, "type": kind, "payload": payload}
        result = self.reader.parse(record, "Codex", "session", "model")
        self.assertNotIn(BODY, repr((result, vars(self.reader))))
        return result

    def item(self, kind, **fields):
        return self.codex(type="item_completed", turn_id="turn", thread_id="session",
                          item={"type": kind, **fields})

    def claude(self, kind, content="", stop=None, **fields):
        record = {"timestamp": SECONDS, "type": kind, "sessionId": "chat", **fields,
                  "message": {"content": content, "stop_reason": stop, "model": "sonnet"}}
        result = self.reader.parse(record, "Claude Code", "file", "")
        self.assertNotIn(BODY, repr((result, vars(self.reader))))
        for sid, _, stamp, model, _, _ in result:
            self.assertEqual((sid, stamp, model), ("chat", SECONDS, "sonnet"))
        return [(event, turn, call) for _, event, _, _, turn, call in result]

    def test_codex_lifecycle(self):
        self.assertEqual(self.codex("session_meta", id="main", source="desktop"), [])
        self.codex("session_meta", id="older")
        self.assertEqual(self.codex(type="task_started", turn_id="a", root_turn_id="a"),
                         [("main", "start", SECONDS, "model", "a", "")])
        self.assertEqual(self.codex("turn_context", turn_id="a", model="astra"),
                         [("main", "progress", SECONDS, "astra", "a", "")])
        self.assertEqual(self.codex(type="user_message", message=BODY)[0][1:],
                         ("answer", SECONDS, "model", "a", ""))
        self.assertEqual(self.codex(type="task_complete", last_agent_message=BODY)[0][1], "done")
        self.assertEqual(self.codex(type="turn_aborted")[0][1], "cancel")
        self.assertEqual(self.codex(type="task_complete", error=BODY)[0][1], "cancel")

    def test_subagent_header_survives_parent_replay(self):
        self.codex("session_meta", id="child", source={"subagent": {"thread_spawn": {}}})
        self.codex("session_meta", id="parent", source="desktop")
        self.assertTrue(self.reader.ignored)
        self.assertEqual(self.codex(type="task_complete", turn_id="a", root_turn_id="a"), [])

    def test_foreign_events_and_policy_are_not_signals(self):
        self.codex("session_meta", id="session")
        self.assertEqual(self.codex(type="task_started", turn_id="a", root_turn_id="b"), [])
        self.assertEqual(self.codex(type="task_complete", turn_attribution={"parent_turn_id": "a"}), [])
        self.assertEqual(self.codex(type="task_complete", thread_id="other"), [])
        self.assertEqual(self.codex(type="permission_mode", approval_policy="ask"), [])
        self.assertEqual(self.codex("response_item", type="function_call", name="exec_command",
                                    arguments=BODY, call_id="other"), [])
        self.assertEqual(self.item("AgentMessage", text=BODY + "?", questions=[])[0][1], "progress")

    def test_async_acknowledgement_does_not_answer(self):
        self.codex(type="task_started", turn_id="turn")
        ask = [("session", "ask", SECONDS, "model", "turn", "q")]
        self.assertEqual(self.codex("response_item", type="function_call",
                                    name="request_user_input_async", call_id="q", arguments=BODY), ask)
        self.assertEqual(self.codex("response_item", type="function_call_output",
                                    call_id="q", output='{"accepted":true}'), [])
        self.assertEqual(self.item("AgentMessage", id="q", questions=[{"question": BODY}]), ask)
        replies = [{"questionItemId": json.dumps(["request_user_input_async", call, index]),
                    "answer": BODY, "question": BODY} for index, call in enumerate(["q", "q", "other"])]
        text = "<send_user_message_question_reply>\n" + json.dumps(replies) + "\n</send_user_message_question_reply>"
        self.assertEqual(self.item("UserMessage", content=[{"type": "text", "text": text}]),
                         [("session", "answer", SECONDS, "model", "turn", call) for call in ("q", "other")])
        self.assertEqual(self.item("UserMessage", content=[{"type": "text", "text": BODY}])[0][-1], "")

    def test_malformed_envelope_does_not_clear_other_requests(self):
        for value in ("", "?", "[null]", '[{"questionItemId":1}]'):
            text = "<send_user_message_question_reply>" + value + "</send_user_message_question_reply>"
            self.assertEqual(self.codex(type="user_message", message=text), [])

    def test_batched_replies_skip_bad_entries_and_merge_content_blocks(self):
        def block(*ids):
            body = json.dumps([{"questionItemId": key, "answer": BODY} for key in ids])
            return {"type": "input_text", "text": "<send_user_message_question_reply>" + body +
                    "</send_user_message_question_reply>"}
        keys = [["request_user_input_async", name, 0] for name in ("first", "other")]
        content = [block("bad", 1, json.dumps(keys[0])), block(keys[0], keys[1], ["unknown", "no", 0])]
        received = self.codex("response_item", type="message", role="user", content=content)
        self.assertEqual([(r[1], r[-1]) for r in received], [("answer", "first"), ("answer", "other")])
        self.assertEqual(self.item("UserMessage", content=content)[-1][-1], "other")

    def test_claude_question_and_tool_results(self):
        self.assertEqual(self.claude("user", BODY, promptId="p"),
                         [("answer", "p", ""), ("start", "p", "")])
        block = {"type": "tool_use", "name": "AskUserQuestion", "id": "ask", "input": BODY}
        self.assertEqual(self.claude("assistant", [block], "tool_use"), [("ask", "p", "ask")])
        result = {"type": "tool_result", "tool_use_id": "another", "content": BODY}
        self.assertEqual(self.claude("user", [result]), [])
        result["tool_use_id"] = "ask"
        self.assertEqual(self.claude("user", [result]), [("answer", "p", "ask")])
        self.assertEqual(self.claude("user", [result]), [])
        self.assertEqual(self.claude("assistant", BODY, "end_turn"), [("done", "p", "")])

    def test_claude_explicit_completion_only(self):
        self.claude("user", BODY, uuid="u")
        for flags in ({"isSidechain": True}, {"isMeta": True}, {"agentId": "child"},
                      {"isVisibleInTranscriptOnly": True}):
            self.assertEqual(self.claude("assistant", BODY, "end_turn", **flags), [])
        self.assertEqual(self.claude("system", BODY, subtype="turn_duration"), [])
        self.assertEqual(self.claude("assistant", BODY, "stop_sequence")[0][0], "progress")
        self.assertEqual(self.claude("assistant", BODY, "end_turn", isApiErrorMessage=True),
                         [("cancel", "u", "")])
        block = {"type": "text", "text": "[Request interrupted by user for tool use]"}
        self.assertEqual(self.claude("user", [block]), [("cancel", "u", "")])

    def test_invalid_records_and_missing_time(self):
        for source in ("Codex", "Claude Code", "unknown"):
            for row in (None, [], {}, {"type": "user", "message": []},
                        {"type": "event_msg", "payload": {"type": "task_complete"}},
                        {"type": "assistant", "message": {"stop_reason": "end_turn"}, "timestamp": "invalid"}):
                self.assertEqual(self.reader.parse(row, source, "s", "m"), [])

    def test_codex_timestamp_fallback(self):
        for payload in [
            {"type": "task_started", "started_at": SECONDS},
            {"type": "task_complete", "started_at": 10, "completed_at": SECONDS},
            {"type": "item_completed", "completed_at_ms": int(SECONDS * 1000),
             "item": {"type": "AgentMessage", "id": "q", "questions": [BODY]}},
        ]:
            row = {"type": "event_msg", "payload": payload}
            self.assertEqual(self.reader.parse(row, "Codex", "s", "m")[0][2], SECONDS)


if __name__ == "__main__":
    unittest.main()
