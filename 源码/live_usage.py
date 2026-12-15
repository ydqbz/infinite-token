"""Per-observation-second metering for Codex, Claude Code and Antigravity.

The persistent ledger remains authoritative for usage days and pricing. The live
view follows append offsets only while the local interface is asking for them.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
import time
from collections import OrderedDict, deque
from pathlib import Path

import adapters
import source_paths
from activity_signals import ActivitySignals
from signal_records import SignalRecords
from antigravity_signals import AntigravitySignals

LOG_SOURCES = ("Codex", "Claude Code")
SOURCES = (*LOG_SOURCES, "Antigravity")
DISCOVERY_INTERVAL = 8
HOT_AGE = 300
BASELINE_BYTES = 512 * 1024
MAX_LINE = 2 * 1024 * 1024
POLL_BUDGET = 8 * 1024 * 1024
# A new Codex fork can include megabytes of copied context ahead of its
# first usage record. Bound the extra I/O separately from metering data.
SKIP_BUDGET = 32 * 1024 * 1024
FILE_SKIP_LIMIT = 16 * 1024 * 1024
READ_CHUNK = 128 * 1024
SEEN_LIMIT = 32768


class _DirectoryWatch:
    """One recursive Windows notification per log root, for names only."""
    def __init__(self, roots):
        self.handles = []
        if os.name != "nt" or not 0 < len(roots) <= 8:
            return
        import ctypes
        self.kernel = ctypes.windll.kernel32
        start = self.kernel.FindFirstChangeNotificationW
        start.argtypes = ctypes.c_wchar_p, ctypes.c_int, ctypes.c_uint
        start.restype = ctypes.c_void_p
        for root in roots:
            # FILE_NOTIFY_CHANGE_FILE_NAME | FILE_NOTIFY_CHANGE_DIR_NAME
            handle = start(str(root), True, 0x03)
            if handle == ctypes.c_void_p(-1).value:
                self.close()  # If any root is unsupported, enumerate as usual.
                return
            self.handles.append(ctypes.c_void_p(handle))

    def unchanged(self):
        if not self.handles:
            return False
        for handle in self.handles:
            status = self.kernel.WaitForSingleObject(handle, 0)
            if status == 258:  # WAIT_TIMEOUT
                continue
            if status != 0 or not self.kernel.FindNextChangeNotification(handle):
                self.close()
            return False
        return True

    def close(self):
        while self.handles:
            self.kernel.FindCloseChangeNotification(self.handles.pop())

    def __del__(self):
        self.close()


def default_roots(directory):
    codex = Path(os.environ.get("CODEX_HOME") or Path.home()/".codex")
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home()/".claude")
    roots = {"Codex": [codex/"sessions"], "Claude Code": [claude/"projects"],
             "Antigravity": list(adapters.antigravity_roots())}
    for source, paths in source_paths.read_roots(directory).items():
        if source not in roots:
            continue
        for name in paths:
            path = Path(name)
            if source == "Antigravity":
                roots[source].append(path)
                continue
            child = path / ("sessions" if source == "Codex" else "projects")
            roots[source].append(child if child.is_dir() else path)
    return roots


def _seconds(value):
    try:
        return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (OverflowError, ValueError, OSError):
        return None


class CodexState:
    """Remember turn attribution, one cumulative baseline, and unmatched reports."""
    def __init__(self, path):
        self.owner = path.stem
        self.parent = self.turn = self.model = ""
        self.have_header = False
        self.fresh_session = False
        self.previous = {}
        self.pending = deque(maxlen=256)
        self.legacy = deque(maxlen=256)
        self.fork_time = None

    def parse(self, r, start_after):
        p = r.get("payload")
        if not isinstance(p, dict):
            return
        kind = r.get("type")
        if kind == "session_meta":
            owner = p.get("id") or p.get("session_id") or self.owner
            if not self.have_header:
                self.owner = owner
                self.parent = p.get("forked_from_id") or ""
                self.fork_time = _seconds(p.get("timestamp"))
                self.fresh_session = (not self.parent and start_after is not None
                                      and (self.fork_time or 0) >= start_after)
                self.model = p.get("model") or self.model
                self.have_header = True
            return
        if kind == "turn_context":
            self.model = p.get("model") or self.model
            self.turn = p.get("turn_id") or ""
            return
        stamp = r.get("timestamp")
        if kind == "token_usage_record":
            raw = p.get("usage")
            if not isinstance(raw, dict) or not raw:
                return
            owner = p.get("thread_id") or self.owner
            if self.parent and owner != self.owner:
                return
            turn = p.get("turn_id") or self.turn
            uid = (adapters._key("codex-response", p["response_id"]) if p.get("response_id")
                   else adapters._key("codex-measured", owner, turn, adapters._stamp(stamp), sorted(raw.items())))
            if any(key == uid for key, *_ in self.pending):
                return
            event = adapters._codex_event(raw, stamp, p.get("model") or self.model, "", owner, uid, True, "")
            if not event:
                return
            signature = (owner, turn, adapters._usage_signature(raw))
            alias = None
            for candidate in self.legacy:
                if candidate[0] == signature:
                    alias = candidate[1]
                    self.legacy.remove(candidate)
                    break
            if not alias:
                self.pending.append((uid, raw, p.get("thread_token_usage"), turn))
            return event, alias

        if kind != "event_msg" or p.get("type") != "token_count":
            return
        info = p.get("info")
        if not isinstance(info, dict):
            return
        cumulative = info.get("total_token_usage")
        raw = info.get("last_token_usage")
        single = isinstance(raw, dict) and bool(raw)
        previous = self.previous
        delta = {}
        if isinstance(cumulative, dict) and cumulative:
            if cumulative == previous:
                return
            self.previous = cumulative
            delta = adapters._snapshot_delta(cumulative, previous)
        else:
            cumulative = {}
        recent = [(key, usage, total) for key, usage, total, turn in self.pending
                  if not turn or not self.turn or turn == self.turn]
        self.pending.clear()
        if not single:
            # A log may start mid-conversation. The first cumulative snapshot
            # alone cannot establish how much was added since monitoring began.
            if not delta or (not previous and (not self.fresh_session or recent)):
                return
            raw = delta
        if not raw:
            return
        if recent:
            if any(adapters._usage_signature(u) == adapters._usage_signature(raw) or
                   all(u.get(k) == v for k, v in raw.items()) or (cumulative and cumulative == total)
                   for _, u, total in recent):
                return
            if delta:
                residual = adapters._subtract_native(delta, [u for _, u, _ in recent])
                if residual is not None and residual.get("total_tokens") == 0:
                    return
                if not single:
                    raw = residual
                    if not raw:
                        return
        if self.parent and self.fork_time and (_seconds(stamp) or 0) < self.fork_time:
            return
        uid = adapters._key("codex", self.turn or self.owner, adapters._stamp(stamp), sorted((cumulative or raw).items()))
        event = adapters._codex_event(raw, stamp, info.get("model") or p.get("model") or self.model,
                                      "", self.owner, uid, single, "")
        if event:
            self.legacy.append(((self.owner, self.turn, adapters._usage_signature(raw)), uid))
            return event, None


def _skip_live(prefix):
    if not adapters._codex_ignored(prefix):
        return False
    event = adapters._PAYLOAD_TYPE.search(prefix)
    if not event:
        return True
    if event[1] == b"function_call":
        return b"request_user_input" not in prefix
    if event[1] == b"message":
        # Keep the small structured reply, not arbitrary messages/images.
        # SignalRecords checks the sender, envelope and question ID.
        return b"<send_user_message_question_reply>" not in prefix
    if event[1] == b"item_completed":
        return b"AgentMessage" not in prefix and b"UserMessage" not in prefix
    return event[1] not in (b"task_started", b"task_complete", b"turn_aborted", b"user_message")


class Cursor:
    def __init__(self, source, path, stat, offset):
        self.source = source
        self.path = path
        self.offset = offset
        self.mtime_ns = stat.st_mtime_ns
        self.identity = (stat.st_dev, stat.st_ino)
        self.initialized = offset == 0
        self.baselined = False
        self.codex = CodexState(path) if source == "Codex" else None
        self.records = SignalRecords()
        self.line = bytearray()
        self.discard = False
        self.anchor = b""

    def decode(self, line, start_after, signals=None):
        skip = _skip_live if signals is not None else adapters._codex_ignored
        if not line.strip() or (self.codex and skip(line[:1024])):
            return
        obj = json.loads(line)
        if not isinstance(obj, dict):
            return
        if signals is not None or obj.get("type") == "session_meta":
            owner = self.codex.owner if self.codex else self.path.stem
            model = self.codex.model if self.codex else ""
            for event in self.records.parse(obj, self.source, owner, model):
                if signals is not None and not (self.codex and self.codex.parent and
                                                event[2] < (self.codex.fork_time or 0)):
                    signals.observe(self.source, *event)
        if self.codex:
            return self.codex.parse(obj, start_after)
        event = adapters.claude_metering_record(obj, self.path)
        return (event, None) if event else None


class LiveUsage:
    def __init__(self, directory, *, roots=None, clock=time.time, monotonic=time.monotonic, on_usage=None):
        self.on_usage = on_usage
        self.directory = Path(directory)
        self.config = roots
        self.clock = clock
        self.mono = monotonic
        self.lock = threading.Lock()
        self._clear()

    def _clear(self):
        if getattr(self, "_watch", None):
            self._watch.close()
        self._watch = None
        self.started = None
        self.last_poll = None
        self.discovery = None
        self.files = {}
        self.hot = set()
        self.known_dirs = set()
        self.roots = {}
        self.seen = OrderedDict()
        self.history = OrderedDict()
        self.partial = False
        self.bytes_read = 0
        self.rotation = 0
        self.ag = adapters.AntigravityTail()
        self.ag_signals = AntigravitySignals()
        self.signals = ActivitySignals()
        self.changed = set()

    def stop(self):
        with self.lock:
            self._clear()

    def _discover(self, now, first):
        """Inventory metadata occasionally. Closed historical logs are never decoded."""
        self.roots = self.config if self.config is not None else default_roots(self.directory)
        present = set()
        known_dirs = set()
        direct_files = set()
        # Arm before the walk so files created during discovery remain visible.
        if self._watch:
            self._watch.close()
        self._watch = _DirectoryWatch({Path(p) for source in LOG_SOURCES
                                       for p in self.roots.get(source, []) if Path(p).is_dir()})
        for source in LOG_SOURCES:
            for root in self.roots.get(source, []):
                root = Path(root)
                if root.is_file():
                    if root.suffix.lower() == ".jsonl":
                        present.add((source, root))
                        direct_files.add((source, root))
                    continue
                for folder, dirs, names in os.walk(root):
                    directory = Path(folder)
                    known_dirs.add((source, directory))
                    dirs[:] = [d for d in dirs if d != "archived_sessions"]
                    for name in names:
                        if name.endswith(".jsonl"):
                            present.add((source, directory/name))
        for source, path in present:
            try:
                stat = path.stat()
                if (source, path) not in self.files:
                    self.files[source, path] = Cursor(source, path, stat, stat.st_size if first else 0)
                    self.files[source, path].baselined = first
                    if first and stat.st_size and now-stat.st_mtime < HOT_AGE:
                        cursor = self.files[source, path]
                        with path.open("rb") as raw:
                            raw.seek(max(0, cursor.offset-32))
                            cursor.anchor = raw.read(min(32, cursor.offset))
                cursor = self.files[source, path]
                if ((source, path) in direct_files or now-stat.st_mtime < HOT_AGE
                        or stat.st_size != cursor.offset or stat.st_mtime_ns != cursor.mtime_ns):
                    self.hot.add((source, path))
                else:
                    self.hot.discard((source, path))
            except OSError:
                continue
        for key in self.files.keys()-present:
            del self.files[key]
            self.hot.discard(key)
        self.known_dirs = known_dirs
        self.discovery = self.mono()

    def _discover_changes(self):
        # Appending to an existing file need not change its directory's mtime.
        # Windows directory listings can keep a stale size while the writer
        # holds its handle open, even after the bytes are readable.
        if self._watch.unchanged():
            # Even a cold session can resume with its writer still open. Check
            # file sizes directly every second; _tail already checks hot files.
            for key, cursor in self.files.items():
                if key in self.hot:
                    continue
                try:
                    stat = cursor.path.stat()
                except OSError:
                    continue
                if stat.st_size != cursor.offset or stat.st_mtime_ns != cursor.mtime_ns:
                    self.hot.add(key)
            return
        pending = list(self.known_dirs)
        while pending:
            source, folder = pending.pop()
            try:
                with os.scandir(folder) as entries:
                    for entry in entries:
                        try:
                            key = (source, Path(entry.path))
                            if entry.is_dir(follow_symlinks=False):
                                if (entry.name != "archived_sessions" and key not in self.known_dirs
                                        and not os.path.isjunction(entry.path)):
                                    self.known_dirs.add(key)
                                    pending.append(key)
                                continue
                            if not entry.name.endswith(".jsonl") or key in self.hot:
                                continue
                            cursor = self.files.get(key)
                            if cursor is None:
                                self.files[key] = Cursor(source, key[1], key[1].stat(), 0)
                            else:
                                stat = key[1].stat() if os.name == "nt" else entry.stat()
                                if stat.st_size == cursor.offset and stat.st_mtime_ns == cursor.mtime_ns:
                                    continue
                            self.hot.add(key)
                        except OSError:
                            continue
            except OSError:
                continue

    def _remember(self, event, alias):
        uid, total = event["key"], event["total"]
        old = max(self.seen.get(uid, 0), self.seen.get(alias, 0))
        self.seen[uid] = max(old, total)
        self.seen.move_to_end(uid)
        if len(self.seen) > SEEN_LIMIT:
            self.seen.popitem(last=False)
        return max(0, total-old)

    def _record(self, bucket, source, path, event, added):
        model = event["model"]
        group = bucket.setdefault((source, model), [0, set()])
        group[0] += added
        group[1].add(event["session"])
        self.changed.add((source, path, model))

    def _consume(self, cursor, line, bucket):
        try:
            pair = cursor.decode(line, self.started if bucket is not None else None,
                                 self.signals if bucket is not None else None)
            if not pair:
                return
            event, alias = pair
            continuation = cursor.baselined and cursor.source == "Claude Code" and event["key"] in self.seen
            added = self._remember(event, alias)
            if bucket is not None and added and (continuation or (_seconds(event["ts"]) or 0) >= int(self.started)):
                self._record(bucket, cursor.source, cursor.path, event, added)
                if not cursor.records.ignored and not event.get("agent_id"):
                    self.signals.observe(cursor.source, event["session"], "usage",
                                         _seconds(event["ts"]), event["model"])
        except (ValueError, UnicodeError, KeyError, TypeError, OverflowError):
            self.partial = True

    def _prime(self, cursor, stream):
        end = cursor.offset
        # A turn may continue after Boost starts. Restore only bounded header/
        # tail state and any previous Claude reply high-water marks.
        start = max(0, end-BASELINE_BYTES)
        if start and cursor.codex:
            stream.seek(0)
            header = stream.readline(min(start, BASELINE_BYTES))
            if header.endswith(b"\n"):
                self._consume(cursor, header, None)
        stream.seek(start)
        old = stream.read(end-start)
        if start:
            old = old.partition(b"\n")[2]
        rows = old.split(b"\n")
        for row in rows[:-1]:
            self._consume(cursor, row, None)
        # An event straddling the start boundary belongs to the old partial
        # line. If fully buffered, establish its baseline on completion.
        cursor.discard = bool(rows[-1]) or (start > 0 and not old and not self._ends_in_lf(stream,end))
        stream.seek(max(0,end-32))
        cursor.anchor = stream.read(min(32,end))
        cursor.initialized = True

    @staticmethod
    def _ends_in_lf(stream, offset):
        stream.seek(offset-1)
        return stream.read(1) == b"\n"

    def _tail(self, key, bucket, budget, skip_budget):
        cursor = self.files[key]
        stat = cursor.path.stat()
        identity = (stat.st_dev, stat.st_ino)
        if cursor.identity != identity or stat.st_size < cursor.offset:
            cursor = self.files[key] = Cursor(*key, stat, 0)
        if stat.st_size == cursor.offset and stat.st_mtime_ns == cursor.mtime_ns:
            return 0, 0
        with cursor.path.open('rb') as stream:
            if cursor.anchor:
                stream.seek(cursor.offset-len(cursor.anchor))
                if stream.read(len(cursor.anchor)) != cursor.anchor:
                    cursor = self.files[key] = Cursor(*key, stat, 0)
            if not cursor.initialized:
                self._prime(cursor, stream)
            cursor.mtime_ns = stat.st_mtime_ns
            stream.seek(cursor.offset)
            read = skipped = 0
            while read - skipped < budget:
                remaining = budget - (read - skipped)
                if cursor.discard and cursor.codex:
                    remaining += skip_budget - skipped
                block = stream.readline(min(remaining, READ_CHUNK))
                if not block:
                    break
                read += len(block)
                cursor.anchor = (cursor.anchor[-32:] + block[-32:])[-32:]
                if not cursor.discard:
                    if len(cursor.line)+len(block) > MAX_LINE:
                        cursor.line.clear()
                        cursor.discard = True
                        self.partial = True
                    elif not cursor.line and cursor.codex and _skip_live(block[:1024]):
                        cursor.discard = True
                    else:
                        cursor.line.extend(block)
                if cursor.discard and cursor.codex:
                    skipped += min(len(block), skip_budget - skipped)
                if block.endswith(b"\n"):
                    if not cursor.discard:
                        self._consume(cursor, cursor.line, bucket)
                    cursor.line.clear()
                    cursor.discard = False
            cursor.offset += read
            self.bytes_read += read
            if cursor.offset < stat.st_size:
                self.partial = True
            else:
                cursor.baselined = True
            return read - skipped, skipped

    def sample(self):
        with self.lock:
            now, mono = self.clock(), self.mono()
            if self.last_poll is not None and mono-self.last_poll > 10:
                self._clear()  # a closed tab must not release idle-period usage on return
            first = self.started is None
            if first:
                self.started = now
            self.signals.started, self.signals.now = self.started, now
            self.last_poll = mono
            self.partial = False
            if first or mono-self.discovery >= DISCOVERY_INTERVAL:
                self._discover(now, first)
            else:
                self._discover_changes()
            second = int(now)
            observation = self.history.setdefault(second, {"usage": {}, "partial": False})
            budget = POLL_BUDGET
            skip_budget = SKIP_BUDGET
            if not first:
                paths = sorted(self.hot)
                start = self.rotation % len(paths) if paths else 0
                self.rotation += 1
                for key in paths[start:] + paths[:start]:
                    if budget <= 0:
                        self.partial = True
                        break
                    try:
                        consumed, skipped = self._tail(key, observation["usage"],
                            min(MAX_LINE, budget), min(FILE_SKIP_LIMIT, skip_budget))
                        budget -= consumed
                        skip_budget -= skipped
                    except (FileNotFoundError, NotADirectoryError):
                        self.hot.discard(key)
                    except OSError:
                        self.partial = True
            # Both observations use the same file revisions. Read explicit
            # transitions before the batch's usage fallback so an older step
            # isn't discarded just because its token report committed too.
            ag_usage = self.ag.poll(self.roots.get("Antigravity", []), self.started, first)
            for signal in self.ag_signals.poll(self.roots.get("Antigravity", []), now, first, files=self.ag.files):
                self.signals.observe("Antigravity", *signal)
            for event in ag_usage:
                added = self._remember(event, None)
                if added and (_seconds(event["ts"]) or 0) >= int(self.started):
                    self._record(observation["usage"], "Antigravity", event["_path"], event, added)
                    self.signals.observe("Antigravity", event["session"], "usage",
                                         _seconds(event["ts"]), event["model"])
            self.partial |= self.ag.partial
            if self.changed and self.on_usage:
                self.on_usage(self.changed)
            self.changed.clear()
            observation["partial"] |= self.partial
            for key in list(self.history):
                if key <= second-60 or key > second:
                    del self.history[key]
            points = []
            for stamp, observation in self.history.items():
                models = [{"model": model, "source": source, "tokens": count, "sessions": len(sessions)}
                          for (source, model), (count, sessions) in observation["usage"].items()]
                models.sort(key=lambda item: -item["tokens"])
                points.append({"second": stamp, "tokens": sum(v["tokens"] for v in models),
                               "models": models, "partial": observation["partial"]})
            return {"second": second, "started": int(self.started), "points": points, "sources": list(SOURCES if self.ag.watching else LOG_SOURCES),
                    "watching": len(self.hot) + self.ag.watching, "partial": self.partial,
                    "activity": self.signals.snapshot()}


class LiveMonitors:
    """Separate append cursors for windows that enable Boost at different times."""
    MAX_CLIENTS = 8
    IDLE_TTL = 30
    STREAM_TIMEOUT = 10

    def __init__(self, directory, *, roots=None, clock=time.time, monotonic=time.monotonic, on_usage=None):
        self.on_usage = on_usage
        self.directory = directory
        self.roots, self.clock, self.mono = roots, clock, monotonic
        self.condition = threading.Condition()
        self.clients = {}
        self.frames = {}
        # Late GETs from a closed subscription must not allocate another reader.
        self.closed = OrderedDict()

    @staticmethod
    def _id(value):
        if value in (None, "", "legacy"):
            return "legacy"
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{32}", value):
            raise ValueError("实时监控订阅编号无效")
        return value.lower()

    def _expire(self, now):
        self.clients = {key: entry for key, entry in self.clients.items()
                        if now-entry[0] < self.IDLE_TTL}
        while self.closed and now-next(iter(self.closed.values())) >= self.IDLE_TTL:
            self.closed.popitem(last=False)

    def _run(self, key, monitor):
        """Sample at wall-clock seconds even when WebView is briefly busy."""
        try:
            while True:
                with self.condition:
                    current = self.clients.get(key)
                    if (not current or current[1] is not monitor
                            or self.mono() - current[0] >= self.STREAM_TIMEOUT):
                        return
                frame = monitor.sample()
                with self.condition:
                    if monitor not in self.frames:
                        return
                    self.frames[monitor] = frame
                    self.condition.notify_all()
                    # Skip elapsed deadlines instead of replaying empty seconds.
                    delay = max(.02, frame["second"] + 1.05 - self.clock())
                    self.condition.wait_for(lambda: monitor not in self.frames, min(1.05, delay))
        finally:
            with self.condition:
                self.frames.pop(monitor, None)
                current = self.clients.get(key)
                if current and current[1] is monitor:
                    del self.clients[key]
                self.condition.notify_all()

    def sample(self, client_id=None, *, after=None):
        key = self._id(client_id)
        with self.condition:
            now = self.mono()
            self._expire(now)
            if key in self.closed:
                raise ValueError("此实时监控订阅已结束")
            current = self.clients.get(key)
            if current is None:
                if len(self.clients) >= self.MAX_CLIENTS:
                    raise ValueError("同时监控的窗口数已达上限")
                monitor = LiveUsage(self.directory, roots=self.roots, clock=self.clock, monotonic=self.mono, on_usage=self.on_usage)
            else:
                monitor = current[1]
            self.clients[key] = (now, monitor)
            if after is not None:
                if monitor not in self.frames:
                    self.frames[monitor] = None
                    threading.Thread(target=self._run, args=(key, monitor), daemon=True).start()
                def ready():
                    if monitor not in self.frames:
                        return True
                    frame = self.frames[monitor]
                    return frame is not None and frame["second"] != after
                if not self.condition.wait_for(ready, timeout=4):
                    raise TimeoutError("等待实时采样超时")
                if monitor not in self.frames:
                    raise ValueError("此实时监控订阅已结束")
                return self.frames[monitor]
        return monitor.sample()

    def stop(self, client_id=None):
        key = self._id(client_id)
        with self.condition:
            now = self.mono()
            self._expire(now)
            current = self.clients.pop(key, None)
            if current:
                self.frames.pop(current[1], None)
                self.condition.notify_all()
            if key != "legacy":
                self.closed[key] = now
                self.closed.move_to_end(key)
                if len(self.closed) > self.MAX_CLIENTS*8:
                    self.closed.popitem(last=False)
        return {"stopped": True}

    def shutdown(self):
        with self.condition:
            self.clients.clear()
            self.frames.clear()
            self.condition.notify_all()
