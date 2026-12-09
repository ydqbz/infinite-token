"""Read locally attributable user turns in Cursor and Antigravity."""
from collections import defaultdict
from contextlib import closing
import re
import sqlite3

from adapters import related_files


def _cursor(path, make_topics, clean_title):
    chats = defaultdict(make_topics)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.5)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='cursorDiskKV'").fetchone():
            return {}
        # The session part of a bubbleId key is also used by the usage adapter.
        for key, name, owner in db.execute("""
            SELECT key,substr(json_extract(value,'$.name'),1,512),json_extract(value,'$.composerId')
            FROM cursorDiskKV WHERE key GLOB 'composerData:*' AND json_valid(value)
                AND json_type(value,'$.name')='text'"""):
            session = key.partition(":")[2]
            if session and (owner is None or owner == session):
                chats[session].title = clean_title(name)
        for key, text in db.execute("""
            SELECT key,substr(json_extract(value,'$.text'),1,4800)
            FROM cursorDiskKV WHERE key GLOB 'bubbleId:*' AND json_valid(value)
                AND json_extract(value,'$.type')=1 AND json_type(value,'$.text')='text'
            ORDER BY json_extract(value,'$.createdAt'), key"""):
            parts = key.split(":")
            if len(parts) == 3 and parts[1] and parts[2]:
                chats[parts[1]].user(text)
    return {sid: label for sid, chat in chats.items() if (label := chat.label())}


_REQUEST = re.compile(r"^\s*<USER_REQUEST>(.*?)</USER_REQUEST>", flags=re.DOTALL)
_LOGS = {"transcript_full.jsonl", "transcript.jsonl"}


def _antigravity(path, make_topics, records):
    if path.suffix == ".db":
        session = path.stem
        candidates = [p for p in related_files("Antigravity", path) if p.name in _LOGS]
    elif path.name in _LOGS and path.parent.name == "logs" and path.parent.parent.name == ".system_generated":
        session = path.parents[2].name
        candidates = [path]
    else:
        return {}
    for log in candidates:
        chat = make_topics()
        for row in records(log):
            if row.get("type") != "USER_INPUT" or not isinstance(row.get("content"), str):
                continue
            # The client appends settings, paths, and other metadata *outside* USER_REQUEST.
            match = _REQUEST.match(row["content"])
            if match:
                chat.user(match[1])
            elif not row["content"].lstrip().startswith("<"):
                chat.user(row["content"])
        if label := chat.label():
            return {session: label}
    return {}


def read_extras(source, path, make_topics, clean_title, records):
    if source == "Cursor" and path.name == "state.vscdb":
        return _cursor(path, make_topics, clean_title)
    if source == "Antigravity":
        return _antigravity(path, make_topics, records)
    return {}
