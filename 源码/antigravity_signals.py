"""Observe local Antigravity App step transitions without reading conversation text."""
import contextlib
import sqlite3
from pathlib import Path

import adapters
import source_paths


# Antigravity App's CortexStepType, CortexStepStatus and ExecutorTerminationReason.
_USER_INPUT, _PLANNER_RESPONSE, _ASK_QUESTION = 14, 15, 138
_RUNNING, _DONE, _CANCELED, _GENERATING, _WAITING, _INTERRUPTED = 2, 3, 6, 8, 9, 12
_NO_TOOL_CALL = 4
_MAX_AGE = 15

# One snapshot, two primary-key tail reads. Never select step_payload, permissions,
# gen_metadata, request/config bodies, transcript text or previous conversations.
_LATEST = """
    SELECT idx, step_type, status,
           substr(metadata,1,CASE WHEN step_type=15 AND status=3 THEN 80 ELSE 16 END),
           (SELECT substr(data,1,24) FROM executor_metadata ORDER BY idx DESC LIMIT 1)
    FROM steps ORDER BY idx DESC LIMIT 1
"""


def _ended_at(prefix, idx):
    """Require NO_TOOL_CALL for this exact step, with no automatic continuation."""
    if not isinstance(prefix, bytes) or not prefix.startswith(bytes((8, _NO_TOOL_CALL, 16))):
        return False
    count, i = adapters._varint(prefix, 3)
    if not count or prefix[i:i+1] != b'\x18':
        return False
    last, i = adapters._varint(prefix, i+1)
    # ExecutorMetadata.4 is proceeded_with_auto_continue (false is omitted).
    return last == idx and (i == len(prefix) or prefix[i] >> 3 > 4)


def _step_time(prefix, completed):
    """Read only created_at, finished_generating_at and completed_at in the header."""
    if not isinstance(prefix, bytes):
        return None
    i, stamps = 0, {}
    while i < len(prefix):
        key, i = adapters._varint(prefix, i)
        if key == 3 * 8:  # source
            _, i = adapters._varint(prefix, i)
            continue
        field = key >> 3
        if key % 8 != 2 or field not in (1, 6, 7, 8):
            return None
        size, i = adapters._varint(prefix, i)
        if size > 14 or i + size > len(prefix):
            return None
        stamps[field] = adapters._ag_time(adapters._wire(prefix[i:i+size]))
        i += size
        if field == (8 if completed else 1):
            start, end = stamps.get(1), stamps.get(field)
            if start and end and start <= end and (not completed or stamps.get(7) == end):
                return end[0] + end[1] / 1e9
            return None
    return None


def _transition(row, previous, now):
    if not row:
        return None
    idx, kind, status, meta, executor = row
    if not isinstance(idx, int) or idx < 0 or (previous and idx < previous[0]):
        return None
    if previous and idx == previous[0]:
        if previous[1] in ('cancel', 'done', 'answer'):
            return None
        if status in (_CANCELED, _INTERRUPTED):
            return idx, 'cancel', now
        if previous[1] == 'ask' and kind == _ASK_QUESTION and status == _DONE:
            return idx, 'answer', now
    if kind == _USER_INPUT and status == _DONE:
        signal = 'start'
    elif kind == _ASK_QUESTION and status == _WAITING:
        signal = 'ask'
    elif kind == _PLANNER_RESPONSE and status == _DONE and _ended_at(executor, idx):
        signal = 'done'
    elif status in (_RUNNING, _GENERATING):
        signal = 'progress'
    else:
        return None
    stamp = _step_time(meta, signal == 'done')
    return (idx, signal, stamp) if stamp is not None else None


def _signature(path, cursor):
    if cursor is not None and cursor.signature:
        return cursor.identity, cursor.signature
    stat = path.stat()
    signature = stat.st_size, stat.st_mtime_ns
    try:
        wal = Path(str(path) + '-wal').stat()
        signature += (wal.st_size, wal.st_mtime_ns)
    except FileNotFoundError:
        pass
    return (stat.st_dev, stat.st_ino), signature


class AntigravitySignals:
    """Reuse AntigravityTail.files after its poll. All state expires with the observer."""
    def __init__(self):
        self.started = None
        self.signatures = {}
        self.last = {}

    def poll(self, roots, now, first, *, files=None):
        if first or self.started is None:
            self.started = now
            self.signatures.clear()
            self.last.clear()
            first = True
        if files is None:
            files = {}
            for root in roots:
                with contextlib.suppress(OSError):
                    files.update(dict.fromkeys(source_paths.selected_files('Antigravity', Path(root))))
        for old in self.signatures.keys() - files.keys():
            if old in self.last and now - self.last[old][2] < _MAX_AGE:
                continue  # A brief failed directory scan must not replay a recent alert.
            self.signatures.pop(old)
            self.last.pop(old, None)
        events = []
        for path, cursor in files.items():
            if path.suffix != '.db':
                continue
            try:
                revision = _signature(path, cursor)
                previous = self.signatures.get(path)
                if revision == previous:
                    continue
                if first or (previous and previous[0] != revision[0]):
                    self.signatures[path] = revision
                    self.last.pop(path, None)
                    continue
                # Don't create WAL sidecars for a closed or partially copied database.
                if len(revision[1]) == 4:
                    if not Path(str(path) + '-shm').is_file():
                        continue
                else:
                    with path.open('rb') as stream:
                        if stream.read(20)[18:20] == b'\x02\x02':
                            self.signatures[path] = revision
                            continue
                uri = path.resolve().as_uri() + '?mode=ro'
                try:
                    with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=.01)) as con:
                        row = con.execute(_LATEST).fetchone()
                except sqlite3.Error as exc:
                    if getattr(exc, 'sqlite_errorcode', None) in (sqlite3.SQLITE_ERROR, sqlite3.SQLITE_NOTADB):
                        self.signatures[path] = revision  # Retry unknown layouts only on change.
                    continue
                self.signatures[path] = revision
                last = self.last.get(path)
                event = _transition(row, last, now)
                if event and event != last:
                    _, kind, stamp = event
                    if now < stamp <= now + 1:
                        self.signatures.pop(path)  # The write landed during this poll.
                    elif self.started < stamp <= now and now - stamp < _MAX_AGE:
                        self.last[path] = event
                        events.append((path.stem, kind, stamp, ''))
            except (OSError, ValueError, TypeError, OverflowError):
                continue
        return events
