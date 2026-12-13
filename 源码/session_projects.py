"""Workspace metadata and local, reversible session assignments.

The project column is a derived label. Never rewrite the measured payload,
and never infer a workspace from file mentions in a prompt or response.
"""
from contextlib import closing
import datetime as dt
import json
import ntpath
from pathlib import Path
import re
import sqlite3
from urllib.parse import unquote, urlsplit


UNKNOWN = "未归属项目"
STANDALONE = "独立会话"
AG = "Antigravity"
# Only the fields that the tool owns are authoritative. No titles or chat text.
_NO_SOURCE_PROJECT = "coalesce(json_extract(payload,'$.project'),'') IN ('','未归属项目')"


def _workspace(raw, marker):
    raw = (raw or "").strip()
    if raw.startswith(("[", '"')):
        try:
            value = json.loads(raw)
        except ValueError:
            return UNKNOWN, "missing"
        parts = value if isinstance(value, list) else [value]
    else:
        parts = raw.splitlines()
    if not parts:
        return (STANDALONE, "standalone") if marker == "outside-of-project" else (UNKNOWN, "missing")
    if len(parts) != 1 or marker == "outside-of-project":
        return UNKNOWN, "multiple"
    path = parts[0]
    if not isinstance(path, str) or not path or len(path) > 4096:
        return UNKNOWN, "missing"
    if path.lower().startswith("file:"):
        try:
            uri = urlsplit(path)
            if uri.netloc not in ("", "localhost") or uri.query or uri.fragment:
                return UNKNOWN, "missing"
            path = unquote(uri.path, errors="strict")
        except ValueError:
            return UNKNOWN, "missing"
        if re.match(r"^/[a-zA-Z]:/", path):
            path = path[1:]
    # Never stat, resolve, or open paths supplied by a metadata file.
    if (not re.match(r"^(?:[a-zA-Z]:[\\/]|/(?!/))", path)
            or re.search(r"[\x00-\x1f<>|\"?*]|(?:^|[\\/])\.\.(?:[\\/]|$)|[,;]\s*file:", path)):
        return UNKNOWN, "missing"
    return (ntpath.normpath(path) if path[1:2] == ":" else path), "workspace"


def _index(path):
    if path.parent.name == "conversations" and path.suffix == ".db":
        return path.parent.parent / "conversation_summaries.db"
    if (path.name in {"transcript.jsonl", "transcript_full.jsonl"} and len(path.parents) >= 5
            and path.parent.name == "logs" and path.parents[1].name == ".system_generated"
            and path.parents[3].name == "brain"):
        return path.parents[4] / "conversation_summaries.db"
    return None


def _read_index(path, sessions):
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=.2)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        cols = {row[1] for row in db.execute("PRAGMA table_info(conversation_summaries)")}
        if not {"conversation_id", "workspace_uris"} <= cols:
            return {}
        marker = "project_id" if "project_id" in cols else "NULL"
        result = {}
        for start in range(0, len(sessions), 400):
            chunk = sessions[start:start+400]
            query = (f"SELECT conversation_id,workspace_uris,{marker} FROM conversation_summaries"
                     " WHERE conversation_id IN (" + ",".join("?" for _ in chunk) + ")")
            for sid, raw, label in db.execute(query, chunk):
                result[sid] = _workspace(raw, label) if isinstance(raw, (str, type(None))) else (UNKNOWN, "missing")
        return result


def reconcile(db, paths, *, sessions=None):
    """Recheck workspace-only changes even if each usage file is unchanged."""
    sessions = list(sessions) if sessions is not None else [
        r[0] for r in db.execute("SELECT DISTINCT session FROM events WHERE source=?", (AG,))]
    if not sessions:
        return
    found = {}
    for index in {p for path in paths if (p := _index(Path(path)))}:
        try:
            rows = _read_index(index, sessions)
        except (sqlite3.Error, OSError, ValueError):
            continue  # Preserve earlier verified data until the next scan.
        for sid, item in rows.items():
            if sid in found and item != found[sid]:
                item = UNKNOWN, "multiple"
            found[sid] = item
    changed = False
    for sid, (project, reason) in found.items():
        if not sid or sid == "未知会话":
            continue
        saved = db.execute("SELECT automatic,reason,manual FROM session_projects "
                           "WHERE source=? AND session=?", (AG, sid)).fetchone()
        if saved and (saved[0], saved[1]) == (project, reason):
            continue
        db.execute("""INSERT INTO session_projects(source,session,automatic,reason) VALUES(?,?,?,?)
                      ON CONFLICT(source,session) DO UPDATE SET
                      automatic=excluded.automatic, reason=excluded.reason""", (AG, sid, project, reason))
        if not saved or not saved[2]:
            _move(db, AG, sid, project)
        changed = True
    if changed:
        db.execute("UPDATE meta SET v=v+1 WHERE k='revision'")


def _move(db, source, sid, target):
    db.execute("UPDATE events SET project=? WHERE source=? AND session=? AND "+_NO_SOURCE_PROJECT,
               (target, source, sid))


def assign(db, source, sid, project):
    if (not isinstance(source, str) or not isinstance(sid, str) or not sid or sid == "未知会话"
            or not isinstance(project, str) or len(project) > 1024
            or re.search(r"[\x00-\x1f\x7f]", project) or project in (UNKNOWN, STANDALONE)
            or project.strip() != project):
        raise ValueError("请填写有效的项目名称或路径")
    if not db.execute("SELECT 1 FROM events WHERE source=? AND session=? AND "+_NO_SOURCE_PROJECT+" LIMIT 1",
                      (source, sid)).fetchone():
        raise ValueError("该会话没有可调整的用量")
    saved = db.execute("SELECT automatic,manual FROM session_projects WHERE source=? AND session=?",
                       (source, sid)).fetchone()
    automatic = saved[0] if saved else UNKNOWN
    if not (saved and saved[1]) and (not project or automatic not in (STANDALONE, UNKNOWN)):
        raise ValueError("归属已变更，请刷新后重试")
    db.execute("""INSERT INTO session_projects VALUES(?,?,?,?,?)
                  ON CONFLICT(source,session) DO UPDATE SET manual=excluded.manual""",
               (source, sid, automatic, "missing", project or None))
    target = project or automatic
    _move(db, source, sid, target)
    db.execute("UPDATE meta SET v=v+1 WHERE k='revision'")
    return {"project": target}


def attach_labels(db, groups, day, zone):
    labels = {(s, sid): (manual, reason) for s, sid, reason, manual in db.execute("""
        SELECT source,session,reason,manual FROM session_projects WHERE (source,session) IN
        (SELECT source,session FROM events WHERE day=?)""", (day,))}
    for item in groups:
        source, sid, project = item["source"], item["session"], item["project"]
        manual, reason = labels.get((source, sid), (None, "missing"))
        if sid and sid != "未知会话":
            if manual and manual == project:
                item["assignment"] = "manual"
            elif project in (UNKNOWN, STANDALONE):
                item["assignment"] = reason
        if source == AG and (not item["summary"] or re.fullmatch(
                r"[A-Za-z0-9_+/=.:~-]{24,}…?", item["summary"])):
            # Legacy deleted chats may only have an opaque response ID as their cached summary.
            row = db.execute("""SELECT json_extract(payload,'$.ts') FROM events WHERE day=?
                AND source=? AND session=? ORDER BY 1 LIMIT 1""", (day, source, sid)).fetchone()
            title = "Antigravity会话"
            if row and isinstance(row[0], str):
                try:
                    stamp = dt.datetime.fromisoformat(row[0].replace("Z", "+00:00"))
                    if stamp.tzinfo is not None:
                        title += stamp.astimezone(zone).strftime(" · %H:%M")
                except ValueError:
                    pass
            item.update(summary=title, summaryKind="fallback")
