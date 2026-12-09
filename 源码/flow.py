"""Project and model drill-down using the same event prices as the ledger."""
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

    def read(self, day, days):
        start = (dt.date.fromisoformat(day) - dt.timedelta(days=days-1)).isoformat()
        with self.ledger.price_lock, self.ledger.db() as db:
            db.execute("BEGIN")
            rev = db.execute("SELECT v FROM meta WHERE k='revision'").fetchone()[0]
            key = (day, days, rev)
            with self.lock:
                if key in self.cache:
                    self.cache.move_to_end(key)
                    return self.cache[key]
            totals = empty_group()
            projects = {}
            rows = db.execute("""SELECT day,project,model,company,tokens,cost,payload
                FROM events WHERE day BETWEEN ? AND ?""", (start, day))
            for row in rows:
                project = projects.setdefault(row["project"], empty_group(project=row["project"], models={}))
                model = project["models"].setdefault((row["model"],row["company"]),
                    empty_group(model=row["model"], company=row["company"], items={}))
                for group in (project, model, totals):
                    add(group, row)
                event = json.loads(row["payload"])
                quote = self.ledger.quote_event(event, row["day"]) if row["cost"] is not None else {}
                for label, n, cost in breakdown(event, quote, row["tokens"]):
                    item = model["items"].setdefault(label, dict(label=label,tokens=0,pricedTokens=0,cost=0.0))
                    item["tokens"] += n
                    if cost is not None:
                        item["pricedTokens"] += n
                        item["cost"] += cost
        order = {label: i for i,label in enumerate(("普通输入","缓存读取","缓存写入（5分钟）","缓存写入（1小时）","缓存写入（30分钟）","缓存写入（12小时）","输出（含推理）"))}
        for project in projects.values():
            for model in project["models"].values():
                model["items"] = sorted(model["items"].values(), key=lambda item: order.get(item["label"],99))
            project["models"] = rank(project["models"].values())
        result = dict(start=start, date=day, days=days, totals=totals, projects=rank(projects.values()))
        with self.lock:
            self.cache[key] = result
            if len(self.cache)>8:
                self.cache.popitem(last=False)
        return result

