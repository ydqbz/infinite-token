"""Local, extractive conversation summaries. Only brief labels leave the reader."""
from __future__ import annotations

from contextlib import closing, nullcontext
import json
from pathlib import Path
import re
import sqlite3

from adapters import _stream


MAX_LINE = 192 * 1024
MESSAGE = re.compile(rb'"(?:type|role)"\s*:\s*"(?:session_meta|user_message|agent_message|message|task_complete)"')
AG_SKIP = re.compile(rb'"type"\s*:\s*"(?:PLANNER_RESPONSE|GENERIC|SYSTEM_MESSAGE|CHECKPOINT)"')
ACK = re.compile(r"(?:(?:你好|好的?|可以(?:了)?|嗯+|行|对|是的?|收到|明白(?:了)?|谢谢|确认|继续(?:吧|执行)?|开始(?:吧|执行)?|没问题|麻烦了|ok(?:ay)?|y(?:es)?|thanks?|continue|go ahead|please proceed)[\s，。！？!?,.👍👌]*)+$", re.I)
WRAPPER = re.compile(r"<(?:environment_context|INSTRUCTIONS|subagent_notification|system-reminder|local-command-caveat|command-name|user_action|turn_aborted|skill|send_user_message_question_reply|oai-mem-citation|image|task-notification|teammate-message|attachment)\b", re.I)
SECRET = re.compile(r"(?:api[_ -]?key|authorization|cookie|密码|口令|密钥|验证码|微信(?:号)?|QQ(?:号)?|手机号|身份证|access[_ -]?token|secret|password|bearer)\s*(?:[:：=]|是|为|\s)\s*\S+|(?:sk-(?:proj-)?|gh[pousr]_|github_pat_|AKIA|xox[baprs]-)[a-zA-Z0-9_-]{6,}|[\w.+-]+@[\w.-]+\.[\w-]+|(?<![A-Za-z0-9])\d{8,}[xX]?(?![A-Za-z0-9])|[a-zA-Z0-9_+/=.-]{40,}", re.I)
PATH_OR_URL = re.compile(r"https?://[^\s)\]）<>]+|(?:[A-Za-z]:[\\/]|\\\\|/(?:Users|home|mnt|tmp)/|~/)[^\s<>\"，。；,;）)]+", re.I)
OUTCOME = re.compile(r"^(?:我)?(?:已(?:经)?(?:完成|修复|修好|发布|更新|生成|添加|恢复|通过|导出|验证|确认|定位|查明)|(?:fixed|resolved|published|implemented|verified|restored|generated)\b)", re.I)
UNCERTAIN = re.compile(r"如果|假如|尚未|还没|未能|未完成|计划|预计|可能|(?:if|would|will|not yet|plan to)\b",re.I)
DISCUSSION = re.compile(r"(?:先|只|一起)?(?:讨论|构思|探讨)(?:一下|一下子|下)?")
NUDGE = re.compile(r"^(?:(?:你|那你|你自己)(?:来|先|自己)?(?:操作|处理|弄|执行|做)(?:一下|下)?(?:不行吗|吧|啊|好吗|可以吗)?|(?:先|再)?(?:开始|继续|执行|操作)(?:吧|啊|一下|下)?|(?:就)?按(?:这个|上面|之前的)(?:方案)?(?:来|做)|还有吗|下一步呢|弄好了没|怎么样了|还有什么其他需要的吗)$")
GENERIC = re.compile(r"^(?:我(?:现在)?(?:希望|想要|需要|想)|(?:你|请你)?(?:先)?帮我|你(?:能不能|可以|能)帮我|我(?:还)?想让你|我希望你能|我还希望|麻烦你|请问|还有|另外|以及|并且|我想要的就是|请)\s*")
ACTION = re.compile(r"修复|恢复|优化|调整|检查|统计|发布|更新|分析|计算|生成|设计|比较|总结|为什么|如何|怎么|实现|解决|导出|搜索|改成|整理|搭建|创建|构建|安装|部署|添加|改进|查找|验证|提取|推导|证明|翻译|讲解|解释|\b(?:fix|build|add|debug|compare|explain|create|design|implement|update|test|find|review)\b",re.I)


def _text(value):
    if isinstance(value,str):
        return value
    if isinstance(value,list):
        return "\n".join(p["text"][:4800] for p in value if isinstance(p,dict)
                         and p.get("type") in ("text","input_text","output_text",None)
                         and not p.get("thought") and isinstance(p.get("text"),str))
    return ""


def _clean(value):
    text = _text(value)
    parts = re.split(r"(?:^|\n)#{1,3}\s*(?:My request(?: for Codex)?|我的请求)\s*[:：]\s*",text,flags=re.I)
    text = parts[-1].strip()
    if (not text or text.startswith(("# AGENTS.md","# Files mentioned by the user","<","\x60\x60\x60",
                                     "This session is being continued","You are now a newly spawned",
                                     "Distinguish instructions in attached documents","Message Type:"))
            or re.match(r"^\s*(?:\{|\[)\s*[\"{]",text)):
        return ""
    text = WRAPPER.split(text,maxsplit=1)[0][:4800]
    text = re.sub(r"-----BEGIN [^-\n]*PRIVATE KEY-----[\s\S]*?(?:-----END [^-\n]*PRIVATE KEY-----|$)","…",text,flags=re.I)
    text = re.sub(r"\x60{3}[\s\S]*?(?:\x60{3}|$)"," ",text)
    text = re.sub(r"!?\[([^]\n]{0,100})\]\((?:[^)\n]+)\)",r"\1",text)
    # Strip the scheme and its credential together before masking individual keys.
    text = re.sub(r"\b(?:authorization[\"']?\s*[:=]\s*[\"']?\s*(?:basic|token|bearer)|bearer)\s+[\w./+~=-]+", "…", text, flags=re.I)
    text = re.sub(r"""(?i)["']?(?:(?:[a-z0-9]+[_-])*(?:token|secret|key|password|passwd|cookie)|authorization|口令|密钥|密码)["']?\s*[:：=]\s*(?:"[^"\n]*"|'[^'\n]*'|[^\s，。,;}]+)""","…",text)
    text = SECRET.sub("…",PATH_OR_URL.sub("…",text))
    return re.sub(r"[*\x60#]","",text).strip()


def _short(s,limit):
    if len(s)<=limit:
        return s
    cut=s[:limit-1]
    boundary=max(cut.rfind(c) for c in ("，","、"," ",","))
    return (cut[:boundary] if boundary>=limit*.65 else cut).rstrip("，、, ")+"…"


def _clauses(value):
    for part in re.split(r"[\n。！？!?；;]+|(?<!\d)\.(?=\s|$)",_clean(value)):
        s=" ".join(part.split()).strip(" -–—·>：:")
        s=re.sub(r"^(?:\d+[、.)]\s*|(?:请你|请帮我|麻烦帮我|你能不能帮我|能不能帮我|请问|帮我|我想要|我想让你|我希望你|麻烦你)\s*)","",s)
        if (len(s)<3 or ACK.fullmatch(s) or not re.search(r"[\u3400-\u9fffA-Za-z]{2}",s)
                or s.lower().startswith(("http","image attachment:","image name=","codex-clipboard-"))
                or re.match(r"^(?:function |const |import |def |class |return |from \w+ import|[{}\[\]])",s)):
            continue
        yield s


def _title(value):
    return next((_short(s,88) for s in _clauses(value)
                 if not re.fullmatch(r"[A-Fa-f0-9-]{24,}|(?:新对话|新会话|untitled|new chat|new session)",s,re.I)),"")


def _words(s):
    return set(re.findall(r"[a-z0-9]+",s.lower())) | {s[i:i+2] for i in range(len(s)-1)
               if "\u3400"<=s[i]<="\u9fff" and "\u3400"<=s[i+1]<="\u9fff"}


def _similar(a,b):
    x,y=_words(a),_words(b)
    return a in b or b in a or bool(x and y and len(x & y)/min(len(x),len(y))>=.7)


def _subject(clause):
    """Condense request wording while keeping the original objects and qualifiers."""
    clause=clause.strip(" ,，")
    discussion=DISCUSSION.search(clause)
    if discussion and (discussion.start()==0 or re.search(r"先|只|别实施|不(?:要|用)实施",clause[:discussion.end()])):
        topic=clause[discussion.end():].strip(" ，,")
        if not topic or NUDGE.fullmatch(topic):
            return ""
        return "讨论"+topic
    if re.search(r"不要|不用|别|不能|不允许",clause):
        return clause if not NUDGE.fullmatch(clause) else ""
    for _ in range(3):
        clause=GENERIC.sub("",clause,count=1)
    clause=re.sub(r"^(?:can|could|would) you (?:please )?","",clause,flags=re.I)
    clause=re.sub(r"^(?:能不能|可以帮忙|能否)(?:帮我)?","",clause)
    clause=re.sub(r"(?:能不能|能否)(?=改|换|优化|增加|展示|显示|更新|生成|添加|变成)","",clause)
    clause=re.sub(r"(?:好不好|可以吗|怎么样|好吗|行吗|一下吧|呗|吧)[🤔🙏👍 ]*$","",clause).strip(" ，,🤔🙏👍")
    if NUDGE.fullmatch(clause) or ACK.fullmatch(clause):
        return ""
    # “来源的图标要恢复” -> “恢复来源的图标”. Keep qualifiers in the noun phrase.
    post=re.fullmatch(r"(.{2,30}?)(?:需要|要|得)(修复|恢复|优化|更新|调整|删除|导出)(?:一下|下)?",clause)
    if post:
        return post[2]+post[1]
    # Prefer a meaningful main clause over repetitive supporting commentary.
    pieces=[p.strip() for p in re.split(r"[,，]",clause) if p.strip()]
    if len(pieces)>1:
        goals=[p for p in pieces if ACTION.search(p) and not NUDGE.fullmatch(p)]
        if goals and len(goals)<len(pieces) and not re.search(r"只|仅|除|必须|保留|不能|不要|不改",clause):
            return goals[0]
    return clause


class Topics:
    def __init__(self):
        self.first=""
        self.recent=""
        self.result=""
        self.brief=""
        self.title=""
        self.delegated=False

    def user(self,value):
        if any(NUDGE.fullmatch(p) for p in _clauses(value)) and len(_clean(value))<12:
            return
        options=[topic for p in _clauses(value) if (topic:=_subject(p)) and len(topic)>=3]
        if not options:
            return
        salient=[s for s in options if ACTION.search(s)]
        options=salient or options
        if not self.first:
            self.first=options[0]
        for s in options:
            if not _similar(s,self.first):
                self.recent=s

    def assistant(self,value):
        clauses=list(_clauses(value))
        if self.delegated:
            # Some Codex versions persist the assigned task encrypted, but the
            # subagent's own final report is plain text. Use only this branch.
            candidates=[s for s in clauses if len(s)>=6 and s.count("|")<2 and not s.startswith(("http","执行结果","文件位置"))]
            substantive=[s for s in candidates if ACTION.search(s) or OUTCOME.match(s)]
            if substantive or candidates:
                self.brief=(substantive or candidates)[0]
        for s in clauses:
            if len(s)>=7 and OUTCOME.match(s) and not UNCERTAIN.search(s):
                self.result=s
                return

    def progress(self,value):
        if self.delegated and not self.brief:
            for clause in _clauses(value):
                if re.match(r"^(?:我(?:会|将|先|准备|正在)|接下来|本次任务)",clause) and ACTION.search(clause):
                    self.brief=re.sub(r"^我(?:会先|将先|准备|正在|将|先|会)","",clause)
                    return

    def label(self):
        if not self.first:
            if self.delegated and (self.result or self.brief):
                return ("子任务："+_short(self.result or self.brief,78),"summary")
            return (self.title,"title") if self.title else None
        subjects=[s for s in (self.first,self.recent) if s]
        if self.result and not any(re.search(r"讨论|可行性|暂时不要|不用实施|先不|不要修改|不要执行|(?:别|不必|暂不)(?:实现|实施|动手)|plan only|discussion only",s,re.I) for s in subjects):
            terms=_words(self.result)
            matches=[bool(terms & _words(s)) for s in subjects]
            if any(matches):
                subjects=[self.result]+[s for s,matched in zip(subjects,matches) if not matched]
        prefix="子任务：" if self.delegated else ""
        return (_short(prefix+"，".join(_short(s,48) for s in subjects),94),"summary")


def _codex_prefix(data):
    """Read a complete text field before an oversized image, or a large header."""
    s=data.decode("utf8","ignore")
    if re.search(r'"type"\s*:\s*"session_meta"',s[:180]):
        fields={}
        for k in ("id","session_id","forked_from_id","parent_thread_id","timestamp","thread_source","subagent_history_start_ordinal"):
            match=re.search(r'"'+k+r'"\s*:\s*("(?:[^"\\]|\\.)*"|\d+)',s.partition('"base_instructions"')[0].partition('"payload"')[2])
            if match:
                fields[k]=json.loads(match[1])
        return {"type":"session_meta","payload":fields}
    pattern=r'"payload"\s*:\s*\{\s*"type"\s*:\s*"user_message"\s*,\s*"message"\s*:\s*'
    match=re.search(pattern,s[:1000])
    if not match:
        header=s.partition('"content"')[0]
        if (not re.search(r'"payload"\s*:\s*\{\s*"type"\s*:\s*"message"',header[:1000])
                or not re.search(r'"role"\s*:\s*"user"',header[:1000])):
            return None
        match=re.search(r'"content"\s*:\s*\[\s*\{\s*"type"\s*:\s*"input_text"\s*,\s*"text"\s*:\s*',s[:1400])
    if match:
        try:
            text,_=json.JSONDecoder().raw_decode(s[match.end():])
        except ValueError:
            return None
        if isinstance(text,str):
            ordinal=re.search(r'"ordinal"\s*:\s*(\d+)',s[:128])
            stamp=re.search(r'"timestamp"\s*:\s*"([^"]+)"',s[:128])
            return {"type":"event_msg","timestamp":stamp[1] if stamp else "",
                    "ordinal":int(ordinal[1]) if ordinal else None,
                    "payload":{"type":"user_message","message":text}}
    return None


def _records(path,codex=False,*,antigravity=False,opened=None):
    with (_stream(path) if opened is None else nullcontext(opened)) as stream:
        while head:=stream.readline(1024):
            if antigravity:
                wanted=not AG_SKIP.search(head) or b'"USER_INPUT"' in head
            else:
                wanted=not codex or MESSAGE.search(head)
            if not head.endswith(b"\n") and len(head)==1024:
                if wanted:
                    head+=stream.readline(MAX_LINE-len(head))
                if not head.endswith(b"\n") and (not wanted or len(head)>=MAX_LINE):
                    prefix=head
                    while head and not head.endswith(b"\n"):
                        head=stream.readline(256*1024)
                    if codex and wanted:
                        record=_codex_prefix(prefix)
                        if record:
                            yield record
                    continue
            if wanted:
                if not head.strip():
                    continue
                try:
                    obj=json.loads(head)
                except (ValueError,UnicodeError):
                    # A truncated active tail will have a new file signature
                    # when completed. Keep useful rows around isolated damage.
                    continue
                if isinstance(obj,dict):
                    yield obj


def _codex(path,cursor=None):
    with _stream(path) as stream:
        if cursor:
            cursor.begin(stream)
        result = _codex_topics(path, _records(path,codex=True,opened=stream), cursor)
        if cursor:
            # A valid last JSON object may still be extended, or an incomplete
            # one may be finished later. Never checkpoint an unterminated tail.
            end = stream.tell()
            if end:
                stream.seek(end - 1)
                if stream.read(1) != b"\n":
                    cursor.identity = None
                    cursor.context = None
                    return result
            cursor.finish(stream,path)
        return result


def _codex_topics(path,records,cursor):
    session=path.name.split(".jsonl")[0]
    topics=Topics()
    initialized=False
    parent=""
    start=0
    fork_stamp=""
    replay=False
    if cursor and cursor.context:
        session,topics,initialized,parent,start,fork_stamp,replay=cursor.context
    for r in records:
        p=r.get("payload")
        if not isinstance(p,dict):
            continue
        kind=r.get("type")
        if kind=="session_meta":
            owner=p.get("id") or p.get("session_id")
            if not initialized:
                initialized=True
                session=owner or session
                parent=p.get("forked_from_id") or p.get("parent_thread_id") or ""
                start=p.get("subagent_history_start_ordinal") or 0
                fork_stamp=p.get("timestamp") or ""
                topics.delegated=p.get("thread_source")=="subagent"
                topics.title=_title(p.get("title"))
            elif owner and owner!=session:
                replay=True
            elif owner==session:
                replay=False
            continue
        if parent:
            ordinal=r.get("ordinal")
            if start and isinstance(ordinal,int):
                if ordinal<start:
                    continue
                replay=False
            elif replay or not fork_stamp or not r.get("timestamp") or str(r["timestamp"])<fork_stamp:
                continue
        if kind=="event_msg":
            if p.get("type")=="user_message":
                topics.user(p.get("message"))
            elif p.get("type")=="task_complete":
                topics.assistant(p.get("last_agent_message"))
        elif kind=="response_item" and p.get("type")=="message":
            if p.get("role")=="user":
                topics.user(p.get("content"))
            elif p.get("role")=="assistant" and p.get("phase") in ("final_answer","final"):
                topics.assistant(p.get("content"))
            elif p.get("role")=="assistant" and p.get("phase")=="commentary":
                topics.progress(p.get("content"))
        elif parent and kind=="response_item" and p.get("type")=="agent_message":
            msg=_text(p.get("content"))
            assignment=re.match(r"^\s*Message Type:\s*NEW_TASK\b[\s\S]{0,350}?\bPayload:\s*([\s\S]+)$",msg)
            if assignment:
                topics.delegated=True
                topics.user(assignment[1])
    if cursor:
        # Only the sanitized topic candidates and fork state survive this pass.
        cursor.context=(session,topics,initialized,parent,start,fork_stamp,replay)
    return {session:topics}


def _chats(source,path):
    found={}
    sid=""
    if source=="Gemini CLI" and path.suffix==".json":
        with path.open(encoding="utf-8") as f:
            doc=json.load(f)
        if not isinstance(doc,dict):
            return found
        sid=doc.get("sessionId")
        records=doc.get("messages") or []
        if sid:
            found[sid]=Topics()
            found[sid].title=_title(doc.get("summary") or doc.get("title"))
    else:
        records=_records(path)
    for r in records:
        if not isinstance(r,dict):
            continue
        kind=r.get("type")
        if source=="Claude Code":
            sid=r.get("sessionId") or path.stem
            if r.get("isSidechain") and r.get("agentId"):
                sid=f"{sid}/agent-{r['agentId']}"
            topic=found.setdefault(sid,Topics())
            if kind in ("custom-title","ai-title"):
                topic.title=_title(r.get("customTitle") or r.get("aiTitle")) or topic.title
            m=r.get("message") or {}
            if not isinstance(m,dict) or r.get("isMeta") or r.get("toolUseResult") is not None or r.get("isCompactSummary"):
                continue
            if kind=="user" and m.get("role","user")=="user":
                topic.user(m.get("content"))
            elif kind=="assistant" and m.get("role","assistant")=="assistant" and m.get("stop_reason")=="end_turn":
                topic.assistant(m.get("content"))
        elif source=="DeepSeek Harness":
            if kind=="session":
                sid=r.get("id")
                if sid:
                    found.setdefault(sid,Topics()).title=_title(r.get("title"))
            data=r.get("data")
            if not sid or not isinstance(data,dict):
                continue
            if kind=="user/message":
                found[sid].user(data.get("content"))
            elif kind=="assistant/message" and isinstance(data.get("message"),dict):
                found[sid].assistant(data["message"].get("content"))
        else:
            sid=r.get("sessionId") or sid
            if sid:
                topic=found.setdefault(sid,Topics())
                if kind=="user":
                    topic.user(r.get("content"))
                elif kind=="gemini":
                    topic.assistant(r.get("content"))
    return found


def read_summaries(source,path,*,cursor=None):
    """Return session ID -> (short label, 'summary'|'title') for one local input."""
    path=Path(path)
    if not path.is_file():
        return {}
    if source in ("Antigravity","Cursor"):
        from session_summary_extras import read_extras
        reader=(lambda p: _records(p,antigravity=True)) if source=="Antigravity" else _records
        return read_extras(source,path,Topics,_title,reader)
    if source=="Codex" and path.name=="session_index.jsonl":
        titles={}
        for r in _records(path):
            if isinstance(r.get("id"),str) and (label:=_title(r.get("thread_name"))):
                titles[r["id"]]=(label,"title")
        return titles
    if (source=="Codex" and re.fullmatch(r"state_\d+\.sqlite",path.name)) or (
            source in ("TRAE","TRAE CN") and path.suffix.lower() in (".db",".sqlite",".sqlite3")):
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.5)) as db:
            if source=="Codex":
                rows=db.execute("SELECT id,title FROM threads")
            else:
                cols={row[1] for row in db.execute("PRAGMA table_info(chat_session)")}
                if not {"session_id","title"}<=cols:
                    return {}
                rows=db.execute("SELECT session_id,title FROM chat_session")
            return {sid:(label,"title") for sid,title in rows if isinstance(sid,str) and (label:=_title(title))}
    if source=="Codex" and path.name.endswith((".jsonl",".jsonl.zst")):
        chats=_codex(path,cursor)
    elif source in ("Claude Code","DeepSeek Harness","Gemini CLI") and path.name.endswith((".json",".jsonl",".jsonl.zst",".jsonl.zstd")):
        chats=_chats(source,path)
    else:
        return {}
    return {sid:label for sid,topics in chats.items() if isinstance(sid,str) and (label:=topics.label())}
