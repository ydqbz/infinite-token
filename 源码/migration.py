"""Transfer a previous ledger while the caller holds the destination instance lock."""
from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path

import adapters


_LAYOUT = {
    "events": ("source uid day model project session tokens company cost payload", ("source", "uid")),
    "files": ("source path size mtime error", ("source", "path")),
    "notes": ("source nfiles note", ("source",)),
    "meta": ("k v", ("k",)),
}


def _recognized(db):
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for name, (fields, primary) in _LAYOUT.items():
        if name not in tables:
            return False
        columns = db.execute(f'PRAGMA table_info("{name}")').fetchall()
        keys = tuple(r[1] for r in sorted(columns, key=lambda r: r[5]) if r[5])
        names = {r[1] for r in columns}
        if name == "files":
            names.discard("present")  # Added by V1.0.1.
        if keys != primary or names != set(fields.split()):
            return False
    return True


def install_previous(base: Path, directory: Path) -> bool:
    """Publish a consistent backup last. Existing user files always win."""
    target = Path(directory).resolve()
    sqlite_name = "usage.sqlite3"
    current = target / sqlite_name
    parent = Path(base).resolve().parent
    candidates = [parent / version / "数据" for version in ("V1.1.0","V1.0.1","V1.0.0")]
    source = next((d for d in candidates if d != target and (d/sqlite_name).is_file()),None)
    if current.exists() or source is None:
        return False
    original = source / sqlite_name
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target, prefix=".migration-") as temp:
        stage = Path(temp)
        with closing(sqlite3.connect(original.as_uri() + "?mode=ro", uri=True)) as src:
            try:
                if not _recognized(src):
                    return False
            except sqlite3.DatabaseError as exc:
                if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_NOTADB:
                    return False
                raise
            deadline = time.monotonic() + 45
            def check_timeout(status, remaining, total):
                if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and time.monotonic() > deadline:
                    raise TimeoutError("旧版账本被占用，稍后重新启动可重试迁移")
            with closing(sqlite3.connect(stage / sqlite_name)) as dest:
                src.backup(dest, pages=256, progress=check_timeout, sleep=.1)
                dest.execute("PRAGMA journal_mode=DELETE")
                if not _recognized(dest) or dest.execute("PRAGMA quick_check").fetchone() != ("ok",):
                    raise ValueError("旧版账本备份未通过完整性检查")

        candidates = [source / "price-catalog.json", source / "interface.json", source / "source-roots.json",
                      *sorted((source/"price-history").glob("*.json")),
                      *sorted((source/"导入").glob("*.csv"))]
        extras = []
        for file in candidates:
            rel = file.relative_to(source)
            if file.is_file() and not (target / rel).exists():
                (stage / rel).parent.mkdir(exist_ok=True)
                # CSV corrections are ordered by the export's original mtime.
                if file.suffix.lower() == ".csv":
                    shutil.copy2(file, stage / rel)
                else:
                    shutil.copyfile(file, stage / rel)
                extras.append(rel)
        for rel in extras:
            (target / rel).parent.mkdir(exist_ok=True)
            try:
                if os.name == "nt":
                    os.rename(stage / rel, target / rel)  # Fails on an existing Windows file.
                else:
                    os.link(stage / rel, target / rel)
            except FileExistsError:
                continue
        # The instance lock guarantees that another running copy of this app
        # cannot create the DB between this check and publication.
        if current.exists():
            return False
        os.replace(stage / sqlite_name, current)
        return True


def old_codex_ids(path: Path):
    """Replay V1.0.0's ID and admission rules, including repeated parent headers."""
    path = Path(path)
    previous = {}
    session = path.name.split(".jsonl")[0]
    turn = fork_parent = fork_time = ""
    for record in adapters._records(path, is_codex=True):
        payload = record.get("payload")
        if not isinstance(payload, dict):
            continue
        kind = record.get("type")
        if kind == "session_meta":
            session = payload.get("id") or payload.get("session_id") or session
            fork_parent = payload.get("forked_from_id") or ""
            fork_time = adapters._stamp(payload["timestamp"]) if fork_parent and payload.get("timestamp") else ""
            continue
        if kind == "turn_context":
            turn = payload.get("turn_id") or ""
            continue
        info = payload.get("info")
        if kind != "event_msg" or payload.get("type") != "token_count" or not isinstance(info, dict):
            continue
        raw = info.get("last_token_usage")
        cumulative = info.get("total_token_usage")
        if isinstance(cumulative, dict) and cumulative:
            if cumulative == previous:
                continue
            if not isinstance(raw, dict) or not raw:
                raw = {k: max(v - previous.get(k, 0), 0) for k, v in cumulative.items()
                       if adapters._integer(v) and adapters._integer(previous.get(k, 0))}
            previous = cumulative
        if not isinstance(raw, dict):
            continue
        total = raw.get("total_tokens")
        if total is None:
            inp, out = raw.get("input_tokens"), raw.get("output_tokens")
            cache = raw.get("cached_input_tokens", raw.get("cache_read_input_tokens", 0))
            write = raw.get("cache_write_input_tokens", raw.get("cache_creation_input_tokens", 0))
            if not all(adapters._integer(n) for n in (inp, out, cache, write)):
                raise adapters.UnsupportedFormat("旧版Codex计量事件缺少可核验的总量")
            total = inp + out
        elif not adapters._integer(total):
            raise adapters.UnsupportedFormat("旧版Codex计量事件总量无效")
        if not total:
            continue
        utc = adapters._stamp(record.get("timestamp"))
        owner = fork_parent if fork_parent and fork_time and utc < fork_time else session
        yield adapters._key("codex", turn or owner, utc, sorted((cumulative or raw).items()))
