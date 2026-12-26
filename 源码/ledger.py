"""Local, idempotent usage ledger and derived session descriptions."""
from __future__ import annotations

import collections
import datetime as dt
import hashlib
import json
import math
import os
import sqlite3
import threading
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path

import adapters
import extra_sources
import historical_rates
import pricing
import migration
import session_summaries
import session_projects

ZONE = dt.timezone(dt.timedelta(hours=8))
SOURCE_NAMES = ("Codex", "Claude Code", "Antigravity")
SUMMARY_SOURCES = {"Codex", "Claude Code", "DeepSeek Harness", "Gemini CLI", "TRAE", "TRAE CN",
                   "Cursor", "Antigravity"}


def now():
    return dt.datetime.now(ZONE).isoformat(timespec="seconds")


def usage_day(stamp):
    if isinstance(stamp, (float, int)):
        value = dt.datetime.fromtimestamp(stamp, dt.timezone.utc)
    else:
        value = dt.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        if value.tzinfo is None:
            raise ValueError("用量时间缺少时区")
    return value.astimezone(ZONE).date().isoformat()


def empty_group(**fields):
    return dict(tokens=0, pricedTokens=0, cost=0.0, events=0, **fields)


def add(group, row, inferred=False):
    group["events"] += 1
    group["tokens"] += row["tokens"]
    if row["cost"] is not None:
        group["pricedTokens"] += row["tokens"]
        group["cost"] += row["cost"]
        if inferred and row["tokens"]:
            group["inferredTokens"] = group.get("inferredTokens", 0) + row["tokens"]


def rank(groups):
    # Keep equal-usage rows on the same pages when SQLite returns them in a different order.
    def order(row):
        identity = tuple(row.get(field) or "" for field in ("model", "source", "project", "session", "company"))
        return -row["tokens"], -row["events"], identity
    return sorted(groups, key=order)


class Ledger:
    def __init__(self, data_dir):
        self.directory = Path(data_dir)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.filename = self.directory / "usage.sqlite3"
        self.lock = threading.Lock()
        self._rescan_requested = False
        self.price_lock = threading.Lock()
        self.state = {"scanning": False, "message": "准备就绪", "updated": ""}
        self.price_busy = False
        self.new_model_check = threading.Event()
        self._noticed_models = set()
        self._live_files = set()
        # Owned by worker_lock. Eviction or restart simply replays the next
        # changed file using the same idempotent full importer as a manual scan.
        self._codex_cursors = {}
        self._topic_cursors = {}
        self.live_busy = False
        self.change_id = 0
        self._price_status = pricing.status(self.directory)
        self.catalog = pricing.catalog(self.directory)
        self.rate_book = pricing.RateBook(self.directory,self.catalog)
        self._summary_lock = threading.Lock()
        self._summary = None
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS events(
                    source TEXT, uid TEXT, day TEXT NOT NULL, model TEXT NOT NULL,
                    project TEXT NOT NULL, session TEXT NOT NULL, tokens INTEGER NOT NULL,
                    company TEXT, cost REAL, payload TEXT NOT NULL,
                    PRIMARY KEY(source,uid));
                CREATE INDEX IF NOT EXISTS ix_events_day ON events(day);
                -- A late import or project correction can affect any historical day.
                CREATE TABLE IF NOT EXISTS flow_days(day TEXT PRIMARY KEY, revision INTEGER NOT NULL) WITHOUT ROWID;
                CREATE TRIGGER IF NOT EXISTS flow_insert AFTER INSERT ON events BEGIN
                    INSERT INTO flow_days VALUES(NEW.day,1)
                        ON CONFLICT(day) DO UPDATE SET revision=revision+1;
                END;
                CREATE TRIGGER IF NOT EXISTS flow_delete AFTER DELETE ON events BEGIN
                    INSERT INTO flow_days VALUES(OLD.day,1)
                        ON CONFLICT(day) DO UPDATE SET revision=revision+1;
                END;
                CREATE TRIGGER IF NOT EXISTS flow_update AFTER UPDATE ON events BEGIN
                    INSERT INTO flow_days VALUES(NEW.day,1)
                        ON CONFLICT(day) DO UPDATE SET revision=revision+1;
                    INSERT INTO flow_days SELECT OLD.day,1 WHERE OLD.day<>NEW.day
                        ON CONFLICT(day) DO UPDATE SET revision=revision+1;
                END;
                CREATE INDEX IF NOT EXISTS ix_event_session ON events(source,session,day);
                CREATE TABLE IF NOT EXISTS session_projects(
                    source TEXT,session TEXT,automatic TEXT NOT NULL,reason TEXT NOT NULL,manual TEXT,
                    PRIMARY KEY(source,session)) WITHOUT ROWID;
                CREATE INDEX IF NOT EXISTS ix_usage_rollup ON events(day,source,model,company,tokens,cost);
                CREATE TABLE IF NOT EXISTS files(
                    source TEXT, path TEXT, size INTEGER, mtime TEXT, error TEXT,
                    PRIMARY KEY(source,path));
                CREATE TABLE IF NOT EXISTS csv_versions(
                    source TEXT, uid TEXT, mtime_ns INTEGER NOT NULL, path TEXT NOT NULL,
                    PRIMARY KEY(source,uid)) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS ag_hints(path TEXT, model TEXT, PRIMARY KEY(path,model));
                CREATE TABLE IF NOT EXISTS notes(source TEXT PRIMARY KEY, nfiles INTEGER, note TEXT);
                CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
                CREATE TABLE IF NOT EXISTS legacy_codex(uid TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS codex_pairs(
                    summary_uid TEXT, session TEXT, native_uid TEXT NOT NULL,
                    PRIMARY KEY(summary_uid,session)) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS codex_consumed(
                    native_uid TEXT, session TEXT,
                    PRIMARY KEY(native_uid,session)) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS summary_files(
                    source TEXT, path TEXT, signature TEXT NOT NULL, PRIMARY KEY(source,path));
                CREATE TABLE IF NOT EXISTS session_descriptions(
                    source TEXT, path TEXT, session TEXT, summary TEXT NOT NULL,
                    kind TEXT NOT NULL, priority INTEGER NOT NULL, mtime INTEGER NOT NULL,
                    PRIMARY KEY(source,path,session));
                CREATE INDEX IF NOT EXISTS ix_description_session
                    ON session_descriptions(source,session,priority DESC,mtime DESC);
                CREATE TABLE IF NOT EXISTS codex_thread_parents(
                    path TEXT, child TEXT, parent TEXT NOT NULL, mtime INTEGER NOT NULL,
                    PRIMARY KEY(path,child));
                CREATE INDEX IF NOT EXISTS ix_thread_parent ON codex_thread_parents(child);
            """)
            if not any(row["name"] == "present" for row in db.execute("PRAGMA table_info(files)")):
                db.execute("ALTER TABLE files ADD COLUMN present INTEGER NOT NULL DEFAULT 1")
            if not db.execute("SELECT 1 FROM meta WHERE k='format_101'").fetchone():
                db.execute("INSERT OR IGNORE INTO legacy_codex SELECT uid FROM events WHERE source='Codex'")
                db.execute("INSERT INTO meta VALUES('format_101','1')")
            db.execute("INSERT OR IGNORE INTO meta VALUES('revision','0')")
            if not db.execute("SELECT 1 FROM meta WHERE k='codex_pair_check'").fetchone():
                # A matching breakdown is only a reason to re-read the source.
                # Never remove rows based on totals or timestamps alone.
                suspect = db.execute("""SELECT 1 FROM events WHERE source='Codex'
                    GROUP BY session,tokens,json_extract(payload,'$.input'),
                        json_extract(payload,'$.output'),json_extract(payload,'$.cached')
                    HAVING count(*)>1 LIMIT 1""").fetchone()
                if suspect:
                    db.execute("UPDATE files SET mtime='verify:' || substr(mtime,instr(mtime,':')+1) WHERE source='Codex'")
                db.execute("INSERT INTO meta VALUES('codex_pair_check','1')")
            if not db.execute("SELECT 1 FROM meta WHERE k='codex_pair_recheck_v2'").fetchone():
                self._recheck_codex_pairs(db)
                db.execute("INSERT INTO meta VALUES('codex_pair_recheck_v2','1')")
            stamp = db.execute("SELECT v FROM meta WHERE k='updated'").fetchone()
            if stamp:
                self.state["updated"] = stamp[0]
            self._sync_rates(db)
            missing = db.execute("SELECT DISTINCT model FROM events WHERE day=? AND cost IS NULL",
                                 (dt.datetime.now(ZONE).date().isoformat(),))
            self.notice_models({row[0] for row in missing})
        self.worker_lock = threading.Lock()

    @staticmethod
    def _recheck_codex_pairs(db):
        # Earlier builds could let two summaries spend one native response.
        # Limit rechecks to the session index and standard rollout filenames.
        # Missing files and unproven relationships leave the ledger intact.
        sessions = {r[0] for r in db.execute("SELECT DISTINCT session FROM codex_pairs")}
        if not sessions:
            return
        paths = {r[0] for r in db.execute("""SELECT DISTINCT path FROM session_descriptions
            WHERE source='Codex' AND session IN (SELECT session FROM codex_pairs)""")}
        for path, in db.execute("SELECT path FROM files WHERE source='Codex'"):
            name = Path(path).name.removesuffix(".zst").removesuffix(".jsonl")
            if name in sessions or (name.startswith("rollout-") and name[-36:] in sessions):
                paths.add(path)
        db.executemany("""UPDATE files SET mtime='recheck:' || mtime
                          WHERE source='Codex' AND path=?""", ((path,) for path in paths))

    @contextmanager
    def db(self):
        conn = sqlite3.connect(self.filename, timeout=35)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def status(self):
        with self.lock:
            return dict(self.state, changeId=self.change_id, syncing=self.live_busy)

    def _update(self, **kwargs):
        with self.lock:
            self.state.update(kwargs)

    @staticmethod
    def _file_version(source, path, stat):
        generation = "1.1.0" if extra_sources.handles(source) else "1.0.1"
        if source == "Antigravity":
            generation = "ag-steps-3"
        if path.suffix.lower() == ".csv":
            # Reprocess existing exports once to recover per-ID precedence.
            generation = "csv-2"
        version = generation + ":" + str(stat.st_mtime_ns)
        related = getattr(adapters,"related_files",None)
        if source == "Antigravity" and related:
            for other in sorted(related(source,path)):
                side = Path(other).stat()
                version += f":{side.st_size}:{side.st_mtime_ns}"
        if path.suffix.lower() in (".db",".vscdb",".sqlite",".sqlite3"):
            wal = Path(str(path)+"-wal")
            if wal.is_file():
                version += ":" + str(wal.stat().st_mtime_ns)
        return version

    def assign_project(self, source, session, project):
        with self.worker_lock, self.db() as db:
            result = session_projects.assign(db, source, session, project)
        with self.lock:
            self.change_id += 1
        return result

    def recent_projects(self):
        with self.db() as db:
            return [row[0] for row in db.execute("""SELECT project FROM events
                WHERE project NOT IN (?,?) GROUP BY project ORDER BY MAX(day) DESC,project LIMIT 200""",
                (session_projects.UNKNOWN, session_projects.STANDALONE))]

    def notice_models(self, models):
        # Only a wake-up flag crosses into the fixed public catalog fetcher.
        names = {pricing.canonical_model(name) for name in models if pricing.provider_for(name)}
        with self.lock:
            pending = names.difference(self.rate_book.latest, self._noticed_models)
            if pending:
                self._noticed_models.update(pending)
                if not self.price_busy:
                    self.new_model_check.set()

    def live_usage(self, changes):
        """Called by the sampler. Keep SQL, parsing and network I/O off its thread."""
        self.notice_models({model for _, _, model in changes})
        with self.lock:
            self._live_files.update((source, path) for source, path, _ in changes)

    def flush_live(self):
        with self.lock:
            if self.state["scanning"] or self.live_busy or not self._live_files:
                return False
            paths, self._live_files = self._live_files, set()
            self.live_busy = True
        threading.Thread(target=self._sync_live_files, args=(paths,), daemon=True, name="live-import").start()
        return True

    def _sync_live_files(self, paths):
        # Only reread files with a measured change. Use the regular importer so a
        # later full scan cannot bill the same generation a second time.
        changed = False
        try:
            with self.worker_lock:
                for source, path in paths:
                    try:
                        stat = path.stat()
                        version = self._file_version(source, path, stat)
                        with self.db() as db:
                            prior = db.execute("SELECT size,mtime,error FROM files WHERE source=? AND path=?",
                                               (source, str(path))).fetchone()
                        if prior and tuple(prior) == (stat.st_size, version, ""):
                            cursor = self._codex_cursors.get(path) if source == "Codex" else None
                            if cursor is None or cursor.identity == cursor.identity_for(stat):
                                continue
                        try:
                            self._import_file(source, path, stat, version, live=True)
                        except adapters.ReplayCodex:
                            # The tentative transaction was rolled back and its
                            # cursor detached. Give direct evidence precedence.
                            self._import_file(source, path, stat, version)
                        changed = True
                    except Exception:
                        # A busy database or an incomplete append is retried by the
                        # regular scanner, which also records per-source diagnostics.
                        continue
                if changed and any(s=="Antigravity" for s,_ in paths):
                    with self.db() as db:
                        session_projects.reconcile(db, [p for s,p in paths if s=="Antigravity"])
        finally:
            with self.lock:
                if changed:
                    self.change_id += 1
                self.live_busy = False

    @contextmanager
    def priced_snapshot(self):
        """Pin a WAL read view and the matching immutable price book together."""
        with self.db() as db:
            with self.price_lock:
                db.execute("BEGIN")
                # A deferred BEGIN alone does not establish a SQLite snapshot.
                db.execute("SELECT v FROM meta WHERE k='revision'").fetchone()
                book = self.rate_book
            yield db, book

    def quote_event(self,event,day):
        return pricing.quote_row(event,self.rate_book.lookup(event.get("model"),day))

    def _price(self, event,day):
        quoted = self.quote_event(event,day)
        cost = quoted.get("cost")
        if cost is not None and (not math.isfinite(cost) or cost < 0):
            raise ValueError("费率计算结果无效")
        company = quoted.get("company")
        if not company or company == "未知":
            company = pricing.provider_for(event.get("model")) or "未知"
        return company, cost

    def _sync_rates(self, db):
        # Re-evaluate existing gaps on upgrade even if the snapshots have not changed.
        signature = "1.5.5-gap1:" + hashlib.sha256(json.dumps(self.rate_book.signature_rows(),sort_keys=True).encode()).hexdigest()
        prior = db.execute("SELECT v FROM meta WHERE k='price_signature'").fetchone()
        if prior and prior[0] == signature:
            return
        for row in db.execute("SELECT rowid,day,payload,source FROM events"):
            event = json.loads(row["payload"])
            # Older transcripts may no longer exist. Requote the retained usage
            # without modifying the original payload or counting a new request.
            if row["source"] == "Antigravity":
                event["model"] = adapters.antigravity_model_id(event.get("model"))
            company,cost = self._price(event,row["day"])
            model = pricing.canonical_model(event.get("model"))
            db.execute("UPDATE events SET company=?,cost=?,model=COALESCE(?,model) WHERE rowid=?",
                       (company,cost,model or None,row["rowid"]))
        db.execute("INSERT OR REPLACE INTO meta VALUES('price_signature',?)", (signature,))
        db.execute("UPDATE meta SET v=v+1 WHERE k='revision'")

    @staticmethod
    def _retain_cursor(cache, path, cursor):
        # Scans visit newest first. FIFO eviction would retain the oldest
        # logs instead of the active ones when many files changed at once.
        cache[path] = cursor
        if len(cache) > 12:
            del cache[min(cache,key=lambda p:cache[p].mtime)]

    def _import_file(self, source, path, stat, version, *, live=False):
        # The file marker commits together with its rows. An interrupted scan retries
        # the entire file, and identical IDs never create a second ledger entry.
        unknown = set()
        cursor = None
        with self.db() as db, ExitStack() as readers:
            parse = extra_sources.parse_file if extra_sources.handles(source) else adapters.parse_file
            ag_seen = {} if source == "Antigravity" else None
            assigned = {}
            legacy = source == "Codex" and db.execute("SELECT 1 FROM legacy_codex LIMIT 1").fetchone()
            changes_before = db.total_changes
            paired = adapters.CodexPairs()
            if source == "Codex" and path.suffix == ".jsonl":
                # Detach before parsing. Failed reads, pricing or DB writes
                # must never leave a cursor ahead of the committed ledger.
                old = self._codex_cursors.pop(path, None)
                # A regular scan remains authoritative. It may prime the most
                # recently changed files, but never evict a hot live cursor.
                if not legacy and (live or len(self._codex_cursors) < 12):
                    cursor = old if live and old else adapters.CodexCursor()
            events = parse(source, path, paired=paired, cursor=cursor) if source == "Codex" else parse(source, path)
            if hasattr(events, "close"):
                readers.callback(events.close)
            for event in events:
                imported = path.suffix.lower() == ".csv" and bool(event.get("tool"))
                event_source = "外部用量 · " + event["tool"] if imported else source
                event = dict(event, source=event_source)
                key = event["key"]
                tokens = int(event["total"])
                if imported and key:
                    # A zero retracts the entry but must still block older exports.
                    # Equal versions let later rows in the same file correct earlier ones.
                    accepted = db.execute("""INSERT INTO csv_versions(source,uid,mtime_ns,path)
                        VALUES(?,?,?,?) ON CONFLICT(source,uid) DO UPDATE SET
                            mtime_ns=excluded.mtime_ns, path=excluded.path
                        WHERE (excluded.mtime_ns,excluded.path) >= (csv_versions.mtime_ns,csv_versions.path)""",
                        (event_source,str(key),stat.st_mtime_ns,str(path)))
                    if not accepted.rowcount:
                        continue
                    if tokens == 0:
                        db.execute("DELETE FROM events WHERE source=? AND uid=?", (event_source,str(key)))
                if not key or tokens <= 0:
                    continue
                if legacy:
                    db.execute("DELETE FROM legacy_codex WHERE uid=?", (str(key),))
                day = usage_day(event["ts"])
                model = pricing.canonical_model(event.get("model")) or "未知模型"
                event["model"] = model
                project = event.get("project") or "未归属项目"
                session = event.get("session") or "未知会话"
                if project == session_projects.UNKNOWN and session != "未知会话":
                    identity = (event_source, session)
                    if identity not in assigned:
                        prior = db.execute("""SELECT COALESCE(manual,automatic) FROM session_projects
                            WHERE source=? AND session=?""", identity).fetchone()
                        assigned[identity] = prior[0] if prior else session_projects.UNKNOWN
                    project = assigned[identity]
                if source == "Codex":
                    prior = db.execute("""SELECT p.native_uid FROM codex_pairs p
                            JOIN events e ON e.source='Codex' AND e.uid=p.native_uid
                            WHERE p.summary_uid=? AND p.session=?""", (key,session)).fetchone()
                    if prior:
                        native = (prior[0],session)
                        if native not in paired.consumed and native not in paired.assigned:
                            continue  # An older copy must not resurrect a replaced summary.
                        # This same file proves the previous native match is
                        # accounted for elsewhere. Restore the surviving row.
                        db.execute("DELETE FROM codex_pairs WHERE summary_uid=? AND session=?", (key,session))
                if ag_seen is not None:
                    ag_seen.setdefault((session, event.get("detail")), set()).add(str(key))
                company, cost = self._price(event,day)
                if model not in self.rate_book.latest:
                    unknown.add(model)
                db.execute("""INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(source,uid) DO UPDATE SET day=excluded.day,
                    model=excluded.model,project=excluded.project,session=excluded.session,
                    tokens=excluded.tokens,company=excluded.company,cost=excluded.cost,
                    payload=excluded.payload
                    WHERE excluded.payload != events.payload
                    AND (excluded.source != 'Claude Code' OR excluded.tokens > events.tokens OR
                         (excluded.tokens = events.tokens AND
                          (COALESCE(json_extract(excluded.payload,'$.complete'),0),
                           (json_extract(excluded.payload,'$.agent_id') IS NOT NULL)) >=
                          (COALESCE(json_extract(events.payload,'$.complete'),0),
                           (json_extract(events.payload,'$.agent_id') IS NOT NULL))))""",
                    (event_source,str(key),day,model,project,session,tokens,company,cost,
                     json.dumps(event,ensure_ascii=False,separators=(",",":"))))
            # The parser identified both representations in the same log.
            # Retire only the exact summary, atomically with the native insert.
            if ag_seen:
                for (sess, detail), uids in ag_seen.items():
                    stale = [
                        r[0] for r in db.execute(
                            "SELECT uid FROM events WHERE source=? AND session=? AND json_extract(payload,'$.detail') IS ?",
                            (source, sess, detail),
                        ) if r[0] not in uids
                    ]
                    if stale:
                        db.executemany("DELETE FROM events WHERE source=? AND uid=?",
                                       ((source, uid) for uid in stale))
            if paired.consumed:
                db.executemany("INSERT OR IGNORE INTO codex_consumed VALUES(?,?)", paired.consumed)
            for (summary_uid, owner), native_uid in paired.items():
                if (native_uid,owner) not in paired.consumed and db.execute(
                        "SELECT 1 FROM codex_consumed WHERE native_uid=? AND session=?",
                        (native_uid,owner)).fetchone():
                    continue  # A stale truncated copy has only a weaker reverse match.
                db.execute("""INSERT INTO codex_pairs VALUES(?,?,?)
                            ON CONFLICT(summary_uid,session) DO UPDATE SET native_uid=excluded.native_uid
                            WHERE native_uid!=excluded.native_uid""",
                           (summary_uid, owner, native_uid))
                db.execute("""DELETE FROM events WHERE source='Codex' AND uid=? AND session=?
                              AND EXISTS(SELECT 1 FROM events WHERE source='Codex' AND uid=? AND session=?)""",
                           (summary_uid, owner, native_uid, owner))
            if legacy:
                # A verified file can contain only an inherited replay. Its old
                # rows must also be reconciled even if the new parser emits none.
                try:
                    for old_key in migration.old_codex_ids(path):
                        if db.execute("DELETE FROM legacy_codex WHERE uid=?", (old_key,)).rowcount:
                            db.execute("DELETE FROM events WHERE source='Codex' AND uid=?", (old_key,))
                except adapters.UnsupportedFormat:
                    # Anything beyond the old parser's readable prefix keeps its
                    # legacy marker. New supported measurements can still commit.
                    pass
            if db.total_changes != changes_before:
                db.execute("UPDATE meta SET v=v+1 WHERE k='revision'")
            if source == "Antigravity":
                db.execute("DELETE FROM ag_hints WHERE path=?", (str(path),))
            db.execute("INSERT OR REPLACE INTO files(source,path,size,mtime,error) VALUES(?,?,?,?,?)",
                       (source,str(path),stat.st_size,version,""))
        if cursor and cursor.context is not None:
            self._retain_cursor(self._codex_cursors,path,cursor)
        # Signal only after the import commits. No log-derived IDs leave the machine.
        if unknown:
            self.notice_models(unknown)

    def request_scan(self, after_current=False, *, incremental=False):
        with self.lock:
            if self.state["scanning"]:
                if after_current:
                    self._rescan_requested = True
                return self.state.copy()
            self.state.update(scanning=True, message="正在查找本地用量记录")
        threading.Thread(target=self._scan, kwargs={"incremental":incremental}, daemon=True, name="local-import").start()
        return self.status()

    def _index_session_summaries(self, *, incremental=False):
        # Use independent file markers: upgrading must backfill old conversations
        # without replaying already-accounted events or changing their prices.
        with self.db() as db:
            sessions = collections.defaultdict(set)
            for source,session in db.execute("SELECT DISTINCT source,session FROM events"):
                if source in SUMMARY_SOURCES and session != "未知会话":
                    sessions[source].add(session)
            previous = {(s,p):v for s,p,v in db.execute("SELECT source,path,signature FROM summary_files")}
            inputs = [(source,Path(path)) for source,path in db.execute(
                "SELECT source,path FROM files WHERE present=1 AND error='' ORDER BY rowid DESC")
                if source in sessions and not path.lower().endswith(".csv")]
        indexes = []
        if "Codex" in sessions:
            home = Path(os.environ.get("CODEX_HOME") or Path.home()/".codex")
            homes = {home}
            for source,path in inputs:
                if source == "Codex":
                    for directory in path.parents:
                        if directory.name in ("sessions","archived_sessions"):
                            homes.add(directory.parent)
                            break
            for directory in sorted(homes):
                indexes.append(("Codex",directory/"session_index.jsonl"))
                indexes.extend(("Codex",path) for path in directory.glob("state_*.sqlite")
                               if path.stem.removeprefix("state_").isdigit())
            # Newly metered sessions may already have a title in an unchanged index.
            index_scope = hashlib.sha256(json.dumps(sorted(sessions["Codex"])).encode()).hexdigest()
        tasks = []
        failures = 0
        for source,path in dict.fromkeys(indexes + inputs):
            try:
                stat = path.stat()
                signature = f"3:{stat.st_size}:{stat.st_mtime_ns}"
                if source == "Antigravity":
                    for related in sorted(adapters.related_files(source,path)):
                        side = related.stat()
                        signature += f":{related.name}:{side.st_size}:{side.st_mtime_ns}"
                if (source,path) in indexes:
                    signature += ":" + index_scope
                newest = stat.st_mtime_ns
                if path.suffix.lower() in (".db",".sqlite",".sqlite3",".vscdb"):
                    try:
                        wal = Path(str(path)+"-wal").stat()
                    except FileNotFoundError:
                        pass
                    else:
                        newest = max(newest,wal.st_mtime_ns)
                        signature += f":{wal.st_size}:{wal.st_mtime_ns}"
                recheck = not incremental and path in self._topic_cursors and self._topic_cursors[path].resumed
                if recheck or previous.get((source,str(path))) != signature:
                    tasks.append((source,path,signature,newest))
            except FileNotFoundError:
                continue
            except OSError:
                failures += 1
        tasks.sort(key=lambda t: ((t[0],t[1]) not in indexes,-t[3]))
        for i,(source,path,signature,newest) in enumerate(tasks,1):
            self._update(message=f"正在补齐会话摘要（{i}/{len(tasks)}）")
            try:
                checkpoint = self._topic_cursors.pop(path,None)
                if incremental and source=="Codex" and path.suffix==".jsonl" and (source,path) not in indexes:
                    checkpoint = checkpoint or adapters.AppendCheckpoint()
                    descriptions = session_summaries.read_summaries(source,path,cursor=checkpoint)
                else:
                    checkpoint = None
                    descriptions = session_summaries.read_summaries(source,path)
                parents = None
                if (source,path) in indexes and path.suffix == ".sqlite":
                    parents = self._read_codex_parents(path)
                rows = []
                for session,(summary,kind) in descriptions.items():
                    if session not in sessions[source] or not summary or kind not in ("summary","title"):
                        continue
                    priority = 3 if kind == "summary" else 2 if path.name == "session_index.jsonl" else 1
                    rows.append((source,str(path),session,summary,kind,priority,newest))
                with self.db() as db:
                    if parents is not None:
                        db.execute("DELETE FROM codex_thread_parents WHERE path=?", (str(path),))
                        db.executemany("INSERT INTO codex_thread_parents VALUES(?,?,?,?)",
                                       ((str(path),child,parent,newest) for child,parent in parents
                                        if child in sessions[source] and child != parent))
                    db.execute("DELETE FROM session_descriptions WHERE source=? AND path=?", (source,str(path)))
                    db.executemany("INSERT INTO session_descriptions VALUES(?,?,?,?,?,?,?)", rows)
                    db.execute("INSERT OR REPLACE INTO summary_files VALUES(?,?,?)", (source,str(path),signature))
                if checkpoint and checkpoint.context is not None:
                    self._retain_cursor(self._topic_cursors,path,checkpoint)
            except Exception:
                # A locked DB or incomplete compressed file must retain its last
                # successful summary and be retried on the next background scan.
                failures += 1
        return failures

    @staticmethod
    def _read_codex_parents(path):
        # Only use explicit spawn edges, never timestamps, projects or similar titles.
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.5)) as state:
            columns = {r[1] for r in state.execute("PRAGMA table_info(thread_spawn_edges)")}
            if not {"parent_thread_id","child_thread_id"} <= columns:
                return []
            return list(state.execute("""SELECT child_thread_id,MIN(parent_thread_id)
                FROM thread_spawn_edges WHERE parent_thread_id IS NOT NULL GROUP BY child_thread_id
                HAVING COUNT(DISTINCT parent_thread_id)=1"""))

    @staticmethod
    def _parent_topic(db, session, descriptions):
        visited = {session}
        while len(visited) <= 32:
            edge = db.execute("""SELECT parent FROM codex_thread_parents WHERE child=?
                ORDER BY mtime DESC,path LIMIT 1""",(session,)).fetchone()
            if not edge or edge[0] in visited:
                break
            session = edge[0]
            visited.add(session)
            key = ("Codex",session)
            if key not in descriptions:
                row = db.execute("""SELECT summary,kind FROM session_descriptions
                    WHERE source='Codex' AND session=? ORDER BY priority DESC,mtime DESC,path LIMIT 1""",
                    (session,)).fetchone()
                descriptions[key] = tuple(row) if row else (None,None)
            topic = descriptions[key][0]
            if topic:
                return topic,"parent"
        return None,None

    def _scan(self, *, incremental=False):
        try:
            with self.worker_lock:
                roots = {name:list(paths) for name,paths in adapters.discover().items()}
                for name,paths in extra_sources.discover(self.directory).items():
                    roots.setdefault(name,[]).extend(paths)
                tasks, errors = [], collections.Counter()
                with self.db() as db:
                    previous = {(r["source"],r["path"]):(r["size"],r["mtime"],r["error"])
                                for r in db.execute("SELECT * FROM files")}
                    db.execute("UPDATE notes SET nfiles=0")
                    db.execute("UPDATE files SET present=0")
                    for source, paths in roots.items():
                        paths = list(dict.fromkeys(map(Path, paths)))
                        note_fn = extra_sources.note if extra_sources.handles(source) else getattr(adapters, "source_note", None)
                        note = note_fn(source) if callable(note_fn) else ""
                        db.execute("INSERT OR REPLACE INTO notes VALUES(?,?,?)",
                                   (source,len(paths),str(note or "")))
                        for path in paths:
                            db.execute("UPDATE files SET present=1 WHERE source=? AND path=?", (source,str(path)))
                            try:
                                stat = path.stat()
                                version = self._file_version(source, path, stat)
                                marker = previous.get((source,str(path)))
                                cursor = self._codex_cursors.get(path) if source=="Codex" else None
                                recheck = cursor and (cursor.identity_for(stat)!=cursor.identity or
                                                      (not incremental and cursor.resumed))
                                if recheck or not marker or marker[:2] != (stat.st_size,version) or marker[2] not in ("","NoMeasuredUsage","UnsupportedFormat"):
                                    tasks.append((source,path,stat,version))
                            except OSError:
                                errors[source] += 1
                tasks.sort(key=lambda item:item[2].st_mtime, reverse=True)
                for i,(source,path,stat,version) in enumerate(tasks,1):
                    self._update(message=f"正在读取{source}（{i}/{len(tasks)}）")
                    try:
                        # Scheduled scans can reuse the same committed append
                        # state as Boost. Explicit refreshes still reparse changes.
                        try:
                            self._import_file(source,path,stat,version,live=incremental and source=="Codex")
                        except adapters.ReplayCodex:
                            self._import_file(source,path,stat,version)
                    except Exception as exc:
                        if type(exc).__name__ not in ("NoMeasuredUsage","UnsupportedFormat"):
                            errors[source] += 1
                        hints = set()
                        if source == "Antigravity" and type(exc).__name__ in ("NoMeasuredUsage","UnsupportedFormat"):
                            try:
                                hints = {pricing.canonical_model(m) for m in adapters.antigravity_models(path)
                                         if pricing.provider_for(m)}
                                self.notice_models(hints)
                            except (ValueError, OSError, sqlite3.Error, TypeError, OverflowError):
                                pass
                        with self.db() as db:
                            if source == "Antigravity":
                                db.execute("DELETE FROM ag_hints WHERE path=?", (str(path),))
                                db.executemany("INSERT INTO ag_hints VALUES(?,?)", [(str(path), m) for m in hints])
                            db.execute("INSERT OR REPLACE INTO files(source,path,size,mtime,error) VALUES(?,?,?,?,?)",
                                       (source,str(path),stat.st_size,version,type(exc).__name__))
                stamp = now()
                with self.db() as db:
                    session_projects.reconcile(db, roots.get("Antigravity", []))
                    db.execute("INSERT OR REPLACE INTO meta VALUES('updated',?)",(stamp,))
                message = f"已完成扫描，本次读取{len(tasks)}个文件"
                if errors:
                    message += "，部分文件读取失败（" + "、".join(f"{s} {n}" for s,n in errors.items()) + "）"
            failures = self._index_session_summaries(incremental=incremental)
            if failures:
                message += f"，{failures}个摘要来源待重试"
            self._update(updated=stamp,message=message)
        except Exception as exc:
            self._update(message=f"扫描中断（{type(exc).__name__}），可重新扫描")
        finally:
            with self.lock:
                self.state["scanning"] = False
                self.change_id += 1
                again = self._rescan_requested
                self._rescan_requested = False
            if again:
                self.request_scan()

    def price_status(self):
        with self.lock:
            return dict(self._price_status, refreshing=self.price_busy)

    def refresh_prices(self):
        with self.lock:
            if self.price_busy:
                return dict(self._price_status,refreshing=True)
            self.price_busy = True
            self.new_model_check.clear()
            self._price_status = dict(state="refreshing", message="正在核对厂商价格",
                                      completedSources=0, totalSources=len(pricing.URLS),
                                      verifiedCount=0, totalModels=len(self.catalog), changedModels=[], failedSources=[])
        threading.Thread(target=self._refresh_prices, daemon=True, name="price-update").start()
        return self.price_status()

    def _price_progress(self, completed, verified):
        with self.lock:
            self._price_status.update(completedSources=completed, verifiedCount=verified)

    def _refresh_prices(self):
        started = dt.datetime.now(ZONE).isoformat(timespec="seconds")
        try:
            # Network fetches do not occupy the SQLite writer or delay log discovery.
            outcome = pricing.refresh(self.directory, self._price_progress)
            updated = pricing.catalog(self.directory)
            book = pricing.RateBook(self.directory,updated)
            with self.worker_lock, self.price_lock:
                old = self.catalog,self.rate_book
                self.catalog,self.rate_book = updated,book
                try:
                    with self.db() as db:
                        self._sync_rates(db)
                except Exception:
                    self.catalog,self.rate_book = old
                    raise
        except Exception as exc:
            outcome = dict(state="failed", message=f"更新价格未完成（{type(exc).__name__}），可重试",
                           attempted=started)
        with self.lock:
            self._price_status.update(outcome)
            self.price_busy = False
            self.change_id += 1

    def _historical(self, db):
        # All four reads share the caller's SQLite snapshot. Reuse it across
        # dashboard polls while a scan has not committed any usage or price changes.
        revision = db.execute("SELECT v FROM meta WHERE k='revision'").fetchone()[0]
        with self._summary_lock:
            if self._summary and self._summary[0] == revision:
                return self._summary[1]
            days, model_groups, sources = {}, {}, {}
            inferred_days = collections.Counter()
            for row in db.execute("""SELECT day,source,model,company,SUM(tokens) AS tokens,
                    SUM(CASE WHEN cost IS NULL THEN 0 ELSE tokens END) AS pricedTokens,
                    COALESCE(SUM(cost),0) AS cost,COUNT(*) AS events FROM events
                    GROUP BY day,source,model,company ORDER BY day,source,model,company"""):
                day,source,model,company = row["day"],row["source"],row["model"],row["company"]
                days[day] = days.get(day,0) + row["tokens"]
                group = model_groups.setdefault((source,model,company),empty_group(source=source,model=model,company=company))
                if row["pricedTokens"] and (self.rate_book.lookup(model, day) or {}).get("evidenceState") == "inferred":
                    inferred_days[day] += row["pricedTokens"]
                    group["inferredTokens"] = group.get("inferredTokens", 0) + row["pricedTokens"]
                for field in ("tokens","pricedTokens","cost","events"):
                    group[field] += row[field]
                summary = sources.setdefault(source,dict(source=source,first=day,last=day,events=0,tokens=0))
                summary["last"] = day
                summary["events"] += row["events"]
                summary["tokens"] += row["tokens"]
            history = [dict(date=d,tokens=t) for d,t in days.items()]
            models = rank(model_groups.values())
            self._summary = revision, (history,models,sources,inferred_days)
            return self._summary[1]

    def data(self, day, days, *, trend_end=None):
        day_value = dt.date.fromisoformat(day)
        end = dt.date.fromisoformat(trend_end) if trend_end else day_value
        if not 0 <= (end-day_value).days < days:
            raise ValueError("选中日期不在趋势区间内")
        start = end - dt.timedelta(days=days-1)
        today = dt.datetime.now(ZONE).date().isoformat()
        with self.price_lock, self.db() as db:
            db.execute("BEGIN")
            totals = empty_group()
            models, projects, sessions = {}, {}, {}
            for row in db.execute("SELECT source,model,project,session,tokens,company,cost FROM events WHERE day=?",(day,)):
                inferred = (self.rate_book.lookup(row["model"], day) or {}).get("evidenceState") == "inferred"
                add(totals,row,inferred)
                m = (row["model"],row["company"],row["source"])
                p = row["project"]
                s = (row["session"],row["model"],row["source"],p)
                add(models.setdefault(m,empty_group(model=m[0],company=m[1],source=m[2])),row,inferred)
                add(projects.setdefault(p,empty_group(project=p)),row,inferred)
                add(sessions.setdefault(s,empty_group(session=s[0],model=s[1],source=s[2],project=p)),row,inferred)
            descriptions = {}
            for source,session,summary,kind in db.execute("""
                    SELECT source,session,summary,kind FROM session_descriptions
                    WHERE (source,session) IN (SELECT DISTINCT source,session FROM events WHERE day=?)
                    ORDER BY priority DESC,mtime DESC,path""",(day,)):
                descriptions.setdefault((source,session),(summary,kind))
            inherited = {}
            for group in sessions.values():
                key = (group["source"],group["session"])
                label = descriptions.get(key,(None,None))
                if not label[0] and key[0] == "Codex":
                    if key not in inherited:
                        inherited[key] = self._parent_topic(db,key[1],descriptions)
                    label = inherited[key]
                group["summary"],group["summaryKind"] = label
            session_projects.attach_labels(db, sessions.values(), day, ZONE)
            daily = {r["date"]:dict(r) for r in db.execute("""SELECT day AS date, SUM(tokens) AS tokens,
                SUM(CASE WHEN cost IS NULL THEN 0 ELSE tokens END) AS pricedTokens,
                COALESCE(SUM(cost),0) AS cost,COUNT(*) AS events FROM events
                WHERE day BETWEEN ? AND ? OR day=? GROUP BY day""",(start.isoformat(),end.isoformat(),today))}
            # Keep the sidebar and all visible points in the same read transaction.
            history,all_models,counts,inferred_days = self._historical(db)
            for label, row in daily.items():
                if inferred_days[label]:
                    row["inferredTokens"] = inferred_days[label]
            today_totals = daily.get(today, empty_group()).copy()
            today_totals.pop("date", None)
            trend = []
            for i in range(days):
                label = (start+dt.timedelta(days=i)).isoformat()
                trend.append(daily.get(label,empty_group(date=label)))
            usage, priced = collections.Counter(), collections.Counter()
            for group in models.values():
                usage[group["model"]] += group["tokens"]
                priced[group["model"]] += group["pricedTokens"]
            # Do not mutate the date lookup cache when annotating rows with usage.
            catalog = [dict(self.rate_book.lookup(name, day), usedTokens=usage[name], pricedTokens=priced[name])
                       for name in self.rate_book.latest]
            ag_hints = [row[0] for row in db.execute("""SELECT DISTINCT h.model FROM ag_hints h
                JOIN files f ON f.source='Antigravity' AND f.path=h.path AND f.present=1 ORDER BY h.model""")]
            for name in dict.fromkeys([m["model"] for m in all_models] + ag_hints):
                if name in self.rate_book.latest or (name == "未知模型" and not usage[name]):
                    continue
                provider = pricing.provider_for(name)
                url = pricing.URLS.get(provider, "")
                catalog.append(dict(model=name, title=name, company=provider or "未知", url=url, evidenceUrl=url,
                                    applicable=False, evidenceState="unpriced", priceSource="待核实官方价格",
                                    usedTokens=usage[name], pricedTokens=priced[name]))
            # Only enrich these copies, never the cached rate evidence.
            for row in catalog:
                launch = historical_rates.CATALOG_RELEASES.get(row["model"])
                if launch:
                    row["releasedOn"], row["releaseUrl"] = launch
            catalog.sort(key=lambda row: -row["usedTokens"])
            notes = {r["source"]:r for r in db.execute("SELECT * FROM notes")}
            failures = dict(db.execute("SELECT source,COUNT(*) FROM files WHERE present=1 AND error NOT IN ('','NoMeasuredUsage','UnsupportedFormat') GROUP BY source"))
            gaps = dict(db.execute("SELECT source,COUNT(*) FROM files WHERE present=1 AND error IN ('NoMeasuredUsage','UnsupportedFormat') GROUP BY source"))
            legacy_count = db.execute("SELECT count(*) FROM legacy_codex").fetchone()[0]
            sources = []
            for source in dict.fromkeys([*SOURCE_NAMES,*notes,*counts]):
                item = dict(counts.get(source,dict(source=source,events=0,tokens=0,first=None,last=None)))
                note = notes.get(source)
                item.update(files=note["nfiles"] if note else 0,note=note["note"] if note else "等待读取")
                if failures.get(source):
                    item["note"] += f" · {failures[source]}个文件上次读取失败"
                if gaps.get(source):
                    item["note"] += f" · {gaps[source]}个文件缺少可读用量或格式未支持"
                if source == "Codex" and legacy_count:
                    item["note"] += f" · {legacy_count}条历史记录沿用旧账，尚未按原日志核对"
                if source.startswith("外部用量 · "):
                    item["note"] = "通过CSV导入的用量"
                sources.append(item)
        return dict(date=day,today=today,todayTotals=today_totals,days=days,
                    totals=totals,trend=trend,models=rank(models.values()),allModels=all_models,projects=rank(projects.values()),
                    unmeteredAntigravity=ag_hints,sources=sources,prices=catalog,sessions=rank(sessions.values()),history=history,
                    status=self.status(),priceStatus=self.price_status())

    def receipt(self,day,model=None,source=None,period="day",company=None):
        query = "SELECT * FROM events WHERE 1=1"
        args = []
        if period != "all":
            query += " AND day=?"
            args.append(day)
        for field,value in [("model",model),("source",source),("company",company)]:
            if value:
                query += f" AND {field}=?"
                args.append(value)
        rows = {}
        with self.priced_snapshot() as (db, book):
            for rec in db.execute(query,args):
                event = json.loads(rec["payload"])
                event["model"] = rec["model"]
                quote = pricing.quote_row(event,book.lookup(rec["model"],rec["day"]))
                key = (rec["model"],rec["source"])
                row = rows.setdefault(key,empty_group(model=key[0],source=key[1],company=rec["company"],
                    url=quote.get("url") or "",notes=set(),pieces={},evidence={}))
                add(row,rec,quote.get("evidenceState") == "inferred")
                if quote.get("cost") is not None:
                    proof = {k:quote.get(k) for k in ("url","checked","effectiveFrom","effectiveTo","termsUrl",
                                                       "evidenceState","observedBefore","observedAfter","priceSource")}
                    row["evidence"][tuple(proof.values())] = proof
                if quote.get("note"):
                    row["notes"].add(quote["note"].split(" · ",1)[0])
                for item in quote.get("items") or []:
                    label = item["label"]
                    rate = item.get("rate")
                    band = quote.get("band","标准档")
                    part = row["pieces"].setdefault((label,rate,band),dict(label=label,tokens=0,cost=0,rate=rate,band=band))
                    part["tokens"] += item["tokens"]
                    part["cost"] += item["cost"] or 0
        for row in rows.values():
            row["items"] = list(row.pop("pieces").values())
            row["note"] = " · ".join(sorted(row.pop("notes")))
            row["evidence"] = list(row["evidence"].values())
            if len(row["evidence"])==1:
                row.update(row["evidence"][0])
        return dict(date="全部历史" if period=="all" else day,rows=rank(rows.values()))

