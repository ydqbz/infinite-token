"""Two views of one ledger snapshot, grouped by model or by project."""
import datetime as dt
import json
from collections import OrderedDict
from threading import Lock

import pricing
from ledger import add, empty_group, rank


def breakdown(event, quoted, total):
    if quoted.get("cost") is not None:
        parts = [(p["label"], p["tokens"], p["cost"]) for p in quoted.get("items", [])]
        if parts and sum(p[1] for p in parts) == total:
            return parts
        return [("未分项", total, quoted["cost"])]
    counts = []
    for key, label in pricing.LABELS.items():
        # A source with incomplete cache metadata may report inclusive input.
        # Only classify ordinary input if the provider reconciled all the fields.
        if key == "input" and not event.get("complete"):
            continue
        n = event.get(key)
        if type(n) is int and n > 0:
            counts.append((label, n, None))
    used = sum(part[1] for part in counts)
    if used > total:
        return [("未分项", total, None)]
    if used < total:
        counts.append(("未分项", total - used, None))
    return counts


class ProjectFlow:
    def __init__(self, ledger):
        self.ledger = ledger
        self.cache = OrderedDict()
        self.lock = Lock()
        self.daily = OrderedDict()

    def _day(self, db, book, day, version):
        key = (day, version)
        with self.lock:
            if key in self.daily:
                self.daily.move_to_end(key)
                return self.daily[key]
        # Cache compact aggregates, never event payloads or conversation IDs.
        buckets = {}
        for row in db.execute("""SELECT project,model,company,source,tokens,cost,payload
                                 FROM events WHERE day=?""", (day,)):
            ident = (row["project"], row["model"], row["company"], row["source"])
            if ident not in buckets:
                buckets[ident] = empty_group(items={})
            bucket = buckets[ident]
            event = json.loads(row["payload"])
            event["model"] = row["model"]
            quote = pricing.quote_row(event, book.lookup(row["model"], day)) if row["cost"] is not None else {}
            inferred = quote.get("evidenceState") == "inferred"
            add(bucket, row, inferred)
            for label, n, cost in breakdown(event, quote, row["tokens"]):
                item = bucket["items"].setdefault(label, dict(label=label,tokens=0,pricedTokens=0,cost=0.0))
                item["tokens"] += n
                if cost is not None:
                    item["pricedTokens"] += n
                    item["cost"] += cost
                    if inferred and n:
                        item["inferredTokens"] = item.get("inferredTokens", 0) + n
        with self.lock:
            self.daily[key] = buckets
            if len(self.daily) > 512:
                self.daily.popitem(last=False)
        return buckets

    def read(self, day, days):
        end = dt.date.fromisoformat(day)
        dates = [(end - dt.timedelta(days=i)).isoformat() for i in reversed(range(days))]
        start = dates[0]
        with self.ledger.priced_snapshot() as (db, book):
            revisions = dict(db.execute("SELECT day,revision FROM flow_days WHERE day BETWEEN ? AND ?", (start, day)))
            cache_key = (day, days, tuple(revisions.get(d, 0) for d in dates))
            with self.lock:
                if cache_key in self.cache:
                    self.cache.move_to_end(cache_key)
                    return self.cache[cache_key]
            batches = [self._day(db, book, d, revisions.get(d, 0)) for d in dates]
        totals = empty_group()
        projects, models = {}, {}
        for buckets in batches:
            for (name, model_id, company, tool), bucket in buckets.items():
                key = (model_id, company)
                if name not in projects:
                    projects[name] = empty_group(project=name, models={})
                project = projects[name]
                if key not in models:
                    models[key] = empty_group(model=model_id, company=company, projects=[], sources={}, items={})
                model = models[key]
                if tool not in model["sources"]:
                    model["sources"][tool] = empty_group(source=tool)
                if key not in project["models"]:
                    project["models"][key] = empty_group(model=model_id, company=company, items={})
                pair = project["models"][key]
                for group in (project, pair, model, model["sources"][tool], totals):
                    for field in ("events", "tokens", "pricedTokens", "cost"):
                        group[field] += bucket[field]
                    if bucket.get("inferredTokens"):
                        group["inferredTokens"] = group.get("inferredTokens", 0) + bucket["inferredTokens"]
                for label, part in bucket["items"].items():
                    for items in (pair["items"], model["items"]):
                        item = items.setdefault(label, dict(label=label,tokens=0,pricedTokens=0,cost=0.0))
                        for field in ("tokens", "pricedTokens", "cost"):
                            item[field] += part[field]
                        if part.get("inferredTokens"):
                            item["inferredTokens"] = item.get("inferredTokens", 0) + part["inferredTokens"]
        order = {label: i for i,label in enumerate(("普通输入","缓存读取","缓存写入（5分钟）","缓存写入（1小时）","缓存写入（30分钟）","缓存写入（12小时）","输出（含推理）"))}
        def sorted_items(group):
            return sorted(group["items"].values(), key=lambda item: order.get(item["label"],99))

        for project in projects.values():
            for key, pair in project["models"].items():
                # Transpose existing project-model pairs without duplicating every line item.
                models[key]["projects"].append(dict(project=project["project"],
                    **{k:v for k,v in pair.items() if k in ("tokens","pricedTokens","cost","events","inferredTokens")}))
                pair["items"] = sorted_items(pair)
            project["models"] = rank(project["models"].values())
        for model in models.values():
            model["projects"] = rank(model["projects"])
            model["sources"] = rank(model["sources"].values())
            model["items"] = sorted_items(model)
        result = dict(start=start, date=day, days=days, totals=totals,
                      projects=rank(projects.values()), models=rank(models.values()))
        with self.lock:
            self.cache[cache_key] = result
            if len(self.cache)>8:
                self.cache.popitem(last=False)
        return result

