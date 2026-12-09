"""Optional local sources. Do not estimate tokens from chat text."""
import csv
import datetime as dt
import hashlib
import os
import sqlite3
from pathlib import Path


def discover(data_dir):
    cursor = Path(os.environ.get("APPDATA", Path.home())) / "Cursor/User/globalStorage/state.vscdb"
    files = {"Cursor": [cursor] if cursor.is_file() else []}
    vscode = Path(os.environ.get("APPDATA", Path.home())) / "Code/User/workspaceStorage"
    chat_files = sorted(vscode.glob("*/chatSessions/*.json*"))
    if chat_files:
        files["VS Code Chat"] = chat_files
    imported = data_dir / "导入"
    imported.mkdir(exist_ok=True)
    files["外部用量"] = sorted(imported.glob("*.csv"))
    return files


def note(source):
    if source == "Cursor":
        return "只读本地SQLite中的响应计数。存在对话但没有正数计量时，历史用量未知。"
    if source == "VS Code Chat":
        return "已发现会话文件。V1.0.0仅识别此来源，尚未接入逐次用量；可通过外部用量导入已核实的记录。"
    return "读取数据目录“导入”下的UTF-8 CSV，仅导入其他来源尚未统计的记录。格式见使用说明。"


def cursor_events(path):
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='cursorDiskKV'").fetchone():
            return
        # Select only accounting metadata from Cursor's JSON rows.
        rows = db.execute("""SELECT key,json_extract(value,'$.createdAt'),
            json_extract(value,'$.modelInfo.modelName'),json_extract(value,'$.tokenCount.inputTokens'),
            json_extract(value,'$.tokenCount.outputTokens') FROM cursorDiskKV
            WHERE key LIKE 'bubbleId:%' AND json_valid(value) AND json_extract(value,'$.type')=2
            AND (json_extract(value,'$.tokenCount.inputTokens')>0 OR json_extract(value,'$.tokenCount.outputTokens')>0)""")
        for key,stamp,model,inp,out in rows:
            if not stamp:
                continue
            if isinstance(stamp,(int,float)) and stamp > 1e12:
                stamp /= 1000
            yield dict(key=key,ts=stamp,model=model or "未知模型",project=None,session=key.split(":")[1],
                       input=inp,output=out,cached=None,write5=None,write1h=None,
                       total=(inp or 0)+(out or 0),complete=False)


def parse_file(source,path):
    if source == "VS Code Chat":
        return
    if source == "Cursor":
        yield from cursor_events(path)
        return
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

