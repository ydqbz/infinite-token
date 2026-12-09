import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from session_summaries import MAX_LINE, read_summaries


def record(kind, payload, ordinal=1):
    return {"type":kind,"ordinal":ordinal,"payload":payload}


def message(role,text,phase=None,ordinal=1):
    part="input_text" if role=="user" else "output_text"
    return record("response_item",{"type":"message","role":role,"phase":phase,"content":[{"type":part,"text":text}]},ordinal)


class SummaryReaders(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder=Path(temp.name)

    def log(self,rows,name="conversation.jsonl"):
        path=self.folder/name
        path.write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in rows),encoding="utf-8")
        return path

    def codex(self,*messages):
        path=self.log([record("session_meta",{"id":"chat"}),*messages])
        return read_summaries("Codex",path).get("chat")

    def test_result_can_condense_related_requests(self):
        label,kind=self.codex(message("user","我希望改善价格表的布局，左侧的模型列表现在太宽了"),
                              message("user","还有数据来源里的Logo要恢复"),
                              message("assistant","已修复价格表并恢复来源Logo。","final_answer"))
        self.assertEqual((label,kind),("已修复价格表并恢复来源Logo","summary"))

    def test_multiple_goals_preserved_without_inferring_completion(self):
        label,_=self.codex(message("user","请帮我设计教室座位表。"),
                           message("user","另请统计本周图书借阅。"),message("user","继续"))
        self.assertIn("教室座位表",label)
        self.assertIn("图书借阅",label)
        self.assertNotIn("已完成",label)

    def test_plan_only_and_unspecific_reminders(self):
        label,_=self.codex(message("user","别实施，先讨论怎么把整个发布流程自动化"),
                           message("assistant","已经更新发布流程的说明文档","final_answer"))
        self.assertEqual(label,"讨论怎么把整个发布流程自动化")
        self.assertIsNone(self.codex(message("user","好的，继续！"),message("user","你来操作不行吗")))

    def test_ignores_context_tool_reasoning_and_secrets(self):
        label,_=self.codex(message("user","# AGENTS.md instructions\n干扰文本"),
                           message("developer","系统秘密"),record("response_item",{"type":"reasoning","summary":"内部推理"}),
                           record("response_item",{"type":"function_call_output","output":"工具结果"}),
                           message("user","# Files mentioned by the user:\n- path\n## My request:\n验证登录失败原因 token='dummy-secret'。请检查失效提示。"),
                           message("assistant","已经更新了无关信息","commentary"))
        self.assertIn("登录",label)
        for item in ("dummy","AGENTS","干扰","系统秘密","内部推理","工具结果","无关"):
            self.assertNotIn(item,label)

    def test_authorization_header_masks_scheme_and_value(self):
        for scheme in ("Basic", "Bearer", "Token"):
            with self.subTest(scheme=scheme):
                label,_=self.codex(message("user",f"修复登录失败 Authorization: {scheme} demo-short-value"))
                self.assertIn("登录",label)
                self.assertNotIn("demo-short-value",label)

    def test_feasibility_question_survives_partial_result(self):
        label,_=self.codex(message("user","先评估图书清单导出的可行性，暂时别实现"),
                           message("assistant","已验证图书清单的样本数据","final_answer"))
        self.assertIn("可行性",label)

    def test_subagent_filters_replay_and_keeps_own_final(self):
        rows=[record("session_meta",{"id":"child","forked_from_id":"parent",
                                     "thread_source":"subagent","subagent_history_start_ordinal":12}),
              record("session_meta",{"id":"parent"},2),message("user","错误的父线程主题",ordinal=5),
              message("assistant","已验证客户端启动和离线运行。","final_answer",ordinal=14)]
        summary=read_summaries("Codex",self.log(rows))
        self.assertEqual(summary,{"child":("子任务：已验证客户端启动和离线运行","summary")})

    def test_screenshot_line_followed_by_request(self):
        big=message("user","优化成绩单布局")
        big["payload"]["content"].append({"type":"input_image","image_url":"x"*(MAX_LINE+5000)})
        label,_=self.codex(big,message("user","核对排名。"))
        self.assertIn("成绩单",label)
        self.assertIn("排名",label)

    def test_title_indexes_and_plain_trae(self):
        idx=self.log([{"id":"a","thread_name":"导出成绩单"},{"id":"b","thread_name":"继续"}],"session_index.jsonl")
        self.assertEqual(read_summaries("Codex",idx),{"a":("导出成绩单","title")})
        for file,source,table,identity in (("state_5.sqlite","Codex","threads","id"),
                                            ("database.db","TRAE CN","chat_session","session_id")):
            path=self.folder/file
            db=sqlite3.connect(path)
            with db:
                db.execute(f"CREATE TABLE {table}({identity},title)")
                db.execute(f"INSERT INTO {table} VALUES(?,?)",("a","导出成绩单"))
            db.close()
            self.assertEqual(read_summaries(source,path),{"a":("导出成绩单","title")})

    def test_partial_and_malformed_lines_preserve_usable_records(self):
        path=self.log([record("session_meta",{"id":"s"}),message("user","统计每周销量")])
        with path.open("ab") as f:
            f.write(b'{"type":"response_item","payload":{"type":"message",!}\n')
            latest=json.dumps(message("user","比较退货数量")).encode()
            f.write(latest[:-3])
        self.assertEqual(read_summaries("Codex",path)["s"],("统计每周销量","summary"))
        with path.open("ab") as f:
            f.write(latest[-3:]+b"\n")
        self.assertIn("退货数量",read_summaries("Codex",path)["s"][0])

    def test_claude_scopes_sides_and_skips_tool_results(self):
        rows=[dict(type="user",sessionId="p",message=dict(role="user",content="导出成绩单")),
              dict(type="user",sessionId="p",isSidechain=True,agentId="2",message=dict(role="user",content="测试密码输入")),
              dict(type="user",sessionId="p",toolUseResult="用量",message=dict(role="user",content="错误工具信息"))]
        labels=read_summaries("Claude Code",self.log(rows))
        self.assertEqual(labels,{"p":("导出成绩单","summary"),"p/agent-2":("测试密码输入","summary")})

    def test_harness_compressed_and_gemini(self):
        import zstandard
        path=self.log([{"type":"session","id":"h"},{"type":"user/message","data":{"content":[{"type":"text","text":"核对报销金额"}]}}])
        compressed=self.folder/"session.jsonl.zstd"
        compressed.write_bytes(zstandard.ZstdCompressor().compress(path.read_bytes()))
        self.assertEqual(read_summaries("DeepSeek Harness",compressed),{"h":("核对报销金额","summary")})
        gem=self.folder/"session-g.json"
        gem.write_text(json.dumps({"sessionId":"g","messages":[{"type":"user","content":[{"text":"优化搜索排序"}]}]}),encoding="utf-8")
        self.assertEqual(read_summaries("Gemini CLI",gem),{"g":("优化搜索排序","summary")})
