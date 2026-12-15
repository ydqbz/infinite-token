"""Ephemeral, local activity for the floating strip. Never infer success from silence."""
from __future__ import annotations

import datetime as dt
import re
import secrets
from collections import OrderedDict
from dataclasses import dataclass, field

_ZONE = dt.timezone(dt.timedelta(hours=8))
_FRESH = 4
_DONE = 14
_ACTIVE = 300
_RECENT_USAGE = 7


@dataclass
class _Chat:
    number: int
    stamp: float
    model: str = ""
    turn: str = ""
    terminal: bool = False
    active_until: float = 0
    structured: bool = False
    pending: dict = field(default_factory=dict)
    done: tuple | None = None


class ActivitySignals:
    def __init__(self):
        self.chats = OrderedDict()
        self.seen = OrderedDict()
        self.sequence = 0
        self.chat_number = 0
        self.prefix = secrets.token_hex(5)
        self.now = self.started = 0

    def _new_id(self):
        self.sequence += 1
        return self.prefix + "-" + str(self.sequence)

    def observe(self, source, session, kind, stamp, model="", turn="", call=""):
        # Log timestamps can be rounded down to milliseconds, even for a
        # record appended after the initial offset was captured.
        if not isinstance(session, str) or not session or not stamp:
            return
        key = source, session
        chat = self.chats.get(key)
        if source == "Codex" and kind == "answer" and call:
            # The response_item and UserMessage mirrors can be delayed past a
            # usage or terminal record. Resolve an existing question exactly
            # once, even outside the fresh-notification window. Do not turn a
            # replay into activity, or reopen a completed/aborted turn.
            pending = chat.pending.get(call) if chat is not None else None
            if not pending or not pending[0] <= stamp <= self.now + 1:
                return
            del chat.pending[call]
            if not chat.pending and not chat.terminal and stamp >= self.now - 15:
                chat.active_until = max(chat.active_until, stamp + _ACTIVE)
            return
        # A copied log or an old append after wake is not a new desktop event.
        if not max(int(self.started*1000)/1000, self.now - 15) <= stamp <= self.now + 1:
            return
        if chat is not None and stamp < chat.stamp:
            return
        if kind in ("ask", "done", "start", "cancel"):
            event_key = (key, kind, call or turn or stamp)
            if event_key in self.seen:
                return
            self.seen[event_key] = None
            if len(self.seen) > 2048:
                self.seen.popitem(last=False)
        if chat is None:
            if kind == "answer":
                return
            self.chat_number += 1
            chat = self.chats[key] = _Chat(self.chat_number, stamp)
            if len(self.chats) > 256:
                self.chats.popitem(last=False)
        self.chats.move_to_end(key)
        if kind in ("cancel", "done") and turn and chat.turn and chat.turn != turn:
            return
        if kind == "done" and chat.terminal and (not turn or turn == chat.turn):
            return
        if isinstance(model, str) and re.fullmatch(r"[\w .()+-]{1,100}", model):
            chat.model = model[:24]
        if kind == "answer":
            if source == "Codex" and len(chat.pending) != 1:
                # Plain input cannot tell us which parallel prompt was answered.
                return
            if call or source == "Antigravity":
                # A regular AskQuestion has the empty key. Its answer must not
                # dismiss an unrelated permission request from a parallel tool.
                chat.pending.pop(call, None)
            else:
                chat.pending.clear()
            if not chat.pending and not chat.terminal:
                chat.active_until = self.now + _ACTIVE
            return
        if kind in ("cancel", "done"):
            chat.turn = turn or chat.turn
            chat.terminal = True
            chat.active_until = 0
            if kind == "cancel":
                chat.pending.clear()
                chat.done = None
            elif not chat.pending and not chat.done:
                chat.done = (stamp, self._new_id())
        elif kind == "ask":
            if source == "Antigravity":
                chat.terminal = False
                chat.structured = True
            if len(chat.pending) < 16:
                chat.pending[call] = (stamp, self._new_id())
            chat.active_until = 0
            chat.done = None
        else:
            # Claude can attach both usage and AskUserQuestion to one record.
            # That usage pays for the question, not for continuing after it.
            if kind == "usage" and chat.pending and stamp == chat.stamp:
                return
            if kind == "start":
                chat.terminal = False
                chat.done = None
                chat.turn = turn
                if source == "Antigravity":
                    chat.pending.clear()
            # A final usage report often arrives just after a terminal marker.
            elif chat.terminal:
                if kind == "usage" and stamp - chat.stamp > _RECENT_USAGE:
                    chat.terminal = chat.structured = False
                    chat.done = None
                else:
                    return
            if kind == "progress" and turn and not chat.turn:
                chat.turn = turn
            if kind in ("start", "progress"):
                chat.structured = True
            chat.active_until = self.now + (_ACTIVE if chat.structured and not chat.pending else _RECENT_USAGE)
        chat.stamp = stamp

    def snapshot(self):
        groups = {}
        for key, chat in list(self.chats.items()):
            source = key[0]
            for call, (asked, _) in tuple(chat.pending.items()):
                if self.now - asked > 86400:
                    del chat.pending[call]
            if chat.pending:
                stamp, alert = max(chat.pending.values())
            if chat.done and self.now - chat.done[0] >= _DONE:
                chat.done = None
            if not chat.pending and not chat.done and chat.active_until <= self.now:
                if self.now - chat.stamp > _ACTIVE:
                    del self.chats[key]
                continue
            group = groups.setdefault(source, dict(running=0, waiting=0, completed=0, details=[]))
            if chat.active_until > self.now:
                group["running"] += 1
            if chat.pending:
                rank, label = 0, "待回复"
                if source == "Antigravity" and any(k.startswith("approval:") for k in chat.pending):
                    label = "待授权"
                group["waiting"] += 1
                if self.now - stamp < _FRESH:
                    group["askId"] = alert
            elif chat.done:
                rank, label = 1, "已完成"
                stamp, alert = chat.done
                group["completed"] += 1
                if self.now - stamp < _FRESH:
                    group["doneId"] = alert
            else:
                rank, label = 2, "运行中" if chat.structured else "有用量"
                stamp = chat.stamp
            time = dt.datetime.fromtimestamp(stamp, _ZONE).strftime("%H:%M:%S")
            detail = f"{label}  ·  {time}  ·  #{chat.number}"
            if chat.model:
                detail += "  " + chat.model
            group["details"].append((rank, -stamp, detail[:56]))
        for group in groups.values():
            group["details"] = [text for _, _, text in sorted(group["details"])[:3]]
        return groups
