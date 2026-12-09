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
        self.price_lock = threading.Lock()
        self.state = {"scanning": False, "message": "准备就绪", "updated": ""}
        self.price_busy = False
        self.catalog = pricing.catalog(self.directory)
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS events(
                    source TEXT, uid TEXT, day TEXT NOT NULL, model TEXT NOT NULL,
                    project TEXT NOT NULL, session TEXT NOT NULL, tokens INTEGER NOT NULL,
                    company TEXT, cost REAL, payload TEXT NOT NULL,
                    PRIMARY KEY(source,uid));
                CREATE INDEX IF NOT EXISTS ix_events_day ON events(day);
                CREATE TABLE IF NOT EXISTS files(
                    source TEXT, path TEXT, size INTEGER, mtime TEXT, error TEXT,
                    PRIMARY KEY(source,path));
                CREATE TABLE IF NOT EXISTS notes(source TEXT PRIMARY KEY, nfiles INTEGER, note TEXT);
                CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
            """)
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

    def _price(self, event):
        quoted = pricing.quote(event, self.catalog)
        cost = quoted.get("cost")
        if cost is not None and (not math.isfinite(cost) or cost < 0):
            raise ValueError("费率计算结果无效")
        return quoted.get("company") or "未知", cost

    def _sync_rates(self, db):
        signature = hashlib.sha256(json.dumps(self.catalog,sort_keys=True).encode()).hexdigest()
        prior = db.execute("SELECT v FROM meta WHERE k='price_signature'").fetchone()
        if prior and prior[0] == signature:
            return
        for row in db.execute("SELECT rowid,payload FROM events"):
            company,cost = self._price(json.loads(row["payload"]))
            db.execute("UPDATE events SET company=?,cost=? WHERE rowid=?", (company,cost,row["rowid"]))
        db.execute("INSERT OR REPLACE INTO meta VALUES('price_signature',?)", (signature,))

    def _import_file(self, source, path, stat, version):
        # The file marker commits together with its rows. An interrupted scan retries
        # the entire file, and identical IDs never create a second ledger entry.
        with self.db() as db:
            parse = extra_sources.parse_file if source in ("Cursor","外部用量","VS Code Chat") else adapters.parse_file
            replaced_sessions = set()
            for event in parse(source, path):
                event_source = "外部用量 · " + event["tool"] if source == "外部用量" else source
                event = dict(event, source=event_source)
                key = event["key"]
                tokens = int(event["total"])
                if not key or tokens <= 0:
                    continue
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
                company, cost = self._price(event)
                db.execute("""INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(source,uid) DO UPDATE SET day=excluded.day,
                    model=excluded.model,project=excluded.project,session=excluded.session,
                    tokens=excluded.tokens,company=excluded.company,cost=excluded.cost,
                    payload=excluded.payload
                    WHERE excluded.payload != events.payload
                    AND (excluded.source != 'Claude Code' OR excluded.tokens >= events.tokens)
                    AND (excluded.cost IS NOT NULL OR events.cost IS NULL OR
                         excluded.model=events.model)""",
                    (event_source,str(key),day,model,project,session,tokens,company,cost,
                     json.dumps(event,ensure_ascii=False,separators=(",",":"))))
            db.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?)",
                       (source,str(path),stat.st_size,version,""))

    def request_scan(self):
        with self.lock:
            if self.state["scanning"]:
                return self.state.copy()
            self.state.update(scanning=True, message="正在查找本地用量记录")
        threading.Thread(target=self._scan, daemon=True, name="local-import").start()
        return self.status()

    def _scan(self):
        try:
            with self.worker_lock:
                roots = dict(adapters.discover())
                roots.update(extra_sources.discover(self.directory))
                tasks, errors = [], collections.Counter()
                with self.db() as db:
                    previous = {(r["source"],r["path"]):(r["size"],r["mtime"],r["error"])
                                for r in db.execute("SELECT * FROM files")}
                    for source, paths in roots.items():
                        paths = list(dict.fromkeys(map(Path, paths)))
                        note_fn = extra_sources.note if source in ("Cursor","外部用量","VS Code Chat") else getattr(adapters, "source_note", None)
                        note = note_fn(source) if callable(note_fn) else ""
                        db.execute("INSERT OR REPLACE INTO notes VALUES(?,?,?)",
                                   (source,len(paths),str(note or "")))
                        for path in paths:
                            try:
                                stat = path.stat()
                                version = str(stat.st_mtime_ns)
                                related = getattr(adapters,"related_files",None)
                                if source == "Antigravity" and related:
                                    for other in sorted(related(source,path)):
                                        side = Path(other).stat()
                                        version += f":{side.st_size}:{side.st_mtime_ns}"
                                if path.suffix in (".db",".vscdb"):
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
                            db.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?)",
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
            self._update(scanning=False)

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
            with self.worker_lock, self.price_lock:
                old = self.catalog
                self.catalog = updated
                try:
                    with self.db() as db:
                        self._sync_rates(db)
                except Exception:
                    self.catalog = old
                    raise
        except Exception as exc:
            self._update(message=f"更新价格未完成（{type(exc).__name__}），可重试")
        finally:
            with self.lock:
                self.price_busy = False

    def data(self, day, days):
        day_value = dt.date.fromisoformat(day)
        start = day_value - dt.timedelta(days=days-1)
        with self.db() as db:
            db.execute("BEGIN")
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
            history = [dict(r) for r in db.execute("SELECT day AS date,SUM(tokens) AS tokens FROM events GROUP BY day ORDER BY day")]
            all_models = [dict(r) for r in db.execute("""SELECT model,company,source,SUM(tokens) AS tokens,
                SUM(CASE WHEN cost IS NULL THEN 0 ELSE tokens END) AS pricedTokens,
                COALESCE(SUM(cost),0) AS cost,COUNT(*) AS events FROM events
                GROUP BY model,company,source ORDER BY tokens DESC,model,source""")]
            counts = {r["source"]:dict(r) for r in db.execute("""SELECT source,COUNT(*) AS events,
                SUM(tokens) AS tokens,MIN(day) AS first,MAX(day) AS last FROM events GROUP BY source""")}
            notes = {r["source"]:r for r in db.execute("SELECT * FROM notes")}
            failures = dict(db.execute("SELECT source,COUNT(*) FROM files WHERE error NOT IN ('','NoMeasuredUsage','UnsupportedFormat') GROUP BY source").fetchall())
            gaps = dict(db.execute("SELECT source,COUNT(*) FROM files WHERE error IN ('NoMeasuredUsage','UnsupportedFormat') GROUP BY source").fetchall())
            sources = []
            for source in dict.fromkeys([*SOURCE_NAMES,*notes,*counts]):
                item = counts.get(source,dict(source=source,events=0,tokens=0,first=None,last=None))
                note = notes.get(source)
                item.update(files=note["nfiles"] if note else 0,note=note["note"] if note else "等待读取")
                if failures.get(source):
                    item["note"] += f" · {failures[source]}个文件上次读取失败"
                if gaps.get(source):
                    item["note"] += f" · {gaps[source]}个文件缺少可读用量或格式未支持"
                if source.startswith("外部用量 · "):
                    item["note"] = "通过CSV导入的用量"
                sources.append(item)
        return dict(date=day,today=dt.datetime.now(ZONE).date().isoformat(),days=days,
                    totals=totals,trend=trend,models=rank(models.values()),allModels=all_models,projects=rank(projects.values()),
                    sources=sources,prices=self.catalog,sessions=rank(sessions.values()),history=history,
                    status=self.status(),priceStatus=self.price_status())

    def receipt(self,day,model=None,source=None,period="day"):
        query = "SELECT * FROM events WHERE 1=1"
        args = []
        if period != "all":
            query += " AND day=?"
            args.append(day)
        for field,value in [("model",model),("source",source)]:
            if value:
                query += f" AND {field}=?"
                args.append(value)
        rows = {}
        with self.price_lock, self.db() as db:
            for rec in db.execute(query,args):
                event = json.loads(rec["payload"])
                quote = pricing.quote(event,self.catalog)
                key = (rec["model"],rec["source"])
                row = rows.setdefault(key,empty_group(model=key[0],source=key[1],company=rec["company"],
                    url=quote.get("url") or "",notes=set(),pieces={}))
                add(row,rec)
                if quote.get("checked"):
                    row["checked"] = quote["checked"]
                if quote.get("note"):
                    row["notes"].add(quote["note"])
                for item in quote.get("items") or []:
                    label = item["label"]
                    rate = item.get("rate")
                    band = "长上下文档" if "长上下文档" in quote.get("note","") else "标准档"
                    part = row["pieces"].setdefault((label,rate,band),dict(label=label,tokens=0,cost=0,rate=rate,band=band))
                    part["tokens"] += item["tokens"]
                    part["cost"] += item["cost"] or 0
        for row in rows.values():
            row["items"] = list(row.pop("pieces").values())
            row["note"] = " · ".join(sorted(row.pop("notes")))
        return dict(date="全部历史" if period=="all" else day,rows=rank(rows.values()))

