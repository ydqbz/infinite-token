"""Extract transient activity signals. Never retain or forward message text."""
from __future__ import annotations

import datetime as dt
import json
import math


def _string(value):
    return value if isinstance(value, str) else ""


def _stamp(value):
    try:
        if isinstance(value, str):
            return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        if type(value) in (float, int) and math.isfinite(value):
            return float(value)
    except (ValueError, OSError, OverflowError):
        pass
    return None


_REPLY = "<send_user_message_question_reply>"
_END = "</send_user_message_question_reply>"
_ASK_TOOLS = ("request_user_input_async", "request_user_input")


def _reply_calls(text):
    """Return None for ordinary input and no calls for malformed envelopes."""
    text = text.strip()
    if not text.startswith(_REPLY):
        return None
    if not text.endswith(_END):
        return ()
    try:
        replies = json.loads(text[len(_REPLY):-len(_END)])
    except (ValueError, RecursionError):
        return ()
    if not isinstance(replies, list):
        return ()
    calls = {}
    for reply in replies:
        if not isinstance(reply, dict):
            continue
        key = reply.get("questionItemId")
        if isinstance(key, str):
            try:
                key = json.loads(key)
            except (ValueError, RecursionError):
                continue
        if (isinstance(key, list) and len(key) == 3 and key[0] in _ASK_TOOLS
                and _string(key[1]) and type(key[2]) is int and key[2] >= 0):
            calls[key[1]] = None
    return tuple(calls)


def _answers(texts, *, explicit_only=False):
    calls = {}
    envelope = False
    for text in texts:
        ids = _reply_calls(text)
        if ids is not None:
            envelope = True
            calls.update(dict.fromkeys(ids))
    if envelope or explicit_only:
        return [("answer", call) for call in calls]
    return [("answer", "")] if any(texts) else []


class SignalRecords:
    """One parser per log. The consumer owns clock filtering and deduplication."""

    def __init__(self):
        self.ignored = False
        self._have_header = False
        self._session = self._turn = self._model = ""
        self._questions = set()

    def parse(self, data, source, session="", model=""):
        if self.ignored or not isinstance(data, dict):
            return []
        kind = data.get("type")
        if source == "Codex":
            p = data.get("payload")
            if not isinstance(p, dict):
                return []
            if kind == "session_meta":
                # A child log can contain a second, copied parent header.
                if not self._have_header:
                    self._have_header = True
                    origin = p.get("source")
                    self.ignored = (origin == "subagent" or
                                    isinstance(origin, dict) and "subagent" in origin)
                    self._session = _string(p.get("id")) or _string(p.get("session_id"))
                    self._model = _string(p.get("model"))
                return []
            if kind not in ("turn_context", "event_msg", "response_item"):
                return []
            thread = _string(p.get("thread_id"))
            if self._session and thread and thread != self._session:
                return []
            session = self._session or thread or _string(session)
            turn = _string(p.get("turn_id"))
            root = _string(p.get("root_turn_id"))
            attribution = p.get("turn_attribution")
            if ((root and turn and root != turn) or
                    isinstance(attribution, dict) and attribution.get("parent_turn_id")):
                return []
            if kind == "turn_context" or p.get("type") == "task_started":
                self._turn = turn
            self._model = _string(p.get("model")) or _string(model) or self._model
            stamp = _stamp(data.get("timestamp"))
            if stamp is None:
                stamp = _stamp(p.get("started_at" if p.get("type") == "task_started" else "completed_at"))
            if stamp is None and p.get("type") == "item_completed":
                millis = _stamp(p.get("completed_at_ms"))
                if millis is not None:
                    stamp = millis / 1000
            signals = self._codex(kind, p)
        elif source == "Claude Code":
            if (kind not in ("user", "assistant") or data.get("isSidechain") or
                    data.get("isMeta") or data.get("isVisibleInTranscriptOnly") or data.get("agentId")):
                return []
            msg = data.get("message")
            if not isinstance(msg, dict):
                return []
            session = _string(data.get("sessionId")) or _string(session)
            self._model = _string(msg.get("model")) or _string(model) or self._model
            turn = _string(data.get("promptId"))
            stamp = _stamp(data.get("timestamp"))
            signals = self._claude(kind, data, msg)
        else:
            return []
        if not session or stamp is None:
            return []
        return [(session, event, stamp, self._model, turn or self._turn, call)
                for event, call in signals]

    def _codex(self, kind, p):
        event = p.get("type")
        if kind == "turn_context":
            return [("progress", "")]
        if kind == "response_item":
            # The immediate async function_call_output acknowledges receipt only.
            if event == "function_call" and p.get("name") in _ASK_TOOLS:
                call = _string(p.get("call_id"))
                if call:
                    return [("ask", call)]
            if event == "message" and p.get("role") == "user" and isinstance(p.get("content"), list):
                # Mirrored messages can include unrelated context or attachments.
                # Only the structured reply may resolve a specific pending call.
                return _answers([_string(part.get("text")) for part in p["content"]
                                 if isinstance(part, dict) and part.get("type") in ("text", "input_text")],
                                explicit_only=True)
            return []
        if event == "task_started":
            return [("start", "")]
        if event == "turn_aborted" or (event == "task_complete" and p.get("error")):
            return [("cancel", "")]
        if event == "task_complete":
            return [("done", "")]
        if event == "user_message":
            texts = [_string(p.get("message"))]
        elif event == "item_completed" and isinstance(p.get("item"), dict):
            item = p["item"]
            if item.get("type") == "AgentMessage":
                call = _string(item.get("id"))
                if call and isinstance(item.get("questions"), list) and item["questions"]:
                    return [("ask", call)]
                return [("progress", "")]
            if item.get("type") != "UserMessage" or not isinstance(item.get("content"), list):
                return []
            texts = [_string(part.get("text")) for part in item["content"]
                     if isinstance(part, dict) and part.get("type") in ("text", "input_text")]
        else:
            return []
        return _answers(texts)

    def _claude(self, kind, data, msg):
        content = msg.get("content")
        blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
        if kind == "user":
            texts = [_string(content)] + [_string(b.get("text")) for b in blocks if b.get("type") == "text"]
            if any(text.startswith("[Request interrupted by user") for text in texts):
                self._questions.clear()
                return [("cancel", "")]
            results = [b for b in blocks if b.get("type") == "tool_result"]
            if results:
                answers = []
                for result in results:
                    call = _string(result.get("tool_use_id"))
                    if call in self._questions:
                        self._questions.remove(call)
                        answers.append(("answer", call))
                return answers
            if not any(texts):
                return []
            self._turn = _string(data.get("promptId")) or _string(data.get("uuid"))
            self._questions.clear()
            return [("answer", ""), ("start", "")]

        if data.get("isApiErrorMessage") or data.get("error"):
            self._questions.clear()
            return [("cancel", "")]
        calls = [_string(b.get("id")) for b in blocks
                 if b.get("type") == "tool_use" and b.get("name") == "AskUserQuestion"]
        if any(calls):
            self._questions.update(call for call in calls if call)
            return [("ask", call) for call in calls if call]
        if msg.get("stop_reason") == "end_turn":
            self._questions.clear()
            return [("done", "")]
        return [("progress", "")]
