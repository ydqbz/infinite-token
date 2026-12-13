"""Small read-only view for the native strip. Never send paths or conversation text."""
import datetime as dt
import re

from ledger import ZONE


def _time(value):
    try:
        if isinstance(value, (int, float)):
            when = dt.datetime.fromtimestamp(value, ZONE)
        else:
            when = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if when.tzinfo:
            return when.astimezone(ZONE).isoformat(timespec="microseconds")
    except (TypeError, OverflowError, OSError, ValueError):
        return None


def _label(name):
    return name[:40] if re.fullmatch(r"[\w .+()\-]{1,100}",name or "") else "未知模型"


def activity(ledger, source, *, today=None):
    if not isinstance(source, str) or not source.strip() or len(source) > 64:
        raise ValueError("请选择工具")
    day = today or dt.datetime.now(ZONE).date()
    labels = [(day - dt.timedelta(days=n)).isoformat() for n in range(6, -1, -1)]
    with ledger.db() as db:
        db.create_function("meter_time",1,_time)
        db.execute("BEGIN")
        days = {row["day"]:dict(row) for row in db.execute("""
            SELECT day, SUM(tokens) tokens, SUM(COALESCE(cost,0)) cost,
                   SUM(CASE WHEN cost IS NULL THEN 0 ELSE tokens END) pricedTokens
            FROM events WHERE source=? AND day BETWEEN ? AND ? GROUP BY day""",
            (source, labels[0], labels[-1]))}
        # One entry per conversation, including those that switched models.
        # Do not use a bare model column with MAX(ts) across different offsets.
        recent = [dict(row) for row in db.execute("""
            SELECT CASE WHEN COUNT(DISTINCT model)=1 THEN MIN(model)
                        ELSE COUNT(DISTINCT model)||'个模型' END model,
                   SUM(tokens) tokens, MAX(meter_time(json_extract(payload,'$.ts'))) last
            FROM events WHERE day=? AND source=? GROUP BY session
            ORDER BY last DESC, tokens DESC, session LIMIT 3""", (labels[-1], source))]
    return dict(source=source, today=days.get(labels[-1],dict(tokens=0, cost=0, pricedTokens=0)),
                week=[days.get(label,{}).get("tokens",0) for label in labels],
                recent=[dict(model=_label(r["model"]),tokens=r["tokens"],
                             time=r["last"][11:16] if r["last"] else "—") for r in recent])
