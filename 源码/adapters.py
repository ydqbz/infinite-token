"""Read local metering fields without saving prompts, responses or account credentials."""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
from collections import OrderedDict, deque
from pathlib import Path

from source_paths import selected_files


class NoMeasuredUsage(ValueError):
    """A recognized source contains activity without measured token counts."""


class UnsupportedFormat(ValueError):
    """The source has a format that cannot be interpreted reliably."""


def _root(env, default):
    return Path(os.environ.get(env) or default).expanduser()


def antigravity_roots():
    home = _root("GEMINI_CLI_HOME", Path.home() / ".gemini")
    return [home / "antigravity", home / "antigravity-cli"]


def discover():
    home = Path.home()
    codex = _root("CODEX_HOME", home / ".codex")
    claude = _root("CLAUDE_CONFIG_DIR", home / ".claude")
    found = {"Codex": [], "Claude Code": [], "Antigravity": []}
    for folder in (codex / "sessions", codex / "archived_sessions"):
        for path in folder.rglob("*.jsonl*"):
            if path.name.endswith((".jsonl", ".jsonl.zst")):
                found["Codex"].append(path)
    found["Claude Code"] = list((claude / "projects").rglob("*.jsonl"))
    for folder in antigravity_roots():
        found["Antigravity"].extend(selected_files("Antigravity", folder))
    return found


_NOTES = {
    "Codex": "扫描本机活跃和归档会话，读取JSONL及Zstandard压缩记录。模型按使用事件和当时的会话上下文识别。",
    "Claude Code": "读取本机项目和子代理日志，以回复ID去重，区分普通输入、缓存读取、缓存写入及输出。",
    "Antigravity": "读取App和CLI的本地计量记录，必要时核对同一响应的完成时间。仅有模型名或配额、缺少Token的请求不计费。",
}


def source_note(source):
    return _NOTES.get(source, "")


def related_files(source, path):
    """Additional inputs affecting a primary file, for incremental scanning."""
    path = Path(path)
    if source != "Antigravity":
        return []
    if path.suffix == ".db":
        logs = path.parents[1] / "brain" / path.stem / ".system_generated" / "logs"
        candidates = [Path(str(path) + "-wal")]
    else:
        logs = path.parent
        candidates = []
    candidates.extend((logs / "transcript_full.jsonl", logs / "transcript.jsonl"))
    return [candidate for candidate in candidates if candidate != path and candidate.is_file()]


@contextlib.contextmanager
def _stream(path):
    if path.suffix not in (".zst",".zstd"):
        # Large JSONL records often contain multi-megabyte tool output. Avoid
        # thousands of small system reads on the initial sequential pass.
        with path.open("rb", buffering=128*1024) as stream:
            yield stream
        return
    try:
        from compression import zstd
    except ImportError:
        zstd = None
    if zstd is not None:
        with zstd.open(path, "rb") as stream:
            yield stream
        return
    try:
        import zstandard
    except ImportError:
        zstandard = None
    if zstandard is not None:
        with path.open("rb") as raw:
            with zstandard.ZstdDecompressor().stream_reader(raw, read_across_frames=True) as reader:
                with io.BufferedReader(reader, 256 * 1024) as stream:
                    yield stream
        return
    program = shutil.which("zstd")
    if not program:
        raise UnsupportedFormat("缺少Zstandard解码组件")
    with subprocess.Popen(
        [program, "-dc", "--", str(path)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as process:
        try:
            yield process.stdout
        finally:
            process.stdout.close()
        if process.wait():
            raise UnsupportedFormat("Zstandard文件解码未完成")


_TOP_TYPE = re.compile(rb'"type"\s*:\s*"([^"]+)"')
_PAYLOAD_TYPE = re.compile(rb'"payload"\s*:\s*\{\s*"type"\s*:\s*"([^"]+)"')


def _codex_ignored(prefix):
    top = _TOP_TYPE.search(prefix.partition(b'"payload"')[0])
    if top is None:
        return False
    if top[1] == b"event_msg":
        payload = _PAYLOAD_TYPE.search(prefix)
        return payload is not None and payload[1] != b"token_count"
    return top[1] not in (b"session_meta", b"turn_context", b"token_usage_record")


def _records(path, is_codex=False, *, opened=None, cursor=None):
    with (_stream(path) if opened is None else contextlib.nullcontext(opened)) as stream:
        while head := stream.readline(1024):
            if not head.strip():
                continue
            ignore = is_codex and _codex_ignored(head)
            if ignore:
                # A single screenshot or inline tool result can span many MiB.
                start = stream.tell() - len(head) if cursor and not head.endswith(b"\n") else None
                while not head.endswith(b"\n"):
                    head = stream.readline(256 * 1024)
                    if not head:
                        if cursor:
                            cursor.partial = start
                        return
                continue
            if not head.endswith(b"\n") and len(head) == 1024:
                head += stream.readline()
            try:
                record = json.loads(head)
            except (ValueError, UnicodeDecodeError) as exc:
                if not head.endswith(b"\n") and path.suffix == ".jsonl":
                    if cursor:
                        cursor.partial = stream.tell() - len(head)
                    return  # an active append may end halfway through the final line
                raise UnsupportedFormat("用量日志包含无效JSON行") from exc
            if isinstance(record, dict):
                yield record


def _integer(value):
    return type(value) is int and 0 <= value <= 2**63 - 1


def _stamp(value):
    try:
        stamp = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            raise ValueError
    except (ValueError, OverflowError) as exc:
        raise UnsupportedFormat("计量事件缺少带时区的时间") from exc
    return stamp.astimezone(dt.timezone.utc).isoformat()


def _key(*parts):
    data = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


def _row(ts, model, project, session, key, **counts):
    return dict(ts=_stamp(ts), model=model or "未知模型", project=project or "",
                session=session or "", key=key, **counts)


def _snapshot_delta(current, previous):
    """A lower total starts a new epoch. Individual field regressions are unknown."""
    total = current.get("total_tokens")
    prior_total = previous.get("total_tokens")
    if _integer(total) and _integer(prior_total) and total < prior_total:
        return dict(current)
    return {
        k: v - previous.get(k, 0)
        for k, v in current.items()
        if _integer(v) and _integer(previous.get(k, 0)) and v >= previous.get(k, 0)
    }


def _codex_event(raw, ts, model, project, owner, key, single, detail):
    input_all = raw.get("input_tokens")
    output = raw.get("output_tokens")
    cached = raw.get("cached_input_tokens", raw.get("cache_read_input_tokens", 0))
    write = raw.get("cache_write_input_tokens", raw.get("cache_creation_input_tokens", 0))
    supplied_total = raw.get("total_tokens")
    parts_ok = all(_integer(v) for v in (input_all, output, cached, write))
    if supplied_total is not None and not _integer(supplied_total):
        raise UnsupportedFormat("Codex总量字段格式未知")
    total = supplied_total if supplied_total is not None else (
        input_all + output if parts_ok else None)
    if total is None:
        raise UnsupportedFormat("Codex缺少可核验的Token总量")
    if total == 0:
        return None
    complete = parts_ok and cached + write <= input_all and total == input_all + output
    return _row(ts, model, project, owner, key,
                input=input_all-cached-write if complete else None, cached=cached, output=output,
                unknown_write=write, write5=0, write1h=0, total=total, complete=complete,
                single_request=single, detail=detail)


def _usage_signature(usage):
    return (usage.get("input_tokens"), usage.get("output_tokens"), usage.get("total_tokens"),
            usage.get("cached_input_tokens",usage.get("cache_read_input_tokens",0)),
            usage.get("cache_write_input_tokens",usage.get("cache_creation_input_tokens",0)),
            usage.get("reasoning_output_tokens",0))


def _subtract_native(delta, native):
    # Only subtract native calls from an aggregate when every reported count
    # supports that subtraction. A partial file or reset can otherwise go negative.
    result = dict(delta)
    for usage in native:
        for k in result:
            if not _integer(result[k]) or not _integer(usage.get(k,0)):
                return None
            result[k] -= usage.get(k,0)
            if result[k] < 0:
                return None
    return result


class CodexPairs(dict):
    def __init__(self):
        super().__init__()
        # Native responses already accounted for by a following report or
        # cumulative interval cannot also replace an earlier summary.
        self.consumed = set()
        self.assigned = set()

    def __setitem__(self, summary, native):
        self.assigned.add((native, summary[1]))
        super().__setitem__(summary, native)


class ReplayCodex(Exception):
    """A following report changed a tentative reverse-order assignment."""


class AppendCheckpoint:
    """Resume a local JSONL only when the file and sampled prefix still match."""
    def __init__(self):
        self.identity = None
        self.size = self.offset = 0
        self.partial = None
        self.context = None
        self.resumed = False

    @staticmethod
    def identity_for(stat):
        return stat.st_dev, stat.st_ino, getattr(stat, "st_birthtime_ns", None)

    @staticmethod
    def _fingerprint(stream, size):
        # Detect rewrites even when a producer truncates and regrows the file
        # between samples. Keep hashes, not the actual bytes of a conversation.
        h = hashlib.sha256()
        for start in sorted({0, max(size // 2 - 2048, 0), max(size - 4096, 0)}):
            stream.seek(start)
            h.update(stream.read(min(size - start, 4096)))
        return h.digest()

    def begin(self, stream):
        stat = os.fstat(stream.fileno())
        identity = self.identity_for(stat)
        if not (self.identity == identity and stat.st_ino and stat.st_size > self.size
                and stat.st_mtime_ns >= self.mtime
                and self.fingerprint == self._fingerprint(stream, self.size)):
            self.__init__()
        self.identity = identity
        self.resumed = self.offset > 0
        self.partial = None
        stream.seek(self.offset)

    def finish(self, stream, path):
        size = stream.tell()
        stat = path.stat()
        if self.identity != self.identity_for(stat) or stat.st_size < size:
            raise OSError("用量文件已替换或截断，等待重新读取")
        self.size = size
        self.mtime = stat.st_mtime_ns
        self.offset = size if self.partial is None else self.partial
        self.fingerprint = self._fingerprint(stream, size)


class CodexCursor(AppendCheckpoint):
    """In-process usage checkpoint. Never store log text."""
    def __init__(self):
        super().__init__()
        self.emitted = set()
        self.pending = []
        self.signatures = {}
        self.unpaired = {}
        self.tentative = set()


def _codex(path, paired=None, cursor=None):
    with _stream(path) as stream:
        if cursor:
            cursor.begin(stream)
        records = _records(path, is_codex=True, opened=stream, cursor=cursor)
        yield from _codex_rows(path, records, paired, cursor)
        if cursor:
            cursor.finish(stream, path)


def _codex_rows(path, records, paired, cursor):
    previous = {}
    session = path.name.split(".jsonl")[0]
    model = project = turn = ""
    fork_parent = fork_time = ""
    detail = "Codex"
    initialized = False
    replay_end = 0
    in_parent_replay = False
    if cursor and cursor.context:
        (previous, session, model, project, turn, fork_parent, fork_time,
         detail, initialized, replay_end, in_parent_replay) = cursor.context
    emitted_native = cursor.emitted if cursor else set()
    pending = cursor.pending if cursor else []
    # A report can precede the matching provider record. Retain only counts
    # and attribution fields, never response content, for that reverse order.
    legacy = []
    native_signatures = cursor.signatures if cursor else {}
    new_signatures = set()

    def consume(key, scope, used):
        if cursor and key in cursor.tentative:
            # At the last EOF this native response looked like the matching
            # half of an earlier summary. Re-evaluate the whole file once,
            # with the new evidence, before committing either representation.
            raise ReplayCodex()
        native_signatures[(scope,_usage_signature(used))].pop(key,None)
        if isinstance(paired, CodexPairs):
            paired.consumed.add((key, scope[0]))

    for record in records:
        p = record.get("payload")
        if not isinstance(p, dict):
            continue
        kind = record.get("type")
        if kind == "session_meta":
            if initialized and (p.get("id") or p.get("session_id")) != session:
                in_parent_replay = bool(fork_parent and (p.get("id") or p.get("session_id")) == fork_parent)
                continue  # a fork can embed a verbatim copy of its parent's header
            initialized = True
            session = p.get("id") or p.get("session_id") or session
            fork_parent = p.get("forked_from_id") or ""
            fork_time = _stamp(p["timestamp"]) if fork_parent and p.get("timestamp") else ""
            replay_end = p.get("subagent_history_start_ordinal") or 0
            project = p.get("cwd") or project
            model = p.get("model") or model
            originator = str(p.get("originator") or "").lower()
            if "desktop" in originator:
                detail = "Codex Desktop"
            elif p.get("source") == "cli":
                detail = "Codex CLI"
            elif p.get("source") == "vscode":
                detail = "Codex IDE"
            continue
        ordinal = record.get("ordinal")
        if in_parent_replay:
            if kind == "token_usage_record" and p.get("thread_id") == session:
                in_parent_replay = False
            elif _integer(ordinal) and _integer(replay_end) and ordinal < replay_end:
                continue
            else:
                in_parent_replay = False
        if kind == "turn_context":
            model = p.get("model") or model
            project = p.get("cwd") or project
            turn = p.get("turn_id") or ""
            continue
        if kind == "token_usage_record":
            usage = p.get("usage")
            if not isinstance(usage,dict) or not usage:
                continue
            owner = p.get("thread_id") or session
            if fork_parent and owner != session:
                continue  # copied metadata can have a rewritten timestamp
            measured_turn = p.get("turn_id") or turn
            ts = record.get("timestamp")
            response = p.get("response_id")
            key = (_key("codex-response",response) if response else
                   _key("codex-measured",owner,measured_turn,_stamp(ts),sorted(usage.items())))
            if key in emitted_native:
                continue
            row = _codex_event(usage,ts,p.get("model") or model,project,owner,key,True,detail)
            if row is not None:
                emitted_native.add(key)
                scope = (owner, measured_turn)
                signature = (scope,_usage_signature(usage))
                # Equal counts can occur several times in a turn. Always
                # assign responses in file order, independent of chunking.
                native_signatures.setdefault(signature,OrderedDict())[key] = None
                if cursor and signature in cursor.unpaired:
                    new_signatures.add(signature)
                pending.append((key,scope,usage,p.get("thread_token_usage")))
                yield row
            continue
        if kind != "event_msg" or p.get("type") != "token_count":
            continue
        info = p.get("info")
        if not isinstance(info, dict):
            continue
        raw = info.get("last_token_usage")
        single = isinstance(raw, dict) and bool(raw)
        cumulative = info.get("total_token_usage")
        if not isinstance(cumulative,dict):
            cumulative = {}
        delta = {}
        if cumulative:
            if cumulative == previous:
                continue
            first_snapshot = not previous
            total_decreased = (
                _integer(previous.get("total_tokens")) and _integer(cumulative.get("total_tokens"))
                and cumulative["total_tokens"] < previous["total_tokens"]
            )
            inconsistent = not total_decreased and any(
                _integer(v) and _integer(previous.get(k)) and v < previous[k]
                for k, v in cumulative.items()
            )
            delta = _snapshot_delta(cumulative,previous)
            if not single:
                raw = delta
            previous = cumulative
        if not isinstance(raw,dict) or not raw:
            continue
        ts = record.get("timestamp")
        utc = _stamp(ts)
        owner = fork_parent if fork_parent and fork_time and utc < fork_time else session
        scope = (owner, turn)
        # Keep identical counts from different turns independent. Some older
        # producers omit the turn entirely, so preserve their in-file fallback.
        recent = [item for item in pending if item[1][0] == owner and
                  (not turn or not item[1][1] or turn == item[1][1])]
        pending = []
        summary_key = _key("codex", turn or owner, utc, sorted((cumulative or raw).items()))
        if recent:
            # If this last-call record matches a native response, consume just
            # that response. Other native responses in the interval still stand.
            matches = [item for item in recent if
                       _usage_signature(item[2]) == _usage_signature(raw) or
                       (raw.get("total_tokens") is not None and
                        all(item[2].get(k) == value for k,value in raw.items())) or
                       (cumulative and item[3] == cumulative)]
            if matches:
                key, used_scope, used, _ = matches[-1]
                consume(key, used_scope, used)
                if paired is not None and used_scope == scope and _usage_signature(used) == _usage_signature(raw):
                    paired[summary_key, owner] = key
                continue
            if delta and single:
                remaining = _subtract_native(delta, [item[2] for item in recent])
                if remaining is not None and remaining.get("total_tokens") == 0:
                    # The total interval is fully explained by the native calls.
                    # A disagreeing last-call summary cannot be an additional charge.
                    for key, used_scope, used, _ in recent:
                        consume(key, used_scope, used)
                    continue
            # In mixed-format files some calls only have a legacy record. A
            # cumulative interval proves the residual even when native and
            # legacy records appear next to each other.
            if not single and delta:
                if first_snapshot:
                    # A sliced rollout may begin with an already large cumulative
                    # total. Its earlier calls have neither dates nor ownership here.
                    continue
                residual = _subtract_native(delta,[item[2] for item in recent])
                if residual is None:
                    continue
                raw = residual
                for key, used_scope, used, _ in recent:
                    consume(key, used_scope, used)
        row = _codex_event(raw,ts,info.get("model") or p.get("model") or model,project,owner,
                           summary_key,single,detail)
        if row is not None:
            if not single and inconsistent:
                row["complete"] = False
            legacy.append((row,(scope,_usage_signature(raw))))
    if cursor:
        cursor.context = (previous, session, model, project, turn, fork_parent, fork_time,
                          detail, initialized, replay_end, in_parent_replay)
        cursor.pending = pending
        pending_keys = {item[0] for item in pending}
        cursor.tentative.intersection_update(pending_keys)
        # Direct matches in the new batch take precedence. Give any remaining
        # native responses to older unpaired summaries before newer ones.
        for signature in new_signatures:
            available = native_signatures[signature]
            earlier = cursor.unpaired[signature]
            while available and earlier:
                summary = earlier.popleft()
                native, _ = available.popitem(last=False)
                if native in pending_keys:
                    cursor.tentative.add(native)
                if paired is not None:
                    paired[summary] = native
            if not earlier:
                del cursor.unpaired[signature]
    for row, signature in legacy:
        matching = native_signatures.get(signature)
        if matching:
            native_key, _ = matching.popitem(last=False)
            if cursor and native_key in pending_keys:
                cursor.tentative.add(native_key)
            if paired is not None:
                paired[row["key"], row["session"]] = native_key
        else:
            if cursor:
                cursor.unpaired.setdefault(signature, deque()).append((row["key"], row["session"]))
            yield row


def claude_metering_record(r, path):
    msg = r.get("message")
    if r.get("type") != "assistant" or not isinstance(msg, dict):
        return None
    usage = msg.get("usage")
    if not isinstance(usage, dict):
        return None
    input_count = usage.get("input_tokens")
    output = usage.get("output_tokens")
    cached = usage.get("cache_read_input_tokens", 0)
    split = usage.get("cache_creation")
    malformed_split = split is not None and not isinstance(split, dict)
    if split is None or malformed_split:
        split = {}
    write5 = split.get("ephemeral_5m_input_tokens", 0)
    write1h = split.get("ephemeral_1h_input_tokens", 0)
    known_ttl = sum(v for v in (write5,write1h) if _integer(v))
    written = usage.get("cache_creation_input_tokens", known_ttl)
    known_written = max(written, known_ttl) if _integer(written) else known_ttl
    known = known_written + sum(v for v in (input_count,output,cached) if _integer(v))
    complete = (not malformed_split and _integer(written) and written >= known_ttl
                and all(_integer(v) for v in (input_count,output,cached,write5,write1h)))
    reported = usage.get("total_tokens")
    total = reported if _integer(reported) and reported >= known else known
    if reported is not None:
        complete = complete and reported == known
    if not total:
        return None
    parent = r.get("sessionId") or path.stem
    agent = r.get("agentId") if r.get("isSidechain") else None
    session = f"{parent}/agent-{agent}" if agent else parent
    ident = msg.get("id") or r.get("requestId") or r.get("uuid")
    key = _key("claude", ident) if ident else _key("claude", parent, r.get("timestamp"), usage)
    event = _row(r.get("timestamp"), msg.get("model"), r.get("cwd"), session, key,
                 input=input_count if _integer(input_count) else None,
                 cached=cached if _integer(cached) else None,
                 write5=write5 if _integer(write5) else None,
                 write1h=write1h if _integer(write1h) else None,
                 unknown_write=max(0,known_written-known_ttl),
                 output=output if _integer(output) else None, total=total,
                 complete=complete, single_request=True, detail="Claude Code")
    if not complete and not (_integer(reported) and reported >= known):
        event["total_is_lower_bound"] = True
    if agent:
        event.update(agent_id=agent, parent_session=parent)
    return event


def _claude(path):
    best = {}
    for r in _records(path):
        event = claude_metering_record(r, path)
        if event is None:
            continue
        key, total, complete = event['key'], event['total'], event['complete']
        old = best.get(key)
        if old is None or (total, complete) >= (old["total"],old["complete"]):
            best[key] = event
    yield from best.values()


def _varint(buf, i):
    value = 0
    for shift in range(0, 70, 7):
        if i >= len(buf):
            break
        byte = buf[i]
        i += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, i
    raise UnsupportedFormat("Antigravity元数据编码不完整")


def _wire(blob):
    """Decode only protobuf wire types used by the generation/metering records."""
    if not isinstance(blob, (bytes, memoryview)):
        return {}
    buf = memoryview(blob)
    i, fields = 0, {}
    while i < len(buf):
        key, i = _varint(buf,i)
        field, wire = divmod(key,8)
        if not field:
            raise UnsupportedFormat("无效的Antigravity元数据字段编号")
        if wire == 0:
            value, i = _varint(buf,i)
        elif wire in (1,2,5):
            if wire == 2:
                size, i = _varint(buf,i)
            else:
                size = 8 if wire == 1 else 4
            if size > len(buf)-i:
                raise UnsupportedFormat("Antigravity元数据长度不符")
            value = buf[i:i+size]
            i += size
        else:
            raise UnsupportedFormat("尚未识别的Antigravity元数据类型")
        fields[field] = value
    return fields


def _text(value):
    if not isinstance(value, memoryview) or len(value)>512:
        return ""
    try:
        return bytes(value).decode("utf-8")
    except UnicodeDecodeError:
        return ""


def _ag_time(stamp):
    seconds, nanos = stamp.get(1), stamp.get(2, 0)
    if (_integer(seconds) and 946684800 <= seconds < 7258118400
            and _integer(nanos) and nanos < 1_000_000_000):
        return seconds, nanos
    return None


def _ag_step_times(conn, *, recent=False):
    """Match a *completed* step to a generation by its entire usage submessage.

    Some App builds omit the original chat.9.4 timestamp. In those sessions
    steps.metadata.9 repeats chat.4 byte for byte, .35 repeats the response ID,
    and .7/.8/.32 contain the completion timestamp. Never join by row number,
    model enum or file mtime. Do not query the step payload.
    """
    columns = {row[1] for row in conn.execute("PRAGMA table_info(steps)")}
    if "metadata" not in columns:
        return {}
    query = "SELECT metadata FROM steps"
    if recent and "idx" in columns:
        query += " ORDER BY idx DESC LIMIT 512"
    times = {}
    for (metadata,) in conn.execute(query):
        try:
            step = _wire(metadata)
            raw = step.get(9)
            if not isinstance(raw, memoryview) or not raw:
                continue
            response = _wire(raw).get(11)
            if not _text(response) or step.get(35) != response:
                continue
            stamp = _ag_time(_wire(step.get(7)))
            if not stamp or stamp not in (_ag_time(_wire(step.get(8))), _ag_time(_wire(step.get(32)))):
                continue
            start = _ag_time(_wire(step.get(1)))
            if start and start > stamp:
                continue
            digest = hashlib.sha256(raw).digest()
            if times.setdefault(digest, stamp) != stamp:
                times[digest] = None  # Ambiguous, even if a third step matches.
        except UnsupportedFormat:
            continue  # Non-generation steps can use unrelated metadata layouts.
    return times


def _ag_open(path):
    return sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=.15)


_AG_DOCUMENTED_MODELS = (
    "gemini-4-hydrogen", "gemini-4-argon", "gemini-4-carbon", "gemini-4-neon",
    "gemini-3.6-flash", "gemini-3.8-flash", "gemini-3.1-pro-preview",
    "gemini-3-flash-preview", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
)
_AG_MODEL_SUFFIX_RE = re.compile(
    r"(?:models/)?(" + "|".join(map(re.escape, _AG_DOCUMENTED_MODELS)) + r")(?:-(?:low|medium|high|xhigh|extra))?"
)
_AG_DISPLAY_ALIASES = {
    "gemini 4 hydrogen": "gemini-4-hydrogen",
    "gemini 4 argon": "gemini-4-argon",
    "gemini 4 carbon": "gemini-4-carbon",
    "gemini 4 neon": "gemini-4-neon",
    "gemini 3.1 pro": "gemini-3.1-pro-preview",
    "gemini 3.1 pro preview": "gemini-3.1-pro-preview",
    "gemini 3 flash": "gemini-3-flash-preview",
    "gemini 3.6 flash": "gemini-3.6-flash",
    "gemini 3.8 flash": "gemini-3.8-flash",
    "claude sonnet 4.6": "claude-sonnet-4-6",
    "claude opus 4.6": "claude-opus-4-6",
    "claude sonnet 4.5": "claude-sonnet-4-5",
    "claude haiku 4.5": "claude-haiku-4-5",
}


def antigravity_model_id(model):
    # The App sometimes appends the thinking level to the transcript ID.
    # https://antigravity.google/docs/models/ and https://aistudio.google.com/models/hydrogen
    # Keep this local to Antigravity. Never strip an arbitrary model/version suffix.
    if not isinstance(model, str):
        return model
    match = _AG_MODEL_SUFFIX_RE.fullmatch(model)
    if match:
        return match[1]
    if model in ("claude-sonnet-4-6-thinking", "claude-opus-4-6-thinking"):
        return model.removesuffix("-thinking")
    cleaned = re.sub(r"\s*\((?:low|medium|high|xhigh|extra(?: high)?|thinking)\)\s*$", "", model.strip(), flags=re.I)
    if cleaned.lower() in _AG_DISPLAY_ALIASES:
        return _AG_DISPLAY_ALIASES[cleaned.lower()]
    return model


def _ag_model(chat):
    return antigravity_model_id(_text(chat.get(19)) or _text(chat.get(21)))


def antigravity_models(path):
    """Model hints for unmetered sessions. A hint is never a billable event."""
    path = Path(path)
    if path.suffix == ".db":
        with contextlib.closing(_ag_open(path)) as conn:
            return {name for (blob,) in conn.execute("SELECT data FROM gen_metadata")
                    if (name := _ag_model(_wire(_wire(blob).get(1))))}
    return {antigravity_model_id(name) for row in _records(path) if row.get("type") == "PLANNER_RESPONSE"
            and isinstance(name := row.get("model_id") or row.get("model"), str) and name}


def _antigravity_db(path, *, cursor=None):
    # Wire format reference: junhoyeo/tokscale, antigravity_cli.rs, revision
    # 292f84c4881560a3a77c492b2409b45fa56ac4a1. Field 1 is a model enum.
    detail = "Antigravity CLI" if "antigravity-cli" in path.parts else "Antigravity App"
    emitted = False
    missing_stamp = False
    with contextlib.closing(_ag_open(path)) as conn:
        step_times = None
        if cursor is None:
            records = conn.execute("SELECT idx, data FROM gen_metadata ORDER BY idx")
        elif cursor.index is None:
            # A cold database that resumed during Boost: read only its tail.
            records = conn.execute("""SELECT idx, data FROM gen_metadata WHERE idx >=
                                    (SELECT MIN(idx) FROM (SELECT idx FROM gen_metadata ORDER BY idx DESC LIMIT 64))
                                    ORDER BY idx""")
        elif cursor.waiting:
            args = [cursor.index, *cursor.waiting]
            markers = ",".join("?" for _ in cursor.waiting)
            records = conn.execute("SELECT idx, data FROM gen_metadata WHERE idx > ? OR idx IN (" +
                                   markers + ") ORDER BY idx LIMIT 64", args)
            cursor.waiting.clear()
        else:
            records = conn.execute("SELECT idx, data FROM gen_metadata WHERE idx > ? ORDER BY idx LIMIT 64", (cursor.index,))
        for idx, blob in records:
            if cursor is not None:
                cursor.read += 1
                if cursor.index is None or idx > cursor.index:
                    cursor.index = idx
            chat = _wire(_wire(blob).get(1))
            usage = _wire(chat.get(4))
            if not any(_integer(usage.get(k)) for k in (2,3,4,5,9,10)):
                if cursor is not None:
                    cursor.retry(idx)
                continue
            inputs, cached, written = (usage.get(k,0) for k in (2,5,4))
            if 3 not in usage and (9 in usage or 10 in usage):
                raise UnsupportedFormat("Antigravity用量结构缺少可验证的总输出字段")
            output = usage.get(3,0)
            if not all(_integer(v) for v in (inputs, cached, written, output)):
                raise UnsupportedFormat("Antigravity用量结构与已知版本不同")
            total = inputs + cached + written + output
            if not total:
                if cursor is not None:
                    cursor.retry(idx)
                continue
            if 9 in usage and 10 in usage and (
                not (_integer(usage[9]) and _integer(usage[10])) or usage[9] + usage[10] != output
            ):
                raise UnsupportedFormat("Antigravity输出用量分项不一致")
            stamp = _ag_time(_wire(_wire(chat.get(9)).get(4)))
            if not stamp:
                if step_times is None:
                    step_times = _ag_step_times(conn, recent=cursor is not None)
                stamp = step_times.get(hashlib.sha256(chat[4]).digest())
            if not stamp:
                if cursor is not None:
                    # The matching step may commit one transaction after generation.
                    cursor.retry(idx)
                    cursor.missing_stamp = True
                else:
                    missing_stamp = True
                continue
            seconds, nanos = stamp
            ts = dt.datetime.fromtimestamp(seconds, dt.timezone.utc).replace(microsecond=nanos // 1000).isoformat()
            model = _ag_model(chat)
            rid = _text(usage.get(11))
            key = _key("ag-response",rid) if rid else _key("ag-generation",path.stem,idx)
            emitted = True
            yield _row(ts,model,"",path.stem,key,input=inputs,cached=cached,output=output,
                       write5=0,write1h=0,unknown_write=written,total=total,
                       complete=True,single_request=True,detail=detail,has_response_id=bool(rid))
    if not emitted:
        if missing_stamp:
            raise UnsupportedFormat("有Antigravity用量但缺少可信的逐次生成时间")
        raise NoMeasuredUsage("会话数据库没有带用量的模型生成记录")


def _antigravity_transcript(path, *, records=None):
    session = path.parents[2].name if path.parent.name == "logs" and len(path.parents) >= 3 else path.parent.name
    detail = "Antigravity CLI" if "antigravity-cli" in path.parts else "Antigravity App"
    emitted = False
    for line, r in enumerate(_records(path) if records is None else records):
        if r.get("type") != "PLANNER_RESPONSE" or not any(
            k in r for k in ("input_tokens","output_tokens","cache_read_tokens","cache_write_tokens")
        ):
            continue
        counts = [r.get(k,0) for k in ("input_tokens","cache_read_tokens","output_tokens","cache_write_tokens")]
        if not all(_integer(v) for v in counts):
            raise UnsupportedFormat("Antigravity会话日志Token字段格式未知")
        total = sum(counts)
        if not total:
            continue
        stamp = r.get("created_at")
        step = r.get("step_index")
        key = (_key("ag-step",session,step) if _integer(step)
               else _key("ag-line",session,line,_stamp(stamp)))
        if r.get("response_id"):
            key = _key("ag-response",r["response_id"])
        emitted = True
        model = antigravity_model_id(r.get("model_id") or r.get("model"))
        yield _row(stamp,model if isinstance(model, str) else "","",session,key,input=counts[0],cached=counts[1],
                   output=counts[2],unknown_write=counts[3],write5=0,write1h=0,total=total,
                   complete="input_tokens" in r and "output_tokens" in r,
                   single_request=True,detail=detail,has_response_id=bool(r.get("response_id")))
    if not emitted:
        raise NoMeasuredUsage("会话日志未提供逐次生成Token")


def _antigravity(path):
    candidates = [path] + [p for p in related_files("Antigravity",path) if p.suffix == ".jsonl"]
    rows = {}
    error = None
    for candidate in candidates:
        parser = _antigravity_db if candidate.suffix == ".db" else _antigravity_transcript
        try:
            group = list(parser(candidate))
        except (NoMeasuredUsage, UnsupportedFormat, sqlite3.Error) as exc:
            if isinstance(exc,sqlite3.Error) and getattr(exc,"sqlite_errorcode",None) in (
                sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED
            ):
                raise
            if error is None or isinstance(error,NoMeasuredUsage):
                error = exc
            continue
        # A second representation may add rows only where response IDs prove
        # they are distinct. Never sum two stores simply because both exist.
        if rows:
            if not all(row["has_response_id"] for row in rows.values()):
                break
            group = [r for r in group if r["has_response_id"] and r["key"] not in rows]
        for row in group:
            previous = rows.get(row["key"])
            if previous is None or (row["complete"], row["total"]) > (
                previous["complete"], previous["total"]
            ):
                rows[row["key"]] = row
    if not rows and error:
        raise error
    yield from rows.values()


class _AgCursor:
    def __init__(self, stat):
        self.identity = stat.st_dev, stat.st_ino
        self.signature = None
        self.index = -1
        self.offset = 0
        self.pending = False
        self.missing_stamp = False
        self.waiting = set()

    def retry(self, idx):
        # The app may UPDATE a placeholder instead of appending a generation.
        # Retry only when this database/WAL changes, with bounded state.
        self.waiting.add(idx)
        if len(self.waiting) > 16:
            self.waiting.remove(min(self.waiting))

    def records(self, path):
        # Only for standalone JSONL exports; never combine a conversation's
        # live DB and transcript, which can describe the same request.
        with path.open("rb") as stream:
            stream.seek(self.offset)
            end = self.offset + 2*1024*1024
            while self.offset < end:
                line = stream.readline(2*1024*1024)
                if not line:
                    return
                if not line.endswith(b"\n"):
                    if len(line) == 2*1024*1024:
                        self.offset = stream.tell()
                        self.pending = True
                    return
                self.offset = stream.tell()
                obj = json.loads(line)
                if isinstance(obj, dict):
                    yield obj
            self.pending = True


class AntigravityTail:
    """One per Boost subscription; no SQLite connection or read lock held between polls."""
    def __init__(self):
        self.files = {}
        self.partial = False
        self.watching = 0

    def poll(self, roots, started, first):
        self.partial = False
        paths = set()
        for root in roots:
            try:
                paths.update(selected_files("Antigravity", Path(root)))
            except OSError:
                self.partial = True
        self.watching = len(paths)
        self.files = {path: cursor for path, cursor in self.files.items() if path in paths}
        events = []
        for path in paths:
            try:
                stat = path.stat()
                db = path.suffix == ".db"
                cursor = self.files.get(path)
                if (not cursor or cursor.identity != (stat.st_dev, stat.st_ino)
                        or stat.st_size < cursor.offset):
                    cursor = self.files[path] = _AgCursor(stat)
                signature = (stat.st_size, stat.st_mtime_ns)
                if db:
                    try:
                        wal = Path(str(path)+"-wal").stat()
                        signature += (wal.st_size, wal.st_mtime_ns)
                    except FileNotFoundError:
                        pass
                if first:
                    if not db:
                        cursor.offset = stat.st_size
                    elif max(signature[1::2]) / 1e9 < started-300:
                        cursor.index = None  # Don't open historical databases on activation.
                    else:
                        with contextlib.closing(_ag_open(path)) as conn:
                            tail = conn.execute("SELECT idx, data FROM gen_metadata ORDER BY idx DESC LIMIT 4").fetchall()
                            cursor.index = tail[0][0] if tail else -1
                            for idx, blob in tail:
                                chat = _wire(_wire(blob).get(1))
                                usage = _wire(chat.get(4))
                                if not any(_integer(usage.get(k)) for k in (2,3,4,5,9,10)):
                                    cursor.retry(idx)
                    cursor.signature = signature
                    continue
                if cursor.signature == signature:
                    continue
                cursor.pending, cursor.missing_stamp, cursor.read = False, False, 0
                rows = (_antigravity_db(path, cursor=cursor) if db else
                        _antigravity_transcript(path, records=cursor.records(path)))
                try:
                    for row in rows:
                        if dt.datetime.fromisoformat(row["ts"]).timestamp() >= int(started):
                            row["_path"] = path
                            events.append(row)
                except NoMeasuredUsage:
                    pass
                cursor.signature = None if cursor.read >= 64 or cursor.pending else signature
                self.partial |= cursor.pending or cursor.missing_stamp
            except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError):
                self.partial = True
        return events


def parse_file(source, path, *, paired=None, cursor=None):
    path = Path(path)
    if source == "Codex":
        return _codex(path, paired, cursor)
    if source == "Claude Code":
        return _claude(path)
    if source == "Antigravity":
        return _antigravity(path)
    raise UnsupportedFormat("未知用量来源")

