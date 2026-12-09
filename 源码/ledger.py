"""Local, idempotent usage ledger. Source files are opened only by the adapters."""
from __future__ import annotations

import collections
import datetime as dt
import hashlib
import json
import math
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

import adapters
import extra_sources
import pricing
import migration

ZONE = dt.timezone(dt.timedelta(hours=8))
SOURCE_NAMES = ("Codex", "Claude Code", "Antigravity")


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


def add(group, row):
    group["events"] += 1
    group["tokens"] += row["tokens"]
    if row["cost"] is not None:
        group["pricedTokens"] += row["tokens"]
        group["cost"] += row["cost"]


def rank(groups):
    return sorted(groups, key=lambda row: (-row["tokens"], -row["events"]))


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
                CREATE INDEX IF NOT EXISTS ix_usage_rollup ON events(day,source,model,company,tokens,cost);
                CREATE TABLE IF NOT EXISTS files(
                    source TEXT, path TEXT, size INTEGER, mtime TEXT, error TEXT,
                    PRIMARY KEY(source,path));
                CREATE TABLE IF NOT EXISTS notes(source TEXT PRIMARY KEY, nfiles INTEGER, note TEXT);
                CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
                CREATE TABLE IF NOT EXISTS legacy_codex(uid TEXT PRIMARY KEY);
            """)
            if not any(row["name"] == "present" for row in db.execute("PRAGMA table_info(files)")):
                db.execute("ALTER TABLE files ADD COLUMN present INTEGER NOT NULL DEFAULT 1")
            if not db.execute("SELECT 1 FROM meta WHERE k='format_101'").fetchone():
                db.execute("INSERT OR IGNORE INTO legacy_codex SELECT uid FROM events WHERE source='Codex'")
                db.execute("INSERT INTO meta VALUES('format_101','1')")
            db.execute("INSERT OR IGNORE INTO meta VALUES('revision','0')")
            stamp = db.execute("SELECT v FROM meta WHERE k='updated'").fetchone()
            if stamp:
                self.state["updated"] = stamp[0]
            self._sync_rates(db)
        self.worker_lock = threading.Lock()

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
            return self.state.copy()

    def _update(self, **kwargs):
        with self.lock:
            self.state.update(kwargs)

    def quote_event(self,event,day):
        return pricing.quote_row(event,self.rate_book.lookup(event.get("model"),day))

    def _price(self, event,day):
        quoted = self.quote_event(event,day)
        cost = quoted.get("cost")
        if cost is not None and (not math.isfinite(cost) or cost < 0):
            raise ValueError("费率计算结果无效")
        return quoted.get("company") or "未知", cost

    def _sync_rates(self, db):
        signature = "1.1.0-daily:" + hashlib.sha256(json.dumps(self.rate_book.signature_rows(),sort_keys=True).encode()).hexdigest()
        prior = db.execute("SELECT v FROM meta WHERE k='price_signature'").fetchone()
        if prior and prior[0] == signature:
            return
        for row in db.execute("SELECT rowid,day,payload FROM events"):
            company,cost = self._price(json.loads(row["payload"]),row["day"])
            db.execute("UPDATE events SET company=?,cost=? WHERE rowid=?", (company,cost,row["rowid"]))
        db.execute("INSERT OR REPLACE INTO meta VALUES('price_signature',?)", (signature,))
        db.execute("UPDATE meta SET v=v+1 WHERE k='revision'")

    def _import_file(self, source, path, stat, version):
        # The file marker commits together with its rows. An interrupted scan retries
        # the entire file, and identical IDs never create a second ledger entry.
        with self.db() as db:
            parse = extra_sources.parse_file if extra_sources.handles(source) else adapters.parse_file
            replaced_sessions = set()
            legacy = source == "Codex" and db.execute("SELECT 1 FROM legacy_codex LIMIT 1").fetchone()
            changes_before = db.total_changes
            for event in parse(source, path):
                imported = path.suffix.lower() == ".csv" and bool(event.get("tool"))
                event_source = "外部用量 · " + event["tool"] if imported else source
                event = dict(event, source=event_source)
                key = event["key"]
                tokens = int(event["total"])
                if imported and key and tokens == 0:
                    db.execute("DELETE FROM events WHERE source=? AND uid=?", (event_source,str(key)))
                if not key or tokens <= 0:
                    continue
                if legacy:
                    db.execute("DELETE FROM legacy_codex WHERE uid=?", (str(key),))
                day = usage_day(event["ts"])
                model = event.get("model") or "未知模型"
                event["model"] = model
                project = event.get("project") or "未归属项目"
                session = event.get("session") or "未知会话"
                if source == "Antigravity" and session not in replaced_sessions:
                    # DB and transcript can describe the same generation with different IDs.
                    # The adapter chooses one full, measurable source per client/session.
                    db.execute("DELETE FROM events WHERE source=? AND session=? AND json_extract(payload,'$.detail')=?",
                               (source,session,event.get("detail")))
                    replaced_sessions.add(session)
                company, cost = self._price(event,day)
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
            db.execute("INSERT OR REPLACE INTO files(source,path,size,mtime,error) VALUES(?,?,?,?,?)",
                       (source,str(path),stat.st_size,version,""))

    def request_scan(self, after_current=False):
        with self.lock:
            if self.state["scanning"]:
                if after_current:
                    self._rescan_requested = True
                return self.state.copy()
            self.state.update(scanning=True, message="正在查找本地用量记录")
        threading.Thread(target=self._scan, daemon=True, name="local-import").start()
        return self.status()

    def _scan(self):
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
                                generation = "1.1.0" if extra_sources.handles(source) else "1.0.1"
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
                                marker = previous.get((source,str(path)))
                                if not marker or marker[:2] != (stat.st_size,version) or marker[2] not in ("","NoMeasuredUsage","UnsupportedFormat"):
                                    tasks.append((source,path,stat,version))
                            except OSError:
                                errors[source] += 1
                tasks.sort(key=lambda item:item[2].st_mtime, reverse=True)
                for i,(source,path,stat,version) in enumerate(tasks,1):
                    self._update(message=f"正在读取{source}（{i}/{len(tasks)}）")
                    try:
                        self._import_file(source,path,stat,version)
                    except Exception as exc:
                        if type(exc).__name__ not in ("NoMeasuredUsage","UnsupportedFormat"):
                            errors[source] += 1
                        with self.db() as db:
                            db.execute("INSERT OR REPLACE INTO files(source,path,size,mtime,error) VALUES(?,?,?,?,?)",
                                       (source,str(path),stat.st_size,version,type(exc).__name__))
                stamp = now()
                with self.db() as db:
                    db.execute("INSERT OR REPLACE INTO meta VALUES('updated',?)",(stamp,))
                message = f"已完成扫描，本次读取{len(tasks)}个文件"
                if errors:
                    message += "，部分文件读取失败（" + "、".join(f"{s} {n}" for s,n in errors.items()) + "）"
                self._update(updated=stamp,message=message)
        except Exception as exc:
            self._update(message=f"扫描中断（{type(exc).__name__}），可重新扫描")
        finally:
            with self.lock:
                self.state["scanning"] = False
                again = self._rescan_requested
                self._rescan_requested = False
            if again:
                self.request_scan()

    def price_status(self):
        result = dict(pricing.status(self.directory))
        with self.lock:
            result["refreshing"] = self.price_busy
        return result

    def refresh_prices(self):
        with self.lock:
            if self.price_busy:
                return {"refreshing":True}
            self.price_busy = True
        threading.Thread(target=self._refresh_prices, daemon=True, name="price-update").start()
        return {"refreshing":True}

    def _refresh_prices(self):
        try:
            # Network fetches do not occupy the SQLite writer or delay log discovery.
            pricing.refresh(self.directory)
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
            self._update(message=f"更新价格未完成（{type(exc).__name__}），可重试")
        finally:
            with self.lock:
                self.price_busy = False

    def _historical(self, db):
        # All four reads share the caller's SQLite snapshot. Reuse it across
        # dashboard polls while a scan has not committed any usage or price changes.
        revision = db.execute("SELECT v FROM meta WHERE k='revision'").fetchone()[0]
        with self._summary_lock:
            if self._summary and self._summary[0] == revision:
                return self._summary[1]
            days, model_groups, sources = {}, {}, {}
            for row in db.execute("""SELECT day,source,model,company,SUM(tokens) AS tokens,
                    SUM(CASE WHEN cost IS NULL THEN 0 ELSE tokens END) AS pricedTokens,
                    COALESCE(SUM(cost),0) AS cost,COUNT(*) AS events FROM events
                    GROUP BY day,source,model,company ORDER BY day,source,model,company"""):
                day,source,model,company = row["day"],row["source"],row["model"],row["company"]
                days[day] = days.get(day,0) + row["tokens"]
                group = model_groups.setdefault((source,model,company),empty_group(source=source,model=model,company=company))
                for field in ("tokens","pricedTokens","cost","events"):
                    group[field] += row[field]
                summary = sources.setdefault(source,dict(source=source,first=day,last=day,events=0,tokens=0))
                summary["last"] = day
                summary["events"] += row["events"]
                summary["tokens"] += row["tokens"]
            history = [dict(date=d,tokens=t) for d,t in days.items()]
            models = rank(model_groups.values())
            self._summary = revision, (history,models,sources)
            return self._summary[1]

    def data(self, day, days):
        day_value = dt.date.fromisoformat(day)
        start = day_value - dt.timedelta(days=days-1)
        with self.price_lock, self.db() as db:
            db.execute("BEGIN")
            catalog = [self.rate_book.lookup(row["model"],day) for row in self.catalog]
            totals = empty_group()
            models, projects, sessions = {}, {}, {}
            for row in db.execute("SELECT source,model,project,session,tokens,company,cost FROM events WHERE day=?",(day,)):
                add(totals,row)
                m = (row["model"],row["company"],row["source"])
                p = row["project"]
                s = (row["session"],row["model"],row["source"],p)
                add(models.setdefault(m,empty_group(model=m[0],company=m[1],source=m[2])),row)
                add(projects.setdefault(p,empty_group(project=p)),row)
                add(sessions.setdefault(s,empty_group(session=s[0],model=s[1],source=s[2],project=p)),row)
            daily = {r["date"]:dict(r) for r in db.execute("""SELECT day AS date, SUM(tokens) AS tokens,
                SUM(CASE WHEN cost IS NULL THEN 0 ELSE tokens END) AS pricedTokens,
                COALESCE(SUM(cost),0) AS cost,COUNT(*) AS events FROM events
                WHERE day BETWEEN ? AND ? GROUP BY day""",(start.isoformat(),day))}
            trend = []
            for i in range(days):
                label = (start+dt.timedelta(days=i)).isoformat()
                trend.append(daily.get(label,empty_group(date=label)))
            history,all_models,counts = self._historical(db)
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
        return dict(date=day,today=dt.datetime.now(ZONE).date().isoformat(),days=days,
                    totals=totals,trend=trend,models=rank(models.values()),allModels=all_models,projects=rank(projects.values()),
                    sources=sources,prices=catalog,sessions=rank(sessions.values()),history=history,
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
        with self.price_lock, self.db() as db:
            for rec in db.execute(query,args):
                event = json.loads(rec["payload"])
                quote = self.quote_event(event,rec["day"])
                key = (rec["model"],rec["source"])
                row = rows.setdefault(key,empty_group(model=key[0],source=key[1],company=rec["company"],
                    url=quote.get("url") or "",notes=set(),pieces={},evidence={}))
                add(row,rec)
                if quote.get("cost") is not None:
                    proof = {k:quote.get(k) for k in ("url","checked","effectiveFrom","effectiveTo","termsUrl")}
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

