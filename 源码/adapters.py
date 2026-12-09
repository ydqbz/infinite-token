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
from pathlib import Path


class NoMeasuredUsage(ValueError):
    """A recognized source contains activity without measured token counts."""


class UnsupportedFormat(ValueError):
    """The source has a format that cannot be interpreted reliably."""


def _root(env, default):
    return Path(os.environ.get(env) or default).expanduser()


def discover():
    home = Path.home()
    codex = _root("CODEX_HOME", home / ".codex")
    claude = _root("CLAUDE_CONFIG_DIR", home / ".claude")
    gemini = _root("GEMINI_CLI_HOME", home / ".gemini")
    found = {"Codex": [], "Claude Code": [], "Antigravity": []}
    for folder in (codex / "sessions", codex / "archived_sessions"):
        for path in folder.rglob("*.jsonl*"):
            if path.name.endswith((".jsonl", ".jsonl.zst")):
                found["Codex"].append(path)
    found["Claude Code"] = list((claude / "projects").rglob("*.jsonl"))
    for folder in (gemini / "antigravity", gemini / "antigravity-cli"):
        # Each database represents one conversation. The transcript and its shards
        # may all repeat the same generation; use one source for each session.
        databases = list((folder / "conversations").glob("*.db"))
        ids = {p.stem for p in databases}
        found["Antigravity"].extend(databases)
        for folder_logs in (folder / "brain").glob("*/.system_generated/logs"):
            if folder_logs.parents[1].name in ids:
                continue
            for name in ("transcript_full.jsonl", "transcript.jsonl"):
                file = folder_logs / name
                if file.is_file():
                    found["Antigravity"].append(file)
                    break
    return found


_NOTES = {
    "Codex": "扫描本机活跃和归档会话，读取JSONL及Zstandard压缩记录。模型按使用事件和当时的会话上下文识别。",
    "Claude Code": "读取本机项目和子代理日志，以回复ID去重，区分普通输入、缓存读取、缓存写入及输出。",
    "Antigravity": "读取App和CLI的本地会话数据库，并可回退到同会话的原生日志。只出现模型、用户输入或配额的记录没有可计量Token。",
}


def source_note(source):
    return _NOTES.get(source, "")


def related_files(source, path):
    """Additional inputs affecting a primary file, for incremental scanning."""
    path = Path(path)
    if source != "Antigravity" or path.suffix != ".db":
        return []
    logs = path.parents[1] / "brain" / path.stem / ".system_generated" / "logs"
    candidates = (Path(str(path) + "-wal"), logs / "transcript_full.jsonl", logs / "transcript.jsonl")
    return [candidate for candidate in candidates if candidate.is_file()]


@contextlib.contextmanager
def _stream(path):
    if path.suffix != ".zst":
        with path.open("rb") as stream:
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
    return top[1] not in (b"session_meta", b"turn_context")


def _records(path, is_codex=False):
    with _stream(path) as stream:
        while head := stream.readline(1024):
            if not head.strip():
                continue
            ignore = is_codex and _codex_ignored(head)
            if ignore:
                # A single screenshot or inline tool result can span many MiB.
                while not head.endswith(b"\n"):
                    head = stream.readline(256 * 1024)
                    if not head:
                        break
                continue
            if not head.endswith(b"\n") and len(head) == 1024:
                head += stream.readline()
            try:
                record = json.loads(head)
            except (ValueError, UnicodeDecodeError) as exc:
                if not head.endswith(b"\n") and path.suffix == ".jsonl":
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


def _codex(path):
    previous = {}
    session = path.name.split(".jsonl")[0]
    model = project = turn = ""
    fork_parent = fork_time = ""
    detail = "Codex"
    for record in _records(path, is_codex=True):
        p = record.get("payload")
        if not isinstance(p, dict):
            continue
        kind = record.get("type")
        if kind == "session_meta":
            session = p.get("id") or p.get("session_id") or session
            fork_parent = p.get("forked_from_id") or ""
            fork_time = _stamp(p["timestamp"]) if fork_parent and p.get("timestamp") else ""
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
        if kind == "turn_context":
            model = p.get("model") or model
            project = p.get("cwd") or project
            turn = p.get("turn_id") or ""
            continue
        if kind != "event_msg" or p.get("type") != "token_count":
            continue
        info = p.get("info")
        if not isinstance(info, dict):
            continue
        raw = info.get("last_token_usage")
        single = isinstance(raw, dict) and bool(raw)
        cumulative = info.get("total_token_usage")
        if isinstance(cumulative, dict) and cumulative:
            if cumulative == previous:
                continue
            if not single:
                # First snapshot is the session-to-date, not necessarily one call.
                raw = {k: max(v - previous.get(k, 0), 0) for k, v in cumulative.items()
                       if _integer(v) and _integer(previous.get(k, 0))}
            previous = cumulative
        if not isinstance(raw, dict):
            continue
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
            continue
        complete = parts_ok and cached + write <= input_all and total == input_all + output
        # The timestamp, turn and usage snapshot survive copying or forking a
        # rollout. Use a session fallback only for older logs without turn IDs.
        ts = record.get("timestamp")
        utc = _stamp(ts)
        owner = fork_parent if fork_parent and fork_time and utc < fork_time else session
        key = _key("codex", turn or owner, utc, sorted((cumulative or raw).items()))
        yield _row(ts, info.get("model") or p.get("model") or model, project, owner, key,
                   input=input_all-cached-write if complete else None, cached=cached, output=output,
                   unknown_write=write, write5=0, write1h=0, total=total, complete=complete,
                   single_request=single, detail=detail)


def _claude(path):
    best = {}
    for r in _records(path):
        msg = r.get("message")
        if r.get("type") != "assistant" or not isinstance(msg, dict):
            continue
        usage = msg.get("usage")
        if not isinstance(usage, dict):
            continue
        input_count = usage.get("input_tokens")
        output = usage.get("output_tokens")
        cached = usage.get("cache_read_input_tokens", 0)
        split = usage.get("cache_creation") or {}
        write5 = split.get("ephemeral_5m_input_tokens", 0)
        write1h = split.get("ephemeral_1h_input_tokens", 0)
        if not all(_integer(v) for v in (input_count, output, cached, write5, write1h)):
            raise UnsupportedFormat("Claude用量字段不完整")
        written = usage.get("cache_creation_input_tokens", write5 + write1h)
        if not _integer(written):
            raise UnsupportedFormat("Claude缓存写入格式未知")
        total = input_count + output + cached + written
        if not total:
            continue
        session = r.get("sessionId") or path.stem
        ident = msg.get("id") or r.get("requestId") or r.get("uuid")
        key = _key("claude", ident) if ident else _key("claude", session, r.get("timestamp"), usage)
        event = _row(r.get("timestamp"), msg.get("model"), r.get("cwd"), session, key,
                     input=input_count, cached=cached, write5=write5, write1h=write1h,
                     unknown_write=max(0,written-write5-write1h), output=output, total=total,
                     complete=written >= write5 + write1h, single_request=True, detail="Claude Code")
        if key not in best or total >= best[key]["total"]:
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


def _antigravity_db(path):
    # Wire format reference: junhoyeo/tokscale, antigravity_cli.rs, revision
    # 292f84c4881560a3a77c492b2409b45fa56ac4a1. Field 1 is a model enum.
    detail = "Antigravity CLI" if "antigravity-cli" in path.parts else "Antigravity App"
    emitted = False
    with contextlib.closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as conn:
        for idx, blob in conn.execute("SELECT idx, data FROM gen_metadata ORDER BY idx"):
            chat = _wire(_wire(blob).get(1))
            usage = _wire(chat.get(4))
            if not any(_integer(usage.get(k)) for k in (2,3,4,5,9,10)):
                continue
            inputs, cached, written = (usage.get(k,0) for k in (2,5,4))
            if 3 not in usage and (9 in usage or 10 in usage):
                raise UnsupportedFormat("Antigravity用量结构缺少可验证的总输出字段")
            output = usage.get(3,0)
            if not all(_integer(v) for v in (inputs, cached, written, output)):
                raise UnsupportedFormat("Antigravity用量结构与已知版本不同")
            total = inputs + cached + written + output
            if not total:
                continue
            if 9 in usage and 10 in usage and usage[9] + usage[10] != output:
                raise UnsupportedFormat("Antigravity输出用量分项不一致")
            stamp = _wire(_wire(chat.get(9)).get(4))
            seconds = stamp.get(1)
            if not _integer(seconds) or not (946684800 <= seconds < 7258118400):
                raise UnsupportedFormat("有Antigravity用量但缺少可信的逐次生成时间")
            ts = dt.datetime.fromtimestamp(seconds,dt.timezone.utc).isoformat()
            model = _text(chat.get(19)) or _text(chat.get(21))
            rid = _text(usage.get(11))
            key = _key("ag-response",rid) if rid else _key("ag-generation",path.stem,idx)
            emitted = True
            yield _row(ts,model,"",path.stem,key,input=inputs,cached=cached,output=output,
                       write5=0,write1h=0,unknown_write=written,total=total,
                       complete=True,single_request=True,detail=detail)
    if not emitted:
        raise NoMeasuredUsage("会话数据库没有带用量的模型生成记录")


def _antigravity_transcript(path):
    session = path.parents[2].name
    detail = "Antigravity CLI" if "antigravity-cli" in path.parts else "Antigravity App"
    emitted = False
    for r in _records(path):
        if not any(k in r for k in ("input_tokens","output_tokens","cache_read_tokens")):
            continue
        counts = [r.get(k,0) for k in ("input_tokens","cache_read_tokens","output_tokens","cache_write_tokens")]
        if not all(_integer(v) for v in counts):
            raise UnsupportedFormat("Antigravity会话日志Token字段格式未知")
        total = sum(counts)
        if not total:
            continue
        stamp = r.get("created_at")
        key = _key("ag-step",session,r.get("step_index"),stamp)
        if r.get("response_id"):
            key = _key("ag-response",r["response_id"])
        emitted = True
        yield _row(stamp,r.get("model"),"",session,key,input=counts[0],cached=counts[1],
                   output=counts[2],unknown_write=counts[3],write5=0,write1h=0,total=total,
                   complete="input_tokens" in r and "output_tokens" in r,
                   single_request=True,detail=detail)
    if not emitted:
        raise NoMeasuredUsage("会话日志未提供逐次生成Token")


def _antigravity(path):
    if path.suffix != ".db":
        yield from _antigravity_transcript(path)
        return
    # One source per session. Do not combine partial DB rows with a potentially
    # overlapping transcript. Buffer only numeric records, not database blobs.
    try:
        events = list(_antigravity_db(path))
    except (NoMeasuredUsage, UnsupportedFormat, sqlite3.Error) as database_error:
        for candidate in related_files("Antigravity", path):
            if candidate.suffix != ".jsonl":
                continue
            try:
                events = list(_antigravity_transcript(candidate))
                break
            except NoMeasuredUsage:
                continue
        else:
            raise database_error
    yield from events


def parse_file(source, path):
    path = Path(path)
    if source == "Codex":
        return _codex(path)
    if source == "Claude Code":
        return _claude(path)
    if source == "Antigravity":
        return _antigravity(path)
    raise UnsupportedFormat("未知用量来源")

