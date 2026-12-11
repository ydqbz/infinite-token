"""Read recorded quota snapshots and compute opt-in aggregate usage patterns."""
import datetime as dt
import json
import math
import os
import threading
import time
from pathlib import Path

from ledger import ZONE

TAIL_BYTES = 768 * 1024
CACHE_SECONDS = 20
BASE_PROVIDERS = ("Codex", "Claude Code", "Antigravity", "TRAE CN")
RATE_LOOKBACK = 3600
MAX_SAMPLE_GAP = 900


def timestamp(value):
    try:
        if type(value) in (float, int):
            return dt.datetime.fromtimestamp(value, dt.timezone.utc).timestamp()
        obj = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return obj.timestamp() if obj.tzinfo is not None else None
    except (ValueError, OverflowError, OSError):
        return None


def number(value, upper=1e15):
    return type(value) in (float, int) and math.isfinite(value) and 0 <= value <= upper


def short_text(value, maximum):
    return isinstance(value, str) and 0 < len(value.strip()) <= maximum and value.isprintable()


def window_label(minutes, fallback):
    if not number(minutes) or not minutes:
        return fallback
    if minutes % 1440 == 0:
        return f"{minutes / 1440:g}天额度"
    if minutes % 60 == 0:
        return f"{minutes / 60:g}小时额度"
    return f"{minutes:g}分钟额度"


def quota_rows(source, record):
    """Only accept first-party metering envelopes; chat messages are untrusted."""
    when = timestamp(record.get("timestamp"))
    if when is None:
        return []
    if source == "Codex":
        payload = record.get("payload")
        if record.get("type") != "event_msg" or not isinstance(payload, dict) or payload.get("type") != "token_count":
            return []
        limits = payload.get("rate_limits")
        if not isinstance(limits, dict):
            return []
        limit_id = limits.get("limit_id")
        prefix = str(limit_id) + " · " if short_text(limit_id, 80) and limit_id != "codex" else ""
        candidates = [(prefix + window_label(w.get("window_minutes"), fallback), w.get("used_percent"), w.get("resets_at"))
                      for key, fallback in (("primary", "主要额度"), ("secondary", "次要额度"))
                      if isinstance(w := limits.get(key), dict)]
    elif source == "Claude Code" and record.get("type") not in ("user", "assistant"):
        limits = record.get("rate_limits")
        if not isinstance(limits, dict):
            return []
        candidates = [(label, w.get("used_percentage"), w.get("resets_at"))
                      for key, label in (("five_hour", "5小时额度"), ("seven_day", "7天额度"), ("spend_limit", "消费额度"))
                      if isinstance(w := limits.get(key), dict)]
    else:
        return []
    return [dict(provider=source, window=label, unit="%", remaining=round(100-used, 3),
                 resetAt=timestamp(reset), observedAt=when, origin="local")
            for label, used, reset in candidates if number(used, 100)]


def merge_window(observations):
    """Keep a bounded recent series for one source/window, within a single quota cycle."""
    latest = max(observations, key=lambda row: row["observedAt"])
    cutoff = latest["observedAt"] - RATE_LOOKBACK
    samples = {}
    for row in observations:
        if row["resetAt"] != latest["resetAt"] or row["unit"] != latest["unit"]:
            continue
        for stamp, amount in [*row.get("_samples", []), (row["observedAt"], row["remaining"])]:
            if cutoff <= stamp <= latest["observedAt"]:
                samples[stamp] = amount
    samples[latest["observedAt"]] = latest["remaining"]
    recent = []
    for stamp, amount in sorted(samples.items()):
        if recent and (stamp - recent[-1][0] > MAX_SAMPLE_GAP or amount > recent[-1][1]):
            recent.clear()
        recent.append((stamp, amount))
    # For highly granular meters retain first and last observation per minute.
    buckets = {}
    for sample in recent:
        bucket = buckets.setdefault(int(sample[0] // 60), [sample, sample])
        bucket[1] = sample
    return {**latest, "_samples": [s for pair in buckets.values() for s in dict.fromkeys(pair)]}


def public_window(row):
    data = {k: v for k, v in row.items() if k != "_samples"}
    points = row.get("_samples", [])
    data["rateSpan"] = points[-1][0] - points[0][0] if points else 0
    if data["rateSpan"] >= 60:
        data["ratePerSecond"] = (points[0][1] - points[-1][1]) / data["rateSpan"]
    return data


def tail_snapshot(path, source):
    """Bound IO and discard incomplete records, including a partially written last line."""
    with path.open("rb") as f:
        size = f.seek(0, os.SEEK_END)
        pos = max(0, size - TAIL_BYTES)
        f.seek(pos)
        data = f.read(TAIL_BYTES)
    if pos:
        data = data.partition(b"\n")[2]
    found = {}
    for line in data.split(b"\n")[:-1]:
        if b'"rate_limits"' not in line:
            continue
        try:
            record = json.loads(line)
        except (UnicodeError, ValueError, RecursionError):
            continue
        for row in quota_rows(source, record) if isinstance(record, dict) else ():
            key = row["window"]
            found.setdefault(key, []).append(row)
    return [merge_window(rows) for rows in found.values()]


class Insights:
    def __init__(self, ledger, preferences):
        self.ledger = ledger
        self.preferences = preferences
        self.manual = ledger.directory / "quota-snapshots.json"
        self.lock = threading.Lock()
        self._last_check = -math.inf
        self._files = {}
        self._observed = []
        self._habits = None

    def _manual_rows(self):
        try:
            records = json.loads(self.manual.read_text(encoding="utf-8"))
            rows = []
            for r in records:
                if not (isinstance(r, dict) and short_text(r.get("provider"), 60)
                        and short_text(r.get("window"), 60) and r.get("unit") in ("%", "积分", "次", "Token", "USD")):
                    continue
                cap = 100 if r["unit"] == "%" else 1e15
                stamp, reset = timestamp(r.get("observedAt")), timestamp(r.get("resetAt"))
                if stamp is None or not number(r.get("remaining"), cap) or (r.get("resetAt") is not None and reset is None):
                    continue
                samples = r.get("_samples", [])
                valid = [(s[0], s[1]) for s in samples[-124:] if isinstance(s, list) and len(s) == 2
                         and number(s[0]) and number(s[1], cap)] if isinstance(samples, list) else []
                rows.append(merge_window([{**r, "observedAt": stamp, "resetAt": reset, "_samples": valid}]))
            return rows
        except (OSError, ValueError, TypeError):
            return []

    def save_quota(self, body):
        provider, label = body.get("provider"), body.get("window")
        if not short_text(provider, 60) or not short_text(label, 60):
            raise ValueError("请输入订阅和额度窗口的名称")
        provider, label = provider.strip(), label.strip()
        unit, amount = body.get("unit"), body.get("remaining")
        remove = body.get("remove") is True
        reset = timestamp(body.get("resetAt"))
        if not remove:
            if unit not in ("%", "积分", "次", "Token", "USD") or not number(amount, 100 if unit == "%" else 1e15):
                raise ValueError("剩余额度或单位无效")
            if body.get("resetAt") is not None and (reset is None or reset <= time.time()):
                raise ValueError("重置时间应晚于当前时间，也可留空")
        with self.lock:
            prior = self._manual_rows()
            rows = [r for r in prior if (r["provider"], r["window"]) != (provider, label)]
            if not remove:
                if len(rows) >= 200:
                    raise ValueError("最多保存200个手动额度窗口")
                record = dict(provider=provider, window=label, unit=unit, remaining=amount,
                              resetAt=reset, observedAt=time.time(), origin="manual")
                previous = [r for r in prior if (r["provider"], r["window"]) == (provider, label)]
                rows.append(merge_window([*previous, record]))
            temp = self.manual.with_suffix(".tmp")
            temp.write_text(json.dumps(rows, ensure_ascii=False, allow_nan=False), encoding="utf-8")
            temp.replace(self.manual)
        return self.quotas()

    def _paths(self):
        with self.ledger.db() as db:
            paths = {source: [Path(r[0]) for r in db.execute("""
                SELECT path FROM files WHERE source=? AND present=1 AND path LIKE '%.jsonl'
                ORDER BY CAST(substr(mtime,instr(mtime,':')+1) AS INTEGER) DESC LIMIT 8
                """, (source,))] for source in ("Codex", "Claude Code")}
        codex_home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        now = dt.datetime.now(dt.timezone.utc)
        for day in {now.date(), now.astimezone(ZONE).date()}:
            paths["Codex"].extend((codex_home / "sessions" / day.strftime("%Y/%m/%d")).glob("*.jsonl"))
        return paths

    def _check_files(self):
        fresh = {}
        for source, paths in self._paths().items():
            candidates = []
            for path in set(paths):
                try:
                    stat = path.stat()
                    candidates.append((stat.st_mtime_ns, stat.st_size, path, stat.st_ino))
                except OSError:
                    continue
            for mtime, size, path, inode in sorted(candidates, reverse=True)[:8]:
                key = source, path
                signature = inode, size, mtime
                cached = self._files.get(key)
                if cached and cached[0] == signature:
                    fresh[key] = cached
                    continue
                try:
                    rows = tail_snapshot(path, source)
                except OSError:
                    continue
                windows = {}
                # An append may move the last valid observation outside the bounded tail.
                if cached and inode == cached[0][0] and size > cached[0][1]:
                    windows.update((row["window"], row) for row in cached[1])
                for row in rows:
                    prior = windows.get(row["window"])
                    windows[row["window"]] = merge_window([prior, row]) if prior else row
                fresh[key] = signature, list(windows.values())
        self._files = fresh
        observed = {}
        for _, rows in fresh.values():
            for row in rows:
                key = (row["provider"], row["window"])
                observed.setdefault(key, []).append(row)
        self._observed = [public_window(merge_window(rows)) for rows in observed.values()]
        self._last_check = time.monotonic()

    def quotas(self):
        with self.lock:
            if time.monotonic() - self._last_check >= CACHE_SECONDS:
                self._check_files()
            manual = self._manual_rows()
            records = [public_window(dict(r, origin="manual")) for r in manual] + self._observed
        return dict(providers=list(dict.fromkeys([*BASE_PROVIDERS, *(r["provider"] for r in records)])),
                    windows=records, checked=time.time())

    def habits(self, day=None, days=7, source="", model=""):
        if self.preferences.get().get("habitsEnabled") is False:
            self._habits = None
            return {"enabled": False}
        if days not in (7, 30):
            raise ValueError("统计周期可选7天或30天")
        today = dt.datetime.now(ZONE).date()
        finish = dt.date.fromisoformat(day) if day else today
        begin = finish - dt.timedelta(days=days - 1)
        previous_begin = begin - dt.timedelta(days=days)
        previous_end = begin - dt.timedelta(days=1)
        monday = today - dt.timedelta(days=today.weekday())
        dates = [(begin + dt.timedelta(days=i)).isoformat() for i in range(days)]
        day_index = {value: i for i, value in enumerate(dates)}
        filters, params = "", []
        if source:
            filters += " AND source=?"
            params.append(source)
        if model:
            filters += " AND model=?"
            params.append(model)
        with self.ledger.db() as db:
            db.execute("BEGIN")
            rev = db.execute("SELECT v FROM meta WHERE k='revision'").fetchone()[0]
            key = (finish, days, source, model, today, rev)
            cached = self._habits
            if cached and cached[0] == key:
                return cached[1]
            bounds = (previous_begin.isoformat(), finish.isoformat())
            choices = db.execute("""SELECT DISTINCT source,model FROM events WHERE day BETWEEN ? AND ?
                                    ORDER BY source,model""", bounds).fetchall()
            sources = sorted({r["source"] for r in choices if r["source"]})
            models = sorted({r["model"] for r in choices if r["model"] and (not source or r["source"] == source)})
            previous = db.execute("""SELECT COALESCE(SUM(tokens),0) AS tokens, COUNT(*) AS records,
                   COUNT(DISTINCT day) AS activeDays FROM events WHERE day BETWEEN ? AND ?""" + filters,
                   (bounds[0], previous_end.isoformat(), *params)).fetchone()
            week_tokens = db.execute("SELECT COALESCE(SUM(tokens),0) FROM events WHERE day BETWEEN ? AND ?",
                                     (monday.isoformat(), today.isoformat())).fetchone()[0]
            heat = [[0]*12 for _ in dates]
            seconds, ranks, active_days = {}, {}, set()
            for d, name, tokens, raw in db.execute("""SELECT day,model,tokens,json_extract(payload,'$.ts')
                    FROM events WHERE day BETWEEN ? AND ?""" + filters, (dates[0], dates[-1], *params)):
                active_days.add(d)
                rank = ranks.setdefault(name, dict(model=name, tokens=0, records=0))
                rank["tokens"] += tokens
                rank["records"] += 1
                stamp = timestamp(raw)
                if stamp is None:
                    continue
                local = dt.datetime.fromtimestamp(stamp, ZONE)
                heat[day_index[d]][local.hour // 2] += 1
                seconds.setdefault(int(stamp), set()).add(name)
        peak = max(seconds, key=lambda s: (len(seconds[s]), -s)) if seconds else None
        ranked = sorted(ranks.values(), key=lambda r: (-r["tokens"], r["model"]))
        result = dict(enabled=True, dates=dates, heat=heat, models=ranked, activeDays=len(active_days),
                      previous=dict(previous, start=previous_begin.isoformat(), end=previous_end.isoformat()),
                      week=dict(start=monday.isoformat(), through=today.isoformat(), tokens=week_tokens,
                                elapsedDays=today.weekday() + 1),
                      sources=sources, modelOptions=models,
                      totalTokens=sum(r["tokens"] for r in ranked), totalRecords=sum(r["records"] for r in ranked),
                      sameSecondModels=len(seconds[peak]) if peak is not None else 0, peakTime=peak)
        self._habits = (key, result)
        return result
