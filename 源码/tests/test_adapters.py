from __future__ import annotations

import datetime as dt
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import adapters


STAMP = "2026-12-09T04:09:00Z"
LATER = "2026-12-09T04:10:00Z"


def token(input_count, output, cached=0, reasoning=0):
    return dict(input_tokens=input_count, cached_input_tokens=cached, output_tokens=output,
                reasoning_output_tokens=reasoning, total_tokens=input_count+output)


def usage(last=None, total=None, ts=STAMP):
    return dict(timestamp=ts, type="event_msg", payload=dict(type="token_count", info=dict(
        last_token_usage=last, total_token_usage=total)))


def context(model="gpt-5.5", turn="request"):
    return dict(type="turn_context",payload=dict(model=model,turn_id=turn,cwd="E:/工作"))


def message(input_count,output,session="chat"):
    return dict(timestamp=STAMP,type="assistant",uuid="local-row",sessionId=session,
                message=dict(id="response-123",model="claude-sonnet-4-6",usage=dict(
                    input_tokens=input_count,cache_creation_input_tokens=7,cache_read_input_tokens=10,
                    cache_creation=dict(ephemeral_5m_input_tokens=3,ephemeral_1h_input_tokens=2),
                    output_tokens=output)))


def pack_varint(n):
    out = bytearray()
    while n >= 128:
        out.append((n & 127) | 128)
        n >>= 7
    out.append(n)
    return bytes(out)


def field(tag,v):
    if isinstance(v,int):
        return pack_varint(tag*8)+pack_varint(v)
    return pack_varint(tag*8+2)+pack_varint(len(v))+v


class ParsingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def lines(self,name,records):
        p = self.root/name
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_bytes(b"".join(json.dumps(r,separators=(",",":")).encode()+b"\n" for r in records))
        return p

    def parse(self,source,path):
        return list(adapters.parse_file(source,path))

    def database(self,blob):
        p = self.root/"antigravity/conversations/chat.db"
        p.parent.mkdir(parents=True,exist_ok=True)
        conn=sqlite3.connect(p)
        with conn:
            conn.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data BLOB)")
            conn.execute("INSERT INTO gen_metadata VALUES (1,?)",(blob,))
        conn.close()
        return p

    def test_codex_cumulative_repeats_model_switch_and_inclusive_fields(self):
        a, b = token(100,20,70,6), token(124,34,80,10)
        p=self.lines("old.jsonl",[context(),usage(a,a),usage(a,a,LATER),
                    context("other","new"),usage(None,b,LATER)])
        rows=self.parse("Codex",p)
        self.assertEqual([(r["input"],r["cached"],r["output"],r["total"]) for r in rows],
                         [(30,70,20,120),(14,10,14,38)])
        self.assertEqual([r["model"] for r in rows],["gpt-5.5","other"])
        self.assertFalse(rows[1]["single_request"])

    def test_partial_total_is_retained_without_pricing(self):
        p=self.lines("partial.jsonl",[usage({"total_tokens":75})])
        row=self.parse("Codex",p)[0]
        self.assertEqual(row["total"],75)
        self.assertFalse(row["complete"])

    def test_copied_and_forked_records_keep_identity(self):
        u=usage(token(50,10),token(50,10))
        def log(sid,parent=None):
            return [dict(type="session_meta",payload=dict(id=sid,forked_from_id=parent,timestamp=LATER)),
                    context(turn=""),u]
        a=self.parse("Codex",self.lines("a.jsonl",log("a")))[0]
        b=self.parse("Codex",self.lines("b.jsonl",log("b","a")))[0]
        self.assertEqual((a["key"],a["session"]),(b["key"],b["session"]))
        copy=self.parse("Codex",self.lines("archive.jsonl",log("a")))[0]
        self.assertEqual(a["key"],copy["key"])

    def test_compressed_archive(self):
        try:
            import zstandard
        except ImportError:
            self.skipTest("optional Zstandard decoder unavailable")
        p=self.lines("r.jsonl",[dict(type="session_meta",payload=dict(id="archive-test")),
                                context(),usage(token(10,10))])
        archive=self.root/"archive.jsonl.zst"
        archive.write_bytes(zstandard.ZstdCompressor().compress(p.read_bytes()))
        self.assertEqual(self.parse("Codex",p),self.parse("Codex",archive))

    def test_claude_shared_message_across_parent_subagent(self):
        log=self.lines("main.jsonl",[message(20,1),message(20,5)])
        duplicate=self.lines("subagents/x.jsonl",[message(20,5,"sub")])
        rows=self.parse("Claude Code",log)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["key"],self.parse("Claude Code",duplicate)[0]["key"])
        self.assertEqual([rows[0][k] for k in ("input","cached","write5","write1h","unknown_write","output","total")],
                         [20,10,3,2,2,5,42])

    def test_antigravity_reads_verified_generation(self):
        counts=field(1,1500)+field(2,123)+field(3,20)+field(5,30)+field(9,15)+field(10,5)
        epoch=int(dt.datetime.fromisoformat(STAMP.replace("Z","+00:00")).timestamp())
        chat=field(4,counts)+field(9,field(4,field(1,epoch)))+field(19,b"gemini-example")
        p=self.database(field(1,chat))
        r=self.parse("Antigravity",p)[0]
        self.assertEqual((r["model"],r["input"],r["output"],r["total"]),("gemini-example",123,20,173))

    def test_model_enum_alone_is_unmeasured_and_transcript_can_recover(self):
        p=self.database(field(1,field(4,field(1,1526))))
        with self.assertRaises(adapters.NoMeasuredUsage):
            self.parse("Antigravity",p)
        f=self.lines("antigravity/brain/chat/.system_generated/logs/transcript_full.jsonl",[
            dict(type="PLANNER_RESPONSE",created_at=STAMP,step_index=3,input_tokens=11,output_tokens=4,cache_read_tokens=8)])
        self.assertIn(f,adapters.related_files("Antigravity",p))
        row=self.parse("Antigravity",p)[0]
        self.assertEqual((row["session"],row["total"]),("chat",23))

    def native(self, response, counts, ts=STAMP, thread="child", turn="request"):
        return dict(type="token_usage_record",timestamp=ts,payload=dict(
            thread_id=thread,turn_id=turn,response_id=response,model="measured-model",usage=counts))

    def test_codex_prefers_native_in_mixed_log_and_finds_unpaired_call(self):
        a,b,c=token(20,3),token(40,5),token(9,3)
        path=self.lines("mixed.jsonl",[
            dict(type="session_meta",payload=dict(id="child")),context("context-label"),
            self.native("a",a),usage(a,a),self.native("b",b,LATER),
            usage(c,token(69,11),LATER)])
        rows=self.parse("Codex",path)
        self.assertEqual(sorted((x["total"],x["model"]) for x in rows),
                         [(12,"context-label"),(23,"measured-model"),(45,"measured-model")])

    def test_different_calls_with_same_counts_are_not_deduped(self):
        data=token(42,7)
        path=self.lines("two.jsonl",[dict(type="session_meta",payload=dict(id="child")),
                        context(),self.native("a",data),self.native("b",data,LATER),
                        usage(data,token(84,14),LATER)])
        rows=self.parse("Codex",path)
        self.assertEqual(len(rows),2)
        self.assertEqual(sum(row["total"] for row in rows),98)

    def test_summary_can_precede_measured_response_and_record_can_repeat(self):
        data=token(20,3)
        p=self.lines("child.jsonl",[context(),usage(data,data),self.native("response",data,LATER),
                                  self.native("response",data,LATER)])
        rows=self.parse("Codex",p)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["model"],"measured-model")

    def test_partial_file_does_not_duplicate_old_cumulative_after_native(self):
        data=token(20,5)
        path=self.lines("child.jsonl",[context(),self.native("only",data),
                                usage(total=token(990,500),ts=LATER)])
        self.assertEqual([r["total"] for r in self.parse("Codex",path)],[25])

    def test_partial_file_keeps_measured_and_proven_residual(self):
        path=self.lines("child.jsonl",[context(),usage(total=token(30,5)),
                            self.native("second",token(20,3)),usage(total=token(64,10),ts=LATER)])
        rows=self.parse("Codex",path)
        self.assertEqual(sorted(r["total"] for r in rows),[16,23,35])

    def test_mismatched_last_does_not_add_charge_to_explained_interval(self):
        p=self.lines("child.jsonl",[context(),usage(total=token(10,2)),
                    self.native("a",token(25,3)),usage(token(999,10),token(35,5),LATER)])
        self.assertEqual(sorted(e["total"] for e in self.parse("Codex",p)),[12,28])

    def test_codex_counter_reset_starts_new_epoch(self):
        p=self.lines("reset.jsonl",[context(),usage(total=token(100,20)),
                    usage(total=token(15,3),ts=LATER)])
        rows=self.parse("Codex",p)
        self.assertEqual([r["total"] for r in rows],[120,18])

    def test_partial_counter_regression_is_unpriced(self):
        p=self.lines("regression.jsonl",[context(),usage(total=token(10,2,8)),
                    usage(total=token(20,3,2),ts=LATER)])
        rows=self.parse("Codex",p)
        self.assertEqual((rows[-1]["total"],rows[-1]["complete"]),(11,False))

    def test_embedded_parent_header_does_not_replace_child(self):
        meta=dict(type="session_meta",payload=dict(id="child",forked_from_id="parent",
                    timestamp=STAMP,subagent_history_start_ordinal=20))
        foreign=dict(type="session_meta",payload=dict(id="parent",cwd="parent"))
        replay=dict(usage(token(100,10),token(100,10)),ordinal=5)
        actual=dict(usage(token(20,3),token(120,13),LATER),ordinal=26)
        path=self.lines("fork.jsonl",[meta,foreign,replay,
                    dict(context(),ordinal=21),actual])
        rows=self.parse("Codex",path)
        self.assertEqual([(r["total"],r["project"],r["session"]) for r in rows],
                         [(23,"E:/工作","child")])

    def test_legacy_subagent_ordinal_is_not_evidence_of_replay(self):
        meta=dict(type="session_meta", payload=dict(id="child", parent_thread_id="parent",
                  subagent_history_start_ordinal=80))
        path=self.lines("legacy-agent.jsonl",[meta,dict(context(),ordinal=5),
                        dict(usage(token(5,2),token(5,2)),ordinal=11)])
        self.assertEqual(self.parse("Codex",path)[0]["total"],7)

    def test_claude_partial_rows_do_not_discard_other_responses(self):
        rows=[message(100,25),message(1,1),message(1,1)]
        rows[1]["message"].update(id="partial",usage=dict(output_tokens=3,total_tokens=25))
        rows[2]["message"].update(id="known-only",usage=dict(input_tokens=9))
        a,b,c=self.parse("Claude Code",self.lines("claude.jsonl",rows))
        self.assertTrue(a["complete"])
        self.assertEqual((b["total"],b["complete"],b["input"]),(25,False,None))
        self.assertEqual((c["total"],c["complete"],c["total_is_lower_bound"]),(9,False,True))

    def test_claude_subagent_has_own_session_identity(self):
        r=dict(message(3,4),isSidechain=True,agentId="example")
        out=self.parse("Claude Code",self.lines("agent-example.jsonl",[r]))[0]
        self.assertEqual((out["session"],out["parent_session"]),("chat/agent-example","chat"))

    def test_transcript_filter_and_repeat_keep_richest_response(self):
        base=dict(type="PLANNER_RESPONSE",model_id="concrete-model",created_at=STAMP,
                  input_tokens=10,output_tokens=2,response_id="answer",step_index=6)
        path=self.lines("antigravity/brain/chat/.system_generated/logs/transcript_full.jsonl",
                    [dict(base,type="USER_INPUT",response_id="fake"),base,
                     dict(base,created_at=LATER,output_tokens=8)])
        rows=self.parse("Antigravity",path)
        self.assertEqual([(r["model"],r["total"]) for r in rows],[("concrete-model",18)])

    def test_transcript_pair_fallback_without_database(self):
        full=self.lines("antigravity/brain/chat/.system_generated/logs/transcript_full.jsonl",
                        [dict(type="USER_INPUT")])
        other=self.lines("antigravity/brain/chat/.system_generated/logs/transcript.jsonl",
                         [dict(type="PLANNER_RESPONSE",step_index=0,created_at=STAMP,
                               input_tokens=9,output_tokens=1)])
        self.assertIn(other,adapters.related_files("Antigravity",full))
        self.assertEqual(self.parse("Antigravity",full)[0]["total"],10)

    def test_db_and_transcript_share_response_id_and_merge_distinct_ids(self):
        counts=field(2,10)+field(3,2)+field(11,b"a")
        epoch=int(dt.datetime.fromisoformat(STAMP.replace("Z","+00:00")).timestamp())
        db=self.database(field(1,field(4,counts)+field(9,field(4,field(1,epoch)))))
        r=dict(type="PLANNER_RESPONSE",step_index=1,created_at=STAMP,input_tokens=10,output_tokens=2)
        self.lines("antigravity/brain/chat/.system_generated/logs/transcript_full.jsonl",
                   [dict(r,response_id="a"),dict(r,response_id="b"),dict(r,step_index=3)])
        rows=self.parse("Antigravity",db)
        self.assertEqual(len(rows),2)
        self.assertEqual(sum(r["total"] for r in rows),24)

    def test_invalid_usage_line_rolls_back_file(self):
        p=self.lines("bad.jsonl",[])
        p.write_bytes(b'{"type":"event_msg",bad}\n')
        with self.assertRaises(adapters.UnsupportedFormat):
            self.parse("Codex",p)


if __name__ == "__main__":
    unittest.main()

