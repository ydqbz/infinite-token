"""Optional local sources. Do not estimate tokens from chat text."""
import csv
import datetime as dt
import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path
import desktop_sources
from adapters import NoMeasuredUsage, _integer
from source_paths import CORE, DESKTOP, discover_paths, read_roots, set_roots


def discover(data_dir):
    return discover_paths(Path(data_dir))


def handles(source):
    return source not in CORE


def note(source):
    if source in ("TRAE CN","TRAE"):
        return "读取本机ai-agent用量库或可读SQLite导出。受保护的数据库保留发现状态；可在该来源选择明文导出或标准用量CSV。"
    if source == "DeepSeek Harness":
        return "读取本机压缩及普通会话日志中的助手最终用量。每条回复按消息ID去重，缓存与普通输入分开计量。"
    if source == "Gemini CLI":
        return "读取项目会话里每条Gemini回复的Token数，区分普通输入、缓存与含思考的输出。"
    if source == "Cursor":
        return "只读本地SQLite中的响应计数。存在对话但没有正数计量时，历史用量未知。"
    if source == "VS Code Chat":
        return "已发现会话文件。本版仅识别此来源，尚未接入逐次用量；可通过外部用量导入已核实的记录。"
    if source in DESKTOP:
        return "本机已发现该工具的安装或数据目录。来源标记不含可计量的逐次用量，可选择该工具导出的标准用量CSV。"
    return "读取所选目录下的UTF-8用量CSV，仅导入其他来源尚未统计的记录。格式见使用说明。"


def cursor_events(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='cursorDiskKV'").fetchone():
            return
        # Select only accounting metadata from Cursor's JSON rows.
        rows = db.execute("""SELECT key,json_extract(value,'$.createdAt'),
            json_extract(value,'$.modelInfo.modelName'),json_extract(value,'$.tokenCount.inputTokens'),
            json_extract(value,'$.tokenCount.outputTokens') FROM cursorDiskKV
            WHERE key LIKE 'bubbleId:%' AND json_valid(value) AND json_extract(value,'$.type')=2
            AND (json_extract(value,'$.tokenCount.inputTokens')>0 OR json_extract(value,'$.tokenCount.outputTokens')>0)""")
        for key,stamp,model,inp,out in rows:
            if not stamp or any(v is not None and not _integer(v) for v in (inp,out)):
                continue
            yield dict(key=key,ts=desktop_sources.timestamp(stamp),model=model or "未知模型",project=None,session=key.split(":")[1],
                       input=inp,output=out,cached=None,write5=None,write1h=None,
                       total=(inp or 0)+(out or 0),complete=False,total_is_lower_bound=inp is None or out is None)


def parse_file(source,path):
    path=Path(path)
    if path.is_dir() or path.suffix.lower()==".lnk":
        raise NoMeasuredUsage("已发现安装或数据目录，尚无可计量文件")
    if path.suffix.lower()==".csv":
        for row in csv_events(path):
            if source=="外部用量" or row["tool"].casefold()==source.casefold():
                yield row
        return
    if source == "DeepSeek Harness":
        yield from desktop_sources.with_usage(desktop_sources.harness(path))
        return
    if source in ("TRAE CN","TRAE"):
        yield from desktop_sources.with_usage(desktop_sources.trae(path,source))
        return
    if source == "Gemini CLI":
        yield from desktop_sources.with_usage(desktop_sources.gemini_cli(path))
        return
    if source == "Cursor":
        yield from desktop_sources.with_usage(cursor_events(path))
        return
    raise NoMeasuredUsage("已发现来源，尚无可核实Token")


def csv_events(path):
    with path.open(encoding="utf-8-sig",newline="") as stream:
        rows = csv.DictReader(stream)
        if not {"id","timestamp","tool","model","total"} <= set(rows.fieldnames or ()):
            raise ValueError("CSV缺少必需列")
        for row in rows:
            stamp = dt.datetime.fromisoformat(row["timestamp"].replace("Z","+00:00"))
            if stamp.tzinfo is None or not row["id"] or not row["tool"]:
                raise ValueError("导入行缺少标识或时区")
            total = int(row["total"])
            fields = {k:int(row[k]) if row.get(k) else None for k in ("input","cached","write5","write1h","output")}
            if total < 0 or any(v is not None and v < 0 for v in fields.values()):
                raise ValueError("用量应为非负整数")
            complete = all(v is not None for v in fields.values())
            if complete and total != sum(fields.values()):
                raise ValueError("总量与已填分项不符")
            key = hashlib.sha256((row["tool"]+"\x1f"+row["id"]).encode()).hexdigest()
            yield dict(key=key,ts=stamp.isoformat(),model=row["model"],project=row.get("project"),
                       session=row.get("session") or row["id"],tool=row["tool"],total=total,
                       complete=complete,**fields)

