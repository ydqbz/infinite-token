"""Official USD list rates per million tokens. The embedded snapshot is dated,
not an assertion about historical invoices. Only exact model IDs are matched.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from bisect import bisect_right
from http.client import HTTPException
from pathlib import Path
from sys import float_info
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from html import unescape
from functools import lru_cache
import historical_rates


URLS = {
    "OpenAI": "https://developers.openai.com/api/docs/pricing",
    "Anthropic": "https://platform.claude.com/docs/en/about-claude/pricing",
    "Google": "https://aistudio.google.com/docs/pricing",
    "DeepSeek": historical_rates.DS_PRICES,
}
SNAPSHOT = "2026-12-09"
LABELS = {
    "input": "普通输入", "cached": "缓存读取", "output": "输出（含推理）",
    "write5": "缓存写入（5分钟）", "write1h": "缓存写入（1小时）",
    "write30": "缓存写入（30分钟）", "write12h": "缓存写入（12小时）",
}
LOCK = threading.Lock()
OPEN_FIELDS = ("input", "output", "cached", "write30", "write12h")
CLAUDE_FIELDS = ("input", "write5", "write1h", "cached", "output")
GOOGLE_FIELDS = ("input", "output", "cached")
OPENAI_MODEL = re.compile(r"gpt-\d[a-z0-9]*(?:\.\d+)?(?:-[a-z0-9]+)*")
OPENAI_DOCS = "https://developers.openai.com/api/docs/models/"
OPENAI_STANDARD = "openai-standard-v1"
GEMINI_MODEL = re.compile(r"gemini-\d+(?:\.\d+)?(?:-[a-z0-9]+)+")
GEMINI_NON_TEXT = re.compile(r"-(?:audio|image|live|tts|transcribe|embedding|video)(?:-|$)")
GEMINI_STANDARD = "gemini-standard-v1"
CLAUDE_MODEL = re.compile(r"claude-([a-z]+)-(\d{1,3})(?:-(\d{1,3}))?(?:-(\d{8}))?")
CLAUDE_STATUS = "https://platform.claude.com/docs/en/about-claude/model-deprecations"
CLAUDE_STANDARD = "claude-standard-v1"
DEEPSEEK_MODEL = re.compile(r"deepseek-[a-z0-9]+(?:[-.][a-z0-9]+)*")
DEEPSEEK_STANDARD = "deepseek-peak-v1"


def canonical_model(model):
    """Normalize only the Gemini API resource prefix. Keep version suffixes intact."""
    if isinstance(model, str) and model.startswith("models/") and GEMINI_MODEL.fullmatch(model[7:]):
        return model[7:]
    return model


def provider_for(model):
    """A vendor hint can trigger a public catalog refresh, never establish a price."""
    model = canonical_model(model)
    if not isinstance(model, str) or len(model) > 100:
        return ""
    if OPENAI_MODEL.fullmatch(model):
        return "OpenAI"
    if GEMINI_MODEL.fullmatch(model):
        return "Google"
    if re.fullmatch(r"claude-[a-z0-9]+(?:-[a-z0-9]+)*", model):
        return "Anthropic"
    if DEEPSEEK_MODEL.fullmatch(model):
        return "DeepSeek"
    return ""


def _seed():
    rows = []

    def add(company, model, fields, values, *, threshold=None, long=None, title=None):
        row = dict.fromkeys(LABELS)
        row.update(zip(fields, values))
        row.update(model=model, company=company, url=URLS[company], checked=SNAPSHOT,
                   threshold=threshold, long=dict(zip(fields, long)) if long else None,
                   title=title or model, basis="标准API文本Token等值")
        rows.append(row)

    for model, short, long in (
        ("gpt-6.2-astra", (8, 40, .4, 10, 20), (16, 60, .8, 20, 40)),
        ("gpt-6.2-sol", (2, 10, .1, 2.5, 5), (4, 15, .2, 5, 10)),
        ("gpt-6-astra", (10, 50, 1, 12.5, 25), (20, 75, 2, 25, 50)),
        ("gpt-6.1-sol", (2, 10, .1, 2.5, 5), (4, 15, .2, 5, 10)),
        ("gpt-6.1-terra", (1, 5, .05, 1.25, 2.5), (2, 7.5, .1, 2.5, 5)),
        ("gpt-6-sol", (2, 10, .2, 2.5, 5), (4, 15, .4, 5, 10)),
        ("gpt-5.6-sol", (5, 30, .5, 6.25, 12.5), (10, 45, 1, 12.5, 25)),
        ("gpt-5.6-terra", (2, 12, .2, 2.5, 5), (4, 18, .4, 5, 10)),
        ("gpt-5.5", (5, 30, .5, None, None), (10, 45, 1, None, None)),
        ("gpt-5.4", (2.5, 15, .25, None, None), (5, 22.5, .50, None, None)),
    ):
        add("OpenAI", model, OPEN_FIELDS, short, threshold=272000, long=long)
    for model, values in (
        ("gpt-5.4-mini", (.75, 4.5, .075)), ("gpt-5.2", (1.75, 14, .175)),
        ("gpt-5.1", (1.25, 10, .125)), ("gpt-4o", (2.5, 10, 1.25)),
    ):
        add("OpenAI", model, OPEN_FIELDS[:3], values)
    add("OpenAI", "gpt-6.3-astra", OPEN_FIELDS, (8, 40, .4, 10, 20),
        threshold=272000, long=(16, 60, .8, 20, 40))
    rows[-1].update(checked=historical_rates.ASTRA63_CHECKED, termsUrl=OPENAI_DOCS+"gpt-6.3-astra")
    for model, title, values in (
        ("claude-fable-5-2", "Claude Fable 5.2", (8, 10, 16, .20, 40)),
        ("claude-opus-5-5", "Claude Opus 5.5", (4, 5, 8, .20, 20)),
        ("claude-sonnet-5-5", "Claude Sonnet 5.5", (2, 2.5, 4, .10, 10)),
        ("claude-opus-4-6", "Claude Opus 4.6", (5, 6.25, 10, .50, 25)),
        ("claude-sonnet-4-6", "Claude Sonnet 4.6", (3, 3.75, 6, .30, 15)),
        ("claude-haiku-4-5-20251001", "Claude Haiku 4.5", (1, 1.25, 2, .10, 5)),
        ("claude-haiku-4-5", "Claude Haiku 4.5", (1, 1.25, 2, .10, 5)),
    ):
        add("Anthropic", model, CLAUDE_FIELDS, values, title=title)
    add("Anthropic", "claude-haiku-5-5", CLAUDE_FIELDS, (.10, .125, .20, .01, .50),
        title="Claude Haiku 5.5", threshold=100000, long=(.50, .625, 1, .05, 2.5))
    add("Google", "gemini-3.1-pro-preview", GOOGLE_FIELDS, (2, 12, .20),
        threshold=200000, long=(4, 18, .40))
    add("Google", "gemini-3-flash-preview", GOOGLE_FIELDS, (.50, 3, .05))
    add("Google", "gemini-3.5-flash-lite", GOOGLE_FIELDS, (.30, 2.5, .03))
    for model, values in (
        ("gemini-4-hydrogen", (1.5, 7.5, .075)),
        ("gemini-4-argon", (4, 20, .20)),
        ("gemini-4-carbon", (4, 20, .20)),
        ("gemini-4-neon", (3, 15, .15)),
        ("gemini-3.6-flash", (.75, 3.75, .075)),
        ("gemini-3.8-flash", (.75, 3.75, .075)),
        ("gemini-3.1-flash-lite", (.25, 1.5, .025)),
        ("gemini-2.5-flash-lite", (.10, .40, .01)),
    ):
        add("Google", model, GOOGLE_FIELDS, values)
        rows[-1].update(checked="2026-12-13", url=URLS["Google"] + "#" + model)
    add("DeepSeek", "deepseek-flash", GOOGLE_FIELDS, (.15, .6, .003),
        title="DeepSeek-V4.1-Flash")
    rows[-1]["peak"] = dict(input=.30, cached=.006, output=1.20)
    return rows


def _read_json(file, default):
    try:
        return json.loads(file.read_text("utf-8"))
    except (OSError, ValueError):
        return default


def _atomic_json(file, value):
    file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=file.parent,
                                     delete=False, suffix=".tmp") as handle:
        name = handle.name
        try:
            json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            handle.close()
            Path(name).unlink(missing_ok=True)
            raise
    try:
        os.replace(name, file)
    finally:
        Path(name).unlink(missing_ok=True)


def _valid_rates(rates, fields):
    if not isinstance(rates, dict) or not fields <= rates.keys():
        return False
    for key in fields:
        number = rates[key]
        if number is None and key not in ("input", "output"):
            continue
        if type(number) not in (int, float) or not 0 <= number <= float_info.max:
            return False
    return True


def _restore_row(row, seed, earliest=SNAPSHOT):
    # Identity, source and currency belong to the schema. A dated snapshot may
    # have an earlier, different context threshold; restore its complete pair of tiers.
    date = row.get("checked")
    try:
        checked = dt.date.fromisoformat(date)
    except (TypeError, ValueError):
        return None
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date()
    threshold = row.get("threshold")
    if (date != checked.isoformat() or date < earliest or checked > today or row.get("company") != seed["company"]
            or "threshold" not in row or (threshold is not None and
                (type(threshold) is not int or threshold <= 0 or seed.get("peak")))):
        return None
    fields = set({"OpenAI": OPEN_FIELDS, "Anthropic": CLAUDE_FIELDS, "Google": GOOGLE_FIELDS,
                  "DeepSeek": GOOGLE_FIELDS}[seed["company"]])
    if not _valid_rates(row, fields):
        return None
    long = row.get("long")
    if threshold is not None:
        if not _valid_rates(long, fields):
            return None
        long = {key: long[key] for key in fields}
    elif long is not None:
        return None
    result = dict(seed, **{key: row[key] for key in fields}, checked=date, long=long, threshold=threshold)
    if seed.get("peak"):
        if (not _valid_rates(row.get("peak"), fields) or row["peak"]["cached"] is None
                or row["cached"] is None):
            return None
        result["peak"] = {k:row["peak"][k] for k in fields}
    return result


def _openai_schema(model):
    """Reconstruct trusted identity and links, never accept a URL from a cache or log."""
    return dict(dict.fromkeys(LABELS), model=model, title=model, company="OpenAI",
                url=URLS["OpenAI"], basis="标准API文本Token等值", discovered=OPENAI_STANDARD)


def _gemini_schema(model):
    if not GEMINI_MODEL.fullmatch(model) or GEMINI_NON_TEXT.search(model):
        return None
    return dict(dict.fromkeys(LABELS), model=model, title=model, company="Google",
                url=URLS["Google"] + "#" + model, basis="标准API文本Token等值",
                discovered=GEMINI_STANDARD)


def _claude_schema(model):
    match = CLAUDE_MODEL.fullmatch(model)
    if not match:
        return None
    family, major, minor, _ = match.groups()
    title = "Claude " + family.capitalize() + " " + major + ("." + minor if minor else "")
    return dict(dict.fromkeys(LABELS), model=model, title=title, company="Anthropic",
                url=URLS["Anthropic"], basis="标准API文本Token等值", discovered=CLAUDE_STANDARD)


def _deepseek_schema(model):
    return dict(dict.fromkeys(LABELS), model=model, title=model, company="DeepSeek",
                url=URLS["DeepSeek"], basis="标准API文本Token等值", discovered=DEEPSEEK_STANDARD,
                threshold=None, long=None, peak=dict.fromkeys(GOOGLE_FIELDS))


def _restore_catalog_row(row, seeds, earliest=SNAPSHOT):
    model = row.get("model") if isinstance(row, dict) else None
    if not isinstance(model, str):
        return None
    schema = seeds.get(model)
    if schema is None:
        if len(model) > 100:
            return None
        kind = row.get("discovered")
        if kind == OPENAI_STANDARD and OPENAI_MODEL.fullmatch(model):
            schema = _openai_schema(model)
        elif kind == GEMINI_STANDARD:
            schema = _gemini_schema(model)
        elif kind == CLAUDE_STANDARD:
            schema = _claude_schema(model)
        elif kind == DEEPSEEK_STANDARD and DEEPSEEK_MODEL.fullmatch(model):
            schema = _deepseek_schema(model)
        if not schema:
            return None
    return _restore_row(row, schema, earliest)


def _load(data_dir):
    root = Path(data_dir)
    cache = root / "price-catalog.json"
    state = _read_json(cache, {})
    seeds = {r["model"]: r for r in _seed()}
    verified = {}

    def restore(document):
        rows = document.get("catalog") if isinstance(document, dict) else None
        if isinstance(rows, list):
            for row in rows:
                model = row.get("model") if isinstance(row, dict) else None
                if isinstance(model, str) and model not in verified:
                    valid = _restore_catalog_row(row, seeds)
                    if valid is not None:
                        verified[model] = valid

    # The history file is committed first. A crash before the catalog rename
    # must not hide a newly discovered model behind yesterday's complete cache.
    archives = sorted((root / "price-history").glob("????-??-??.json"), reverse=True)
    latest = _read_json(archives[0], {}) if archives else {}
    if not isinstance(latest, dict):
        latest = {}
    info = state.get("status") if isinstance(state, dict) else None
    archived_info = latest.get("status")
    if (isinstance(archived_info, dict) and isinstance(archived_info.get("attempted"), str)
            and archived_info["attempted"][:10] == archives[0].stem
            and (not isinstance(info, dict) or archived_info["attempted"] > str(info.get("attempted") or ""))):
        restore(latest)
        info = archived_info
    restore(state)
    restore(latest)
    default = {"checked": SNAPSHOT, "attempted": None, "state": "bundled",
               "message": f"内置官方价目 · 核价日{SNAPSHOT}"}
    if (not seeds.keys() <= verified.keys() or not isinstance(info, dict)
            or info.get("totalModels", len(verified)) != len(verified)
            or info.get("state") not in ("ok", "partial", "failed")
            or not isinstance(info.get("message"), str)
            or not isinstance(info.get("attempted"), str)):
        for archive in archives[1:]:
            restore(_read_json(archive, {}))
        info = default
        if cache.exists() or archives:
            info = dict(default, state="partial", message="价目缓存不完整，已使用最近可验证的快照")
    seeds.update(verified)
    return list(seeds.values()), dict(info, checked=min(row["checked"] for row in seeds.values()))


def catalog(data_dir):
    return _load(data_dir)[0]


def status(data_dir):
    return _load(data_dir)[1]


def _rate_changes(before, after):
    changes = []
    if before.get("threshold") != after.get("threshold"):
        changes.append({"band":"长上下文档", "label":"输入门槛", "unit":"tokens",
                        "from":before.get("threshold"), "to":after.get("threshold")})
    for key, band in ((None, "标准档"), ("long", "长上下文档"), ("peak", "峰时档")):
        old = (before.get(key) or {}) if key else before
        new = (after.get(key) or {}) if key else after
        for field, label in LABELS.items():
            a, b = old.get(field), new.get(field)
            if a != b:
                changes.append({"band":band, "label":label, "from":a, "to":b})
    return changes


class RateBook:
    """Keep dated observations separate from inferred rates and published schedules."""
    def __init__(self, directory, current):
        self.latest = {row["model"]:row for row in current}
        seeds = {row["model"]:row for row in _seed()}
        self.rules = historical_rates.schedules(seeds)
        self.days = {}
        self.conflicts = set()
        intraday = {}
        for row in seeds.values():
            self.days[(row["model"],row["checked"])] = row
        root = Path(directory)
        for path in sorted((root/"price-history").glob("????-??-??.json")):
            document = _read_json(path,{})
            if not isinstance(document,dict) or not isinstance(document.get("catalog"),list):
                continue
            for model in document.get("sameDayChanges",[]) if isinstance(document.get("sameDayChanges"),list) else []:
                if isinstance(model,str):
                    self.conflicts.add((model,path.stem))
            for raw in document["catalog"]:
                model = raw.get("model") if isinstance(raw,dict) else None
                row = _restore_catalog_row(raw,seeds,earliest="0001-01-01")
                if row and row["checked"]<=path.stem:
                    key = model,row["checked"]
                    if row["checked"]==path.stem or key not in self.days:
                        self.days[key] = row
            previous = document.get("intradayPrevious")
            if isinstance(previous, dict):
                for model, raw in previous.items():
                    if isinstance(raw, dict) and raw.get("model") == model and raw.get("checked") == path.stem:
                        old = _restore_catalog_row(raw, seeds, earliest="0001-01-01")
                        if old and (model, path.stem) in self.conflicts:
                            intraday[model, path.stem] = old
        for row in current:
            self.days[(row["model"],row["checked"])] = row
        evidence = {}
        for rule in self.rules:
            evidence[rule["model"],rule["effectiveFrom"]] = rule
            evidence[rule["model"],rule["effectiveTo"]] = rule
        evidence.update(self.days)
        self.dates = {}
        self.changes = {}
        previous = {}
        for (model, day), row in sorted(evidence.items()):
            self.dates.setdefault(model, []).append(day)
            prior = previous.get(model)
            if (model, day) in intraday:
                prior = (day, intraday[model, day])
            if prior:
                prior_day, old = prior
                items = _rate_changes(old, row)
                if items:
                    self.changes.setdefault(model, {})[day] = dict(observedOn=day, previousOn=prior_day, items=items)
            previous[model] = (day, row)
        self.change_dates = {model:list(changes) for model, changes in self.changes.items()}
        self.lookup = lru_cache(maxsize=8192)(self._lookup)

    def _gap_rate(self, model, before, after):
        # dates includes schedule boundaries. Never use a boundary as a price
        # observation or search past a disagreement for a more convenient match.
        left = self.days.get((model, before))
        right = self.days.get((model, after))
        if not left or not right or left["company"] != right["company"] or _rate_changes(left, right):
            return None
        if any(name == model and before <= stamp <= after for name, stamp in self.conflicts):
            return None
        # An explicit change between scheduled tiers can leave the transition
        # day itself unresolved, even when old snapshots overlap the schedules.
        for rule in self.rules:
            if rule["model"] == model and (rule["effectiveTo"] == before or rule["effectiveFrom"] == after):
                if _rate_changes(rule, left):
                    return None
        delta = dt.timedelta(days=1)
        return dict(left, checked=None, applicable=True, evidenceState="inferred",
                    priceSource="前后核价一致，按相同费率补算", evidenceUrl=left["url"],
                    observedBefore=before, observedAfter=after,
                    effectiveFrom=(dt.date.fromisoformat(before) + delta).isoformat(),
                    effectiveTo=(dt.date.fromisoformat(after) - delta).isoformat())

    def _lookup(self,model,day):
        model = canonical_model(model)
        latest = self.latest.get(model)
        if latest is None:
            return None
        key = (model,day)
        release, release_url = historical_rates.RELEASES.get(model, (None, None))
        changed = self.change_dates.get(model, [])
        i = bisect_right(changed, day)
        details = dict(releasedOn=release, latestChange=self.changes[model][changed[i-1]] if i else None)
        if release and day < release:
            state, source = "prelaunch", "所选日期早于公开发布"
        elif key in self.conflicts:
            state, source = "conflict", "当日有多种费率"
        else:
            snapshot = self.days.get(key)
            if snapshot:
                return dict(snapshot,applicable=True,effectiveFrom=day,effectiveTo=day,
                            evidenceUrl=snapshot["url"],priceSource="当日已核实",evidenceState="verified",**details)
            for row in self.rules:
                if row["model"]==model and row["effectiveFrom"]<=day<=row["effectiveTo"]:
                    return dict(row,applicable=True,evidenceUrl=row["url"],priceSource="官方公告覆盖",evidenceState="published",**details)
            days = self.dates.get(model, [])
            i = bisect_right(days, day)
            if 0 < i < len(days) and (not release or days[i-1] >= release):
                inferred = self._gap_rate(model, days[i-1], days[i])
                if inferred:
                    return {**inferred, **details}
            state, source = ("reference", "仅有早期价格记录") if i else ("unavailable", "暂无历史记录")
            details["lastObservedOn"] = days[i-1] if i else None
        return {**latest, **dict.fromkeys(LABELS), **details, "checked":None, "long":None, "peak":None,
                "applicable":False, "effectiveFrom":None, "effectiveTo":None, "evidenceState":state,
                "evidenceUrl":release_url if state=="prelaunch" else latest["url"], "priceSource":source}

    def signature_rows(self):
        return [self.rules,[row for _,row in sorted(self.days.items())],sorted(self.conflicts),
                historical_rates.RELEASES, sorted(self.latest)]


def quote(event, catalog):
    model = canonical_model(event.get("model"))
    row = next((r for r in catalog if r["model"] == model), None)
    return quote_row(event, row)


def quote_row(event, row):
    result = {"cost": None, "items": [], "company": row["company"] if row else "未知",
              "url": row["url"] if row else "", "checked": row["checked"] if row else ""}

    def pending(reason):
        return dict(result, items=[], note=reason)

    if row is None:
        return pending("待计价：原始模型ID尚无已核实的官方费率")
    for field in ("effectiveFrom","effectiveTo","termsUrl","evidenceState","observedBefore","observedAfter","priceSource"):
        if field in row:
            result[field] = row[field]
    if not row.get("applicable",True):
        return pending("历史费率待核：没有覆盖使用日期的已核实费率")
    if event.get("complete") is not True or not {"input", "output"} <= event.keys():
        return pending("待计价：原始用量分项不完整")
    amounts = {k: event.get(k, 0) for k in LABELS}
    total = event.get("total")
    if (type(total) is not int or total < 0 or
            any(type(v) is not int or v < 0 for v in amounts.values())):
        return pending("待计价：计数无效")
    unknown_write = event.get("unknown_write", 0)
    if type(unknown_write) is not int or unknown_write < 0:
        return pending("待计价：缓存写入数量无效")
    if unknown_write:
        return pending("待计价：写入缓存的保留时长未知")
    if sum(amounts.values()) != total:
        return pending("待计价：分项与总Token数不一致")
    input_count = total - amounts["output"]
    rates = row
    band = ""
    if row["threshold"] is not None and input_count > row["threshold"]:
        if event.get("single_request") is not True:
            return pending("待计价：合并记录超出长度门槛，无法判断各次请求的价格档位")
        rates = row["long"]
        band = " · 长上下文档"
    if row.get("peak"):
        period = historical_rates.flash_period(event.get("ts"))
        if not period or event.get("single_request") is not True:
            return pending("待计价：无法确认单次请求的峰谷时段")
        rates = row["peak"] if period=="peak" else row
        band = " · 峰时档" if period=="peak" else " · 谷时档"
    result["band"] = band.strip(" ·") or "标准档"
    for key, count in amounts.items():
        if not count:
            continue
        rate = rates.get(key)
        if rate is None:
            return pending("待计价：缺少适用的" + LABELS[key] + "单价")
        result["items"].append({"key":key, "label": LABELS[key], "tokens": count,
                                "rate": rate, "cost": count * rate / 1_000_000})
    result["cost"] = sum(item["cost"] for item in result["items"])
    result["note"] = ("按前后两次相同的API费率补算" if row.get("evidenceState") == "inferred"
                      else "按使用日期匹配的标准API文本Token费率折算") + band
    return result


def _fetch(url):
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) InfiniteToken/1.0",
        "Accept": "text/markdown,text/html;q=0.9",
        "Accept-Language": "en-US,en;q=0.8",
    }
    # The canonical page also serves Markdown through content negotiation.
    for endpoint in ((url,) if url == URLS["DeepSeek"] else (url + ".md", url)):
        for attempt in range(2):
            try:
                with urlopen(Request(endpoint, headers=headers), timeout=12) as response:
                    final = urlsplit(response.geturl())
                    if final.scheme != "https" or final.hostname != urlsplit(url).hostname:
                        raise ValueError("官网重定向至其他站点")
                    raw = response.read(2_000_001)
                if len(raw) > 2_000_000:
                    raise ValueError("价格页超出读取上限")
                text = raw.decode("utf-8")
                if text.lstrip().startswith("<") and url != URLS["DeepSeek"]:
                    raise ValueError("官网未返回可验证的Markdown价目")
                return text
            except HTTPError as exc:
                if exc.code in (408, 429, 500, 502, 503, 504) and attempt == 0:
                    time.sleep(.35)
                    continue
                if endpoint == url:
                    raise
                break
            except (OSError, HTTPException):
                if attempt == 0:
                    time.sleep(.35)
                    continue
                if endpoint == url:
                    raise
                break
            except ValueError:
                if endpoint == url:
                    raise
                break


def _dollars(cell):
    clean = re.sub(r"<sup>\d+</sup>", "", cell).strip()
    if clean == "-":
        return None
    match = re.fullmatch(r"\$(\d+(?:\.\d+)?)(?: / MTok)?", clean)
    if not match:
        raise ValueError("价格格式变动")
    price = float(match.group(1))
    if not math.isfinite(price):
        raise ValueError("单价超出范围")
    return price


def _table(text, heading, expected_header):
    start = text.index(heading) + len(heading)
    section = re.split(r"(?m)^#{1,3} ", text[start:], maxsplit=1)[0]
    lines = [tuple(x.strip() for x in line.strip("|").split("|"))
             for line in section.splitlines() if line.startswith("|")]
    if expected_header not in lines:
        raise ValueError("官网表头变动")
    return lines


OPENAI_SHORT = ("Model", "Input", "Output", "Cached input")
OPENAI_LONG = ("Model",) + tuple(f"{size} context {kind}" for size in ("Short", "Long")
                                 for kind in ("input", "output", "cached input", "30m write", "12h write"))


def _openai_rows(text):
    # The same ID occurs again in Fast, Batch, audio and other sections.
    sections = re.split(r"(?m)^### Standard pricing data[ \t]*\r?$", text)
    if len(sections) != 2:
        return {}
    section = re.split(r"(?m)^#{1,4} ", sections[1], maxsplit=1)[0]
    rows = {}
    header = None
    for line in section.splitlines():
        if not line.startswith("|"):
            header = None
            continue
        cells = tuple(x.strip() for x in line.strip().strip("|").split("|"))
        if cells[0] == "Model":
            header = cells if cells in (OPENAI_SHORT, OPENAI_LONG) else None
            continue
        if header is None:
            continue
        model = cells[0].removesuffix(" (<272K context length)")
        if len(model) > 100 or not OPENAI_MODEL.fullmatch(model):
            continue
        if model in rows or len(cells) != len(header) or (header == OPENAI_SHORT and cells[0] != model):
            rows[model] = None  # ambiguous or malformed
        else:
            rows[model] = cells
    return {model: cells for model, cells in rows.items() if cells}


def _openai(text, row):
    cells = _openai_rows(text).get(row["model"])
    if not cells or bool(row["threshold"]) != (len(cells) == len(OPENAI_LONG)):
        raise ValueError("未识别标准价目行或档位发生变化")
    values = [_dollars(cell) for cell in cells[1:]]
    if row["threshold"]:
        return dict(zip(OPEN_FIELDS, values[:5])), dict(zip(OPEN_FIELDS, values[5:]))
    return dict(zip(OPEN_FIELDS[:3], values)), None


def _openai_threshold(model):
    # Called only for IDs read from the public Standard table, never from usage.
    try:
        terms = _fetch(OPENAI_DOCS + model)
    except (OSError, ValueError, HTTPException):
        return None
    if f"Model ID: `{model}`" not in terms.splitlines():
        return None
    matches = re.findall(
        r"^(?:- )?(?:Above |Prompts with (?:more than |>)\s*)([0-9,]+)(K?) input tokens"
        r"(?:, long-context rates apply to the entire request"
        r"| are priced at 2x input(?: and cache rates)? and 1\.5x output for the full request)\.",
        terms, re.M | re.I)
    thresholds = {int(n.replace(",", "")) * (1000 if k else 1) for n, k in matches
                  if re.fullmatch(r"\d{1,9}|\d{1,3}(?:,\d{3}){1,2}", n)}
    return thresholds.pop() if len(thresholds) == 1 and 0 not in thresholds else None


def _discover_openai(document, records):
    known = {r["model"] for r in records if not r.get("discovered")}
    rows = _openai_rows(document)
    candidates = {}
    verify = []
    for model, cells in rows.items():
        if model in known:
            continue
        if len(cells) == len(OPENAI_LONG) and cells[0] == model:
            verify.append(model)
            continue
        threshold = 272000 if len(cells) == len(OPENAI_LONG) else None
        candidates[model] = dict(_openai_schema(model), threshold=threshold)
    # Each new tiered row needs its own documented boundary. Bound concurrency,
    # not the number of models that can ever be discovered.
    if verify:
        with ThreadPoolExecutor(max_workers=4) as pool:
            for model, threshold in zip(verify, pool.map(_openai_threshold, verify)):
                if threshold:
                    candidates[model] = dict(_openai_schema(model), threshold=threshold)
    return candidates, len(rows.keys() - known - candidates.keys())


CLAUDE_HEADER = ("Model", "Base input tokens", "5m cache writes", "1h cache writes",
                 "Cache hits and refreshes", "Output tokens")


def _claude_rows(text):
    section = _table(text, "## Model pricing", CLAUDE_HEADER)
    rows = {}
    for cells in section:
        name = re.sub(r" \(\[limited availability\]\(https://support\.claude\.com/[^()]+\)\)$", "", cells[0])
        if name.startswith("Claude "):
            rows.setdefault(name, []).append(cells)
    return rows


def _claude_band(rows, title):
    """All rows for this model must be either flat or an explicit pair of bands."""
    names = [key for key in rows if key == title or key.startswith(title + " (")]
    if names == [title]:
        return None, names
    for name in names:
        match = re.fullmatch(re.escape(title) + r" \(for prompts up to (\d{1,3}(?:,\d{3}){1,2}|\d{1,9}) tokens\)", name)
        if match:
            over = title + " (for prompts over " + match[1] + " tokens)"
            threshold = int(match[1].replace(",", ""))
            if threshold and set(names) == {name, over}:
                return threshold, [name, over]
    raise ValueError("Claude价目缺失或上下文档位不完整")


def _anthropic(text, row):
    rows = _claude_rows(text)
    threshold, names = _claude_band(rows, row["title"])
    if threshold != row["threshold"]:
        raise ValueError("Claude上下文档位变动")
    def values(name):
        cells, = rows[name]
        if len(cells) != len(CLAUDE_HEADER):
            raise ValueError("Claude价目列数变动")
        return dict(zip(CLAUDE_FIELDS, map(_dollars, cells[1:])))
    return values(names[0]), values(names[1]) if threshold else None


def _discover_claude(document, known):
    # Public price labels alone don't identify an API model, particularly dated
    # versions. Only accept a unique ID also present in Anthropic's model list.
    try:
        rows = _claude_rows(document)
    except ValueError:
        return {}, 0
    try:
        status = _table(_fetch(CLAUDE_STATUS), "## Model status",
                        ("API model name", "Current state", "Deprecated", "Tentative retirement date"))
    except (OSError, ValueError, HTTPException):
        return {}, 1
    by_title = {}
    for cells in status:
        if len(cells) != 4 or cells[1] not in ("Active", "Deprecated"):
            continue
        model = cells[0].strip("\x60")
        schema = _claude_schema(model) if len(model) <= 100 else None
        if schema:
            by_title.setdefault(schema["title"], []).append(schema)
    discovered = {}
    unresolved = 0
    for title, matches in by_title.items():
        if any(row["model"] in known for row in matches):
            continue
        if len(matches) != 1:
            unresolved += 1
            continue
        try:
            threshold, _ = _claude_band(rows, title)
        except ValueError:
            unresolved += 1
            continue
        schema = matches[0]
        discovered[schema["model"]] = dict(schema, threshold=threshold)
    return discovered, unresolved


def _google_sections(text):
    sections = {}
    for chunk in re.split(r"(?m)^## ", text)[1:]:
        title, _, body = chunk.partition("\n")
        match = re.fullmatch(r'Gemini [^{}\n]+\{(?:% id="([^"]+)" %|#([^{}]+))\}\s*', title)
        if match:
            model = match[1] or match[2]
            if len(model) <= 100 and _gemini_schema(model):
                sections.setdefault(model, []).append(body)
    return sections


def _google_legacy_rows(standard):
    standard = re.split(r"{% (?:/tab %}|tab title=)", standard, maxsplit=1)[0]
    table, end, _ = standard.partition("{% /table %}")
    header = r"\* Feature\s+\* Free Tier\s+\* Paid Tier, per 1M tokens in USD\s+---"
    if not end or not re.search(header, table):
        raise ValueError("官网计费单位变动")
    for group in re.split(r"(?m)^ *---\s*$", table)[1:]:
        if not re.match(r"^\s*\* (?:Input|Output|Context caching) price\b", group):
            continue
        columns = re.split(r"(?m)^ *\* ", group.strip())
        if len(columns) != 4:
            raise ValueError("Google价目列数变动")
        yield columns[1].strip(), columns[3]


def _google_html_rows(standard):
    # The newer Markdown export uses HTML tables, including th in the first
    # data row. Keep column boundaries intact even when a cell is empty.
    table, end, _ = standard.strip().partition("</table>")
    parts = re.fullmatch(r"<table>\s*<thead>(.*?)</thead>\s*<tbody>(.*?)</tbody>\s*", table, re.S)
    if not end or not parts or "<table" in table[7:]:
        raise ValueError("Google标准计价表结构变动")

    def rows(block):
        remaining = block.strip()
        while remaining:
            row, close, remaining = remaining.partition("</tr>")
            if not close or not row.startswith("<tr>"):
                raise ValueError("Google价目行变动")
            cells = []
            content = row[4:].strip()
            for _ in range(3):
                cell = re.match(r"<(th|td)>(.*?)</\1>", content, re.S)
                if not cell or re.search(r"</?[a-zA-Z]", cell[2]):
                    raise ValueError("Google价目列变动")
                cells.append(unescape(cell[2].strip()))
                content = content[cell.end():].strip()
            if content:
                raise ValueError("Google价目列数变动")
            yield cells
            remaining = remaining.strip()

    header, = rows(parts[1])
    if header != ["Feature", "Free Tier", "Paid Tier, per 1M tokens in USD"]:
        raise ValueError("官网计费单位变动")
    for feature, _, paid in rows(parts[2]):
        yield feature, paid


def _google_paid_columns(section):
    # Require exactly one Standard tab. Never scan forward into a Batch table.
    _, marker, standard = re.split(r'(?m)(\{% tab title="Standard" %\}|^Standard[ \t]*\r?$)', section)
    rows = list(_google_legacy_rows(standard) if marker.startswith("{") else _google_html_rows(standard))
    for key, prefix in (("input", "Input price"), ("output", "Output price"), ("cached", "Context caching price")):
        column, = [value for feature, value in rows if re.fullmatch(prefix +
                   r"(?: *\((?:including thinking tokens|text(?:, (?:image|video|audio))*)\))?", feature)]
        paid = []
        for line in column.splitlines():
            line = line.strip()
            if not line or re.fullmatch(r"\$\d+(?:\.\d+)? \(audio\)", line):
                continue
            if key == "cached" and (line.startswith("Implicit caching only ") or
                    re.match(r"^\$\d+(?:\.\d+)? / 1,000,000 tokens per hour \(storage price\)", line)):
                continue
            paid.append(line)
        yield key, paid


def _google_date(value):
    # GUI users may have a non-English Windows locale.
    months = "January February March April May June July August September October November December".split()
    month, day, year = value.split()
    return dt.date(int(year), months.index(month) + 1, int(day.rstrip(",")))


def _google_prices(section, day):
    ranks = {}, {}
    terms = set()
    for key, paid in _google_paid_columns(section):
        if len(paid) == 1:
            match = re.fullmatch(r"(\$\d+(?:\.\d+)?)(?: \(text(?: / image / video(?: / audio)?)?\))?", paid[0])
            if not match:
                raise ValueError("Google文本费率变动")
            terms.add((None,))
            ranks[0][key] = _dollars(match[1])
            continue
        if len(paid) != 2:
            raise ValueError("Google价目分档不明确")
        if "through " in paid[0]:
            # Temporary promotional prices need two matching, contiguous dates.
            periods = [re.fullmatch(r"(\$\d+(?:\.\d+)?) " + word + r" ([A-Za-z]+ \d{1,2}, \d{4})\.", line)
                       for word, line in zip(("through", "starting"), paid)]
            if not all(periods):
                raise ValueError("Google限时价格区间不明确")
            end, start = (_google_date(match[2]) for match in periods)
            if (start - end).days != 1:
                raise ValueError("Google限时价格日期不连续")
            terms.add((None, end))
            period = periods[0] if day <= end.isoformat() else periods[1]
            ranks[0][key] = _dollars(period[1])
            continue
        for index, operator in enumerate(("<=", ">")):
            match = re.fullmatch(r"(\$\d+(?:\.\d+)?), prompts " + operator + r" ([1-9]\d{0,5})[kK](?: tokens)?", paid[index])
            if not match:
                raise ValueError("Google上下文档位变动")
            terms.add((int(match[2]) * 1000,))
            ranks[index][key] = _dollars(match[1])
    if len(terms) != 1:
        raise ValueError("Google输入、输出、缓存档位不一致")
    return terms.pop()[0], ranks[0], ranks[1] or None


def _google(text, row):
    section, = _google_sections(text).get(row["model"], ())
    threshold, short, long = _google_prices(section, row.get("checked", SNAPSHOT))
    if threshold != row["threshold"]:
        raise ValueError("Google上下文档位变动")
    return short, long


def _discover_google(document, known, day):
    discovered = {}
    unresolved = 0
    for model, bodies in _google_sections(document).items():
        if model in known:
            continue
        try:
            section, = bodies
            intro = re.split(r"(?m)\{% tab |^Standard[ \t]*\r?$", section, maxsplit=1)[0]
            # A section anchor is not necessarily the model ID. Verify the
            # exact code-formatted model link in the same section.
            links = re.findall(r"\[\x60([a-z0-9.-]+)\x60\]\(/docs/models/([^)]+)\)", intro)
            if links != [(model, model)]:
                raise ValueError("Google模型标识不一致")
            threshold, _, _ = _google_prices(section, day)
        except ValueError:
            unresolved += 1
            continue
        discovered[model] = dict(_gemini_schema(model), threshold=threshold)
    return discovered, unresolved


def _deepseek_table(text):
    # Read only the official model table, validating both exact model column and time rule.
    table = re.search(r"<table\b[^>]*>(.+?)</table>",text,re.S)
    if not table or "01:00 - 04:00 and 06:00 - 10:00 UTC, Monday through Friday, excluding Chinese public holidays" not in text:
        raise ValueError("DeepSeek计价时段变动")
    rows = []
    for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>",table[1],re.S):
        cells = re.findall(r"<td\b[^>]*>(.*?)</td>",tr,re.S)
        rows.append([unescape(re.sub(r"<[^>]*>", "",cell)).strip() for cell in cells])
    if not rows or not rows[0] or rows[0][0] != "MODEL":
        raise ValueError("找不到DeepSeek模型表")
    models = [re.sub(r"\(\d+\)$", "", label) for label in rows[0][1:]]
    versions, = [r[1:] for r in rows if r and r[0] == "MODEL VERSION"]
    if (not models or len(set(models)) != len(models) or len(versions) != len(models)
            or any(len(m) > 100 or not DEEPSEEK_MODEL.fullmatch(m) for m in models)
            or any(not re.fullmatch(r"DeepSeek-[A-Za-z0-9.-]+", version) for version in versions)):
        raise ValueError("DeepSeek版本或列数变动")
    return rows, models, versions


def _deepseek(text, row):
    rows, models, versions = _deepseek_table(text)
    column = models.index(row["model"])
    # The stable API ID can receive a new dated build (1017, 1214, ...).
    # Keep the generation, product, exact table column and peak rule strict.
    if row["model"] == "deepseek-flash" and not re.fullmatch(
            r"DeepSeek-V4\.1-Flash-[0-9]{4}", versions[column]):
        raise ValueError("DeepSeek Flash版本变动")
    off,peak = {},{}
    for label,key in [("1M INPUT TOKENS(CACHE HIT)","cached"),("1M INPUT TOKENS(CACHE MISS)","input"),("1M OUTPUT TOKENS","output")]:
        pos, = [i for i,r in enumerate(rows) if label in r]
        prices = rows[pos][rows[pos].index(label)+1:]
        peak_prices = rows[pos+1]
        if (len(prices) != len(models)+1 or len(peak_prices) != len(prices)
                or prices[0] != "OFF-PEAK" or peak_prices[0] != "PEAK"):
            raise ValueError("DeepSeek峰谷表头变动")
        off[key] = _dollars(prices[column+1])
        peak[key] = _dollars(peak_prices[column+1])
    return off,peak


PARSERS = {"OpenAI": _openai, "Anthropic": _anthropic, "Google": _google, "DeepSeek": _deepseek}


def _refresh_company(company, records, day):
    try:
        document = _fetch(URLS[company])
    except (OSError, ValueError, HTTPException) as exc:
        return {}, f"{company}无法读取官网（{type(exc).__name__}）"
    unresolved = 0
    if company == "OpenAI":
        discovered, unresolved = _discover_openai(document, records)
        missing_ids = {r["model"] for r in records if r.get("discovered")} - _openai_rows(document).keys()
        unresolved += len(missing_ids)
        records = [r for r in records if not r.get("discovered")] + list(discovered.values())
    else:
        known = {r["model"] for r in records if not r.get("discovered")}
        previous = {r["model"] for r in records if r.get("discovered")}
        if company == "Google":
            discovered, unresolved = _discover_google(document, known, day)
        elif company == "Anthropic":
            discovered, unresolved = _discover_claude(document, known)
        else:
            try:
                _, models, _ = _deepseek_table(document)
            except ValueError:
                return {}, "DeepSeek无法核实峰谷价目表"
            discovered = {model:_deepseek_schema(model) for model in models if model not in known}
        unresolved = max(unresolved, len(previous - discovered.keys()))
        records = [r for r in records if r["model"] in known] + list(discovered.values())
    changed = {}
    for row in records:
        try:
            short, long = PARSERS[company](document, dict(row, checked=day))
            fields = set(CLAUDE_FIELDS if company == "Anthropic" else GOOGLE_FIELDS)
            if company == "OpenAI":
                fields = set(OPEN_FIELDS if row["threshold"] else OPEN_FIELDS[:3])
            if not _valid_rates(short, fields) or (row["threshold"] and not _valid_rates(long, fields)):
                continue
            if company == "DeepSeek":
                if not _valid_rates(long, fields) or short["cached"] is None or long["cached"] is None:
                    continue
                changed[row["model"]] = dict(row, **short, peak=long, checked=day)
            else:
                changed[row["model"]] = dict(row, **short, long=long, checked=day)
        except (ValueError, IndexError, KeyError):
            continue
    missing = len(records) - len(changed) + unresolved
    return changed, (f"{company}有{missing}条费率未确认" if missing else "")


def refresh(data_dir, progress=None):
    """Refresh each vendor independently and persist an atomic last-good catalog."""
    directory = Path(data_dir)
    with LOCK:
        previous = catalog(directory)
        cache = _read_json(directory / "price-catalog.json", {})
        saved = cache.get("catalog") if isinstance(cache, dict) else None
        stamp = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(timespec="seconds")
        day = stamp[:10]
        # An archived tier cannot establish the terms of today's vendor page.
        schema = _seed()
        schema.extend(r for r in previous if r.get("discovered"))
        with ThreadPoolExecutor(max_workers=3) as pool:
            tasks = {pool.submit(_refresh_company, company, [r for r in schema if r["company"] == company], day): company
                     for company in URLS}
            updates, messages, failed = {}, [], []
            for count, task in enumerate(as_completed(tasks), 1):
                changed, problem = task.result()
                updates.update(changed)
                if problem:
                    messages.append(problem)
                    failed.append(tasks[task])
                if progress:
                    progress(count, len(updates))
        known = {r["model"] for r in previous}
        additions = sorted(updates.keys() - known)
        rows = [updates.get(r["model"], r) for r in previous] + [updates[m] for m in additions]
        if isinstance(saved, list) and saved:
            # Also report new bundled models on the first refresh after an upgrade.
            old_ids = {r.get("model") for r in saved if isinstance(r,dict) and isinstance(r.get("model"),str)}
            additions = [r["model"] for r in rows if r["model"] in updates and r["model"] not in old_ids]
        changed_models = [old["model"] for old in previous if old["model"] in updates
                          and _rate_changes(old, updates[old["model"]])]
        message = f"已核实{len(updates)}/{len(rows)}条官方标准费率"
        if messages:
            message += "；" + "；".join(messages) + "。未核实项保留最近快照"
        outcome = {"checked": min(r["checked"] for r in rows), "attempted": stamp,
                   "state": ("ok" if not messages else ("partial" if updates else "failed")), "message": message,
                   "verifiedCount":len(updates), "totalModels":len(rows), "changedModels":changed_models,
                   "addedModels":additions,
                   "failedSources":sorted(failed), "completedSources":len(URLS), "totalSources":len(URLS)}
        result = {"status": outcome, "catalog": rows}
        if updates:
            archive = directory / "price-history" / (day + ".json")
            archived = _read_json(archive,{})
            carried = archived.get("sameDayChanges") if isinstance(archived,dict) else None
            conflicts = {v for v in carried if isinstance(v,str)} if isinstance(carried,list) else set()
            prior = archived.get("intradayPrevious") if isinstance(archived, dict) else None
            intraday = dict(prior) if isinstance(prior, dict) else {}
            for row in previous:
                replacement = updates.get(row["model"])
                if row["checked"] == day and replacement and row["model"] in changed_models:
                    conflicts.add(row["model"])
                    intraday[row["model"]] = row
            _atomic_json(archive, dict(result,sameDayChanges=sorted(conflicts),intradayPrevious=intraday))
        _atomic_json(directory / "price-catalog.json", result)
        return outcome
