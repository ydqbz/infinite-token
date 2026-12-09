"""Native, read-only token readers for desktop/CLI records.

Only documented accounting objects and their attribution fields become events.
"""
import contextlib
import datetime as dt
import json
import sqlite3

from adapters import NoMeasuredUsage, UnsupportedFormat, _integer, _key, _records, _row


def timestamp(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value >= 1_000_000_000_000:
            value /= 1000
        if not 946684800 <= value < 7258118400:
            raise UnsupportedFormat("用量记录的时间不在可识别范围")
        return dt.datetime.fromtimestamp(value, dt.timezone.utc).isoformat()
    return value


def measured(stamp, model, project, session, key, total, inp, out, cache, write, source):
    parts = [inp, out, cache, write]
    complete = all(_integer(n) for n in parts)
    if total is None and complete:
        total = sum(parts)
    if not _integer(total) or not total:
        return None
    return _row(timestamp(stamp), model, project, session, key,
                total=total, input=inp if _integer(inp) else None,
                output=out if _integer(out) else None, cached=cache if _integer(cache) else None,
                unknown_write=write if _integer(write) else None, write5=0, write1h=0,
                complete=complete and sum(parts)==total, single_request=True, detail=source)


def harness(path):
    session = project = model = ""
    for record in _records(path):
        kind = record.get("type")
        data = record.get("data")
        if kind == "session":
            session,project = record.get("id") or "", record.get("cwd") or ""
            continue
        if not isinstance(data,dict):
            continue
        if kind == "request/context":
            model = data.get("model") or ""
        if kind != "assistant/message" or not isinstance(data.get("usage"),dict):
            continue
        # Stream chunks include a second copy of this exact usage object.
        msg, u = data.get("message") or {},data["usage"]
        src = msg.get("source") or {}
        if not session or (not msg.get("id") and not _integer(record.get("seq"))):
            continue
        key = (_key("harness-message",msg["id"]) if msg.get("id") else
               _key("harness-step",session,record["seq"]))
        row = measured(record.get("time"),src.get("model") or model,project,session,key,
                       u.get("totalTokens"),u.get("inputTokens"),u.get("outputTokens"),
                       u.get("cacheReadTokens",0),u.get("cacheWriteTokens",0),"DeepSeek Harness")
        if row:
            yield row


def trae(path, source):
    # Columns used by the public Trae turn schema. Totals in context.token_usage
    # include cache hits in prompt and reasoning tokens in completion.
    with path.open("rb") as stream:
        if stream.read(16) != b"SQLite format 3\x00":
            raise UnsupportedFormat("本机会话库不是明文SQLite，可另选可读导出或导入CSV")
    with contextlib.closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        tabs={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "chat_turn" not in tabs:
            raise UnsupportedFormat("未找到受支持的TRAE计量表")
        cols={row[1] for row in db.execute("pragma table_info(chat_turn)")}
        if not {"turn_id","session_id","created_at","context"} <= cols:
            raise UnsupportedFormat("不支持的TRAE计量表字段")
        projects={}
        if {"chat_session","project"} <= tabs:
            session_cols={r[1] for r in db.execute("pragma table_info(chat_session)")}
            proj_cols={r[1] for r in db.execute("pragma table_info(project)")}
            if {"session_id","project_id"} <= session_cols and {"project_id","absolute_path"} <= proj_cols:
                projects=dict(db.execute("select s.session_id,p.absolute_path from chat_session s join project p on p.project_id=s.project_id"))
        sql="""SELECT turn_id,session_id,created_at,
            json_extract(context,'$.chat_start_time'),
            json_extract(context,'$.token_usage'),
            coalesce(nullif(json_extract(context,'$.persist_user_message_context.model_info.config_name'),''),
                     nullif(json_extract(context,'$.persist_user_message_context.model_info.model_name'),''),
                     json_extract(context,'$.persist_user_message_context.model_info.display_model_name'))
            FROM chat_turn WHERE turn_id!='' AND json_valid(context) AND json_type(context,'$.token_usage')='object'"""
        if "deleted_at" in cols:
            sql+=" AND coalesce(deleted_at,0)=0"
        for ident,session,stamp,started,usage,model in db.execute(sql):
            u=json.loads(usage)
            inp,out=u.get("prompt_tokens"),u.get("completion_tokens")
            cache,write=u.get("cache_read_input_tokens",0),u.get("cache_creation_input_tokens",0)
            plain=inp-cache-write if all(_integer(v) for v in (inp,cache,write)) and inp>=cache+write else None
            total=u.get("total_tokens")
            if total is None and _integer(inp) and _integer(out):
                total=inp+out
            # A turn may summarize multiple API requests, so a long-context tier
            # cannot be inferred from its combined prompt length.
            row=measured(started or stamp,model,projects.get(session),session,
                         _key("trae",session,ident),total,plain,out,cache,write,source)
            if row:
                row["single_request"]=False
                yield row


def gemini_cli(path):
    session=project=""
    if path.suffix==".json":
        with path.open(encoding="utf-8") as f:
            document=json.load(f)
        if not isinstance(document,dict):
            raise UnsupportedFormat("未知Gemini会话结构")
        session=document.get("sessionId") or ""
        project=(document.get("directories") or [document.get("projectHash")])[0]
        records=document.get("messages") or []
    else:
        records=_records(path)
    for record in records:
        if not isinstance(record,dict):
            continue
        if record.get("sessionId"):
            session=record["sessionId"]
            project=(record.get("directories") or [record.get("projectHash")])[0]
        u=record.get("tokens")
        if record.get("type")!="gemini" or not isinstance(u,dict) or not record.get("id"):
            continue
        inp,out,cache=u.get("input"),u.get("output"),u.get("cached",0)
        thoughts,tool=u.get("thoughts",0),u.get("tool",0)
        plain=inp-cache if _integer(inp) and _integer(cache) and inp>=cache else None
        output=out+thoughts if _integer(out) and _integer(thoughts) else None
        row=measured(record.get("timestamp"),record.get("model"),project,session,
                     _key("gemini",record["id"]),u.get("total"),plain,output,cache,0,"Gemini CLI")
        if row:
            if tool:
                row["complete"]=False
            yield row


def with_usage(rows):
    any_measured=False
    for row in rows:
        any_measured=True
        yield row
    if not any_measured:
        raise NoMeasuredUsage("文件未提供可核验的逐次Token")

