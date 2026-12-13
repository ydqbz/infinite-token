"""Discover known application roots and user-selected metering exports."""
import json
import os
import tempfile
import threading
from pathlib import Path

CORE=("Codex","Claude Code","Antigravity")
ACCESS_LOCK=threading.Lock()
DESKTOP={
    "ChatGPT":("ChatGPT",), "Claude桌面":("Claude",), "Gemini桌面":("gemini",),
    "Kimi":("kimi",), "豆包":("Doubao",), "GitHub Copilot CLI":(),
    "Windsurf":("Windsurf",), "Kiro":("Kiro",), "Zed":("Zed",),
    "LM Studio":("LM Studio",), "Cherry Studio":("CherryStudio","Cherry Studio"),
    "CodeBuddy":("CodeBuddy","CodeBuddy CN"), "Ollama":(), "OpenCode":(),
}
HOME_FOLDERS={
    "GitHub Copilot CLI":".copilot","Ollama":".ollama","OpenCode":".local/share/opencode",
    "LM Studio":".lmstudio","Kiro":".kiro",
}


def read_roots(directory):
    config=Path(directory)/"source-roots.json"
    if not config.is_file():
        return {}
    with config.open(encoding="utf-8-sig") as stream:
        roots=json.load(stream)
    if not isinstance(roots,dict):
        raise ValueError("来源配置应为工具名与目录列表")
    for source,paths in roots.items():
        if not isinstance(source,str) or not isinstance(paths,list) or not all(isinstance(p,str) for p in paths):
            raise ValueError("来源配置中的路径列表格式不正确")
    return roots


def set_roots(directory,source,paths):
    if (not isinstance(source,str) or not source.strip() or len(source)>100 or
        source.startswith("外部用量 · ") or any(ord(c)<32 for c in source)):
        raise ValueError("工具名称无效")
    if not isinstance(paths,list) or len(paths)>64:
        raise ValueError("来源路径应为列表")
    chosen=[]
    for value in paths:
        if not isinstance(value,str) or not value.strip() or len(value)>4096:
            raise ValueError("来源路径无效")
        path=Path(os.path.expandvars(value.strip())).expanduser()
        if not path.is_absolute() or not path.exists():
            raise ValueError("请选择已存在的绝对路径")
        chosen.append(str(path.resolve()))
    directory=Path(directory)
    with ACCESS_LOCK:
        updated=read_roots(directory)
        if chosen:
            updated[source.strip()]=list(dict.fromkeys(chosen))
        else:
            updated.pop(source.strip(),None)
        directory.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=directory,delete=False) as f:
            temporary=Path(f.name)
            try:
                json.dump(updated,f,ensure_ascii=False,indent=2)
                f.flush()
                os.fsync(f.fileno())
            except BaseException:
                f.close()
                temporary.unlink(missing_ok=True)
                raise
        try:
            temporary.replace(directory/"source-roots.json")
        finally:
            temporary.unlink(missing_ok=True)
    return updated


def trae_files(root):
    for f in (root/"ModularData/ai-agent/database.db",root/"ModularData/ai-chat/database.db",
              root/"ai-agent/database.db",root/"ai-chat/database.db",root/"database.db"):
        if f.is_file():
            # Newer releases migrate the old store. Don't read both copies.
            return [f]
    return []


def selected_files(source,path):
    if path.is_file():
        if source=="Codex" and path.name.endswith((".jsonl",".jsonl.zst")):return [path]
        if source=="Claude Code" and path.suffix==".jsonl":return [path]
        if source=="Antigravity" and (path.suffix==".db" or path.name in ("transcript_full.jsonl","transcript.jsonl")):return [path]
        if source=="DeepSeek Harness" and path.name.endswith((".jsonl.zstd",".jsonl.zst",".jsonl")):return [path]
        if source in ("TRAE CN","TRAE") and path.suffix in (".sqlite",".sqlite3",".db"):return [path]
        if source=="Gemini CLI" and path.suffix in (".json",".jsonl"):return [path]
        if source=="Cursor" and path.name=="state.vscdb":return [path]
        if source=="VS Code Chat" and path.suffix in (".json",".jsonl"):return [path]
        return [path] if path.suffix.lower()==".csv" and source not in CORE else []
    if not path.is_dir():return []
    if source=="Codex":
        roots=[d for d in (path/"sessions",path/"archived_sessions") if d.is_dir()] or [path]
        return [p for root in roots for p in root.rglob("*.jsonl*") if p.name.endswith((".jsonl",".jsonl.zst"))]
    if source=="Claude Code":
        root=path/"projects" if (path/"projects").is_dir() else path
        return list(root.rglob("*.jsonl"))
    if source=="Antigravity":
        roots=[d for d in (path/"antigravity",path/"antigravity-cli") if d.is_dir()] or [path]
        files=[]
        for root in roots:
            # The default App/CLI root may also contain unrelated SQLite stores.
            # Explicitly selected conversation folders and single DBs still work.
            dbs=list((root/"conversations").glob("*.db"))
            if root.name not in ("antigravity","antigravity-cli"):
                dbs.extend(root.glob("*.db"))
            owners={d.stem for d in dbs}
            files.extend(dbs)
            for session in (root/"brain").glob("*"):
                # Avoid opening every log directory each second during Boost.
                if session.name in owners:continue
                logs=session/".system_generated/logs"
                for name in ("transcript_full.jsonl","transcript.jsonl"):
                    if (logs/name).is_file():
                        files.append(logs/name)
                        break
        return files
    if source in ("TRAE CN","TRAE"):
        return trae_files(path)
    if source=="DeepSeek Harness":
        root=path/"sessions" if (path/"sessions").is_dir() else path
        return [f for f in root.rglob("session*.jsonl*") if f.name.endswith((".jsonl",".jsonl.zstd",".jsonl.zst"))]
    if source=="Gemini CLI":
        root=path/"tmp" if (path/"tmp").is_dir() else path
        return [f for f in root.rglob("session-*.json*") if f.parent.name=="chats" and f.suffix in (".json",".jsonl")]
    if source=="Cursor":
        return [p for p in (path/"User/globalStorage/state.vscdb",path/"state.vscdb") if p.is_file()]
    if source=="VS Code Chat":
        root=path/"User/workspaceStorage" if (path/"User/workspaceStorage").is_dir() else path
        if root.name=="chatSessions":return list(root.glob("*.json*"))
        return list(root.glob("*/chatSessions/*.json*"))+list((path/"User/globalStorage/emptyWindowChatSessions").glob("*.json*"))
    return list(path.glob("*.csv"))


def discover_paths(directory):
    home=Path.home()
    roaming=Path(os.environ.get("APPDATA") or home/".config")
    local=Path(os.environ.get("LOCALAPPDATA") or home/".local/share")
    imported=directory/"导入"
    imported.mkdir(exist_ok=True)
    found={"外部用量":sorted(imported.glob("*.csv"))}
    defaults={"Cursor":[roaming/"Cursor"],"VS Code Chat":[roaming/"Code",roaming/"Code - Insiders"],
              "TRAE CN":[roaming/"Trae CN",roaming/"TRAE SOLO CN"],"TRAE":[roaming/"Trae",roaming/"TRAE SOLO"],
              "DeepSeek Harness":[home/".dsh"],"Gemini CLI":[(Path(os.environ.get("GEMINI_CLI_HOME") or home/".gemini"))/"tmp"]}
    for name,dirs in defaults.items():
        existing=[d for d in dict.fromkeys(dirs) if d.is_dir()]
        relevant=[f for root in existing for f in selected_files(name,root)]
        if relevant or name in ("Cursor","TRAE CN","DeepSeek Harness"):
            found[name]=relevant
        if not relevant and name in ("TRAE CN","TRAE","DeepSeek Harness") and existing:
            found[name]=existing[:1]
    programs=roaming/"Microsoft/Windows/Start Menu/Programs"
    packages=local/"Packages"
    package_dirs={"Claude桌面":list(packages.glob("Claude_*")),"ChatGPT":list(packages.glob("OpenAI.ChatGPT*"))}
    # Some builds list ChatGPT in Start using the same package identity as Codex.
    # Only mark the shared shell when its ChatGPT shortcut exists.
    start_apps=local/"Microsoft/WindowsApps"
    package_dirs["ChatGPT"].extend(p for p in (start_apps/"ChatGPT.exe",start_apps/"chatgpt-desktop.exe") if p.is_file())
    aliases={"Claude桌面":"Claude","Gemini桌面":"Gemini"}
    for name,folders in DESKTOP.items():
        markers=[roaming/f for f in folders]+package_dirs.get(name,[])
        if name in HOME_FOLDERS:markers.append(home/HOME_FOLDERS[name])
        display=aliases.get(name,name)
        markers.extend((programs/(display+".lnk"),programs/display/(display+".lnk")))
        marker=next((p for p in markers if p.exists()),None)
        if marker:found[name]=[marker]
    for source,paths in read_roots(directory).items():
        files=found.setdefault(source,[])
        for location in paths:
            root=Path(location).expanduser()
            files.extend(selected_files(source,root))
            if source not in CORE and root.is_dir():
                files.extend(root.glob("*.csv"))
    return {k:list(dict.fromkeys(v)) for k,v in found.items()}

