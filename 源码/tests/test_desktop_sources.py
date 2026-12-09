import datetime as dt
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import adapters
import extra_sources
import source_paths


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name)

    def test_same_csv_reached_from_two_roots_and_custom_only_retraction(self):
        from ledger import Ledger
        app=Ledger(self.base/'data')
        copy1=self.base/'exports'/'first.csv'
        copy2=self.base/'data'/'导入'/'second.csv'
        copy1.parent.mkdir();copy2.parent.mkdir(exist_ok=True)
        header="id,timestamp,tool,model,total\n"
        record="shared,2026-11-05T08:00:00Z,TRAE CN,test-model,{}\n"
        for p in [copy1,copy2]:p.write_text(header+record.format(120),encoding="utf8")
        extra_sources.set_roots(app.directory,'TRAE CN',[str(copy1.parent)])
        with patch("adapters.discover",return_value={}), patch('pathlib.Path.home',return_value=self.base), patch.dict(os.environ,{'APPDATA':str(self.base),'LOCALAPPDATA':str(self.base)}):
            for _ in range(2):
                app._scan()
                with app.db() as db:
                    self.assertEqual([(r[0],r[1]) for r in db.execute("SELECT source,tokens FROM events")],[("外部用量 · TRAE CN",120)])
            copy1.write_text(header+record.format(0),encoding='utf8')
            app._scan()
            with app.db() as db:self.assertEqual(db.execute("SELECT count(*) FROM events").fetchone()[0],0)

    def test_harness_usage_once_and_read_compressed_frames(self):
        import zstandard
        p=self.base/'session.v4.jsonl.zstd'
        header={"type":"session","version":4,"id":"session-x","cwd":"X:/folder"}
        usage={"inputTokens":80,"outputTokens":20,"cacheReadTokens":300,"cacheWriteTokens":0,"totalTokens":400}
        message={"type":"assistant/message","time":1735732800123,"seq":19,"data":{
            "message":{"id":"a-uuid","source":{"model":"deepseek-flash"}},
            "stream":[{"chunk":{"usage":usage}}],"usage":usage}}
        compressor=zstandard.ZstdCompressor()
        p.write_bytes(b"".join(compressor.compress((json.dumps(row)+'\n').encode()) for row in (header,message)))
        row,=extra_sources.parse_file('DeepSeek Harness',p)
        self.assertEqual((row['total'],row['cached'],row['input'],row['output']),(400,300,80,20))
        self.assertEqual((row['model'],row['project'],row['session']),('deepseek-flash','X:/folder','session-x'))
        self.assertTrue(row['complete'] and row['single_request'])
        self.assertEqual(row['ts'],'2025-01-01T12:00:00.123000+00:00')
        self.assertNotIn('stream',row)
        copy=self.base/'session.jsonl'
        copy.write_text('\n'.join(map(json.dumps,[header,message])),encoding='utf-8')
        second,=extra_sources.parse_file('DeepSeek Harness',copy)
        self.assertEqual(row['key'],second['key'])
        usage.update(totalTokens=450)
        copy.write_text('\n'.join(map(json.dumps,[header,message])),encoding='utf-8')
        mismatch,=extra_sources.parse_file('DeepSeek Harness',copy)
        self.assertEqual(mismatch['total'],450)
        self.assertFalse(mismatch['complete'])

    def test_trae_native_plain_export_and_unreadable(self):
        p=self.base/'database.db'
        c=sqlite3.connect(p)
        c.executescript("""create table chat_session(session_id text, project_id text);
         create table project(project_id text,absolute_path text);
         create table chat_turn(turn_id text,session_id text,created_at int,context text,deleted_at int);
         insert into chat_session values('s','p');insert into project values('p','D:/p');""")
        payload={'token_usage':{'prompt_tokens':120,'completion_tokens':20,'reasoning_tokens':11,
                                 'cache_read_input_tokens':100,'total_tokens':140},
                 'persist_user_message_context':{'model_info':{'config_name':'actual-model'}}}
        c.executemany('insert into chat_turn values(?,?,?,?,?)',[(k,'s',1735732800123,json.dumps(payload),deleted) for k,deleted in [('t',0),('t2',1)]])
        c.commit();c.close()
        row,=extra_sources.parse_file('TRAE CN',p)
        self.assertEqual((row['total'],row['input'],row['cached'],row['output'],row['model'],row['project']),(140,20,100,20,'actual-model','D:/p'))
        p.write_bytes(bytes(range(256)))
        with self.assertRaises(adapters.UnsupportedFormat):
            list(extra_sources.parse_file('TRAE CN',p))

    def test_gemini_session_metering(self):
        p=self.base/'session-a.json'
        rec={'type':'gemini','id':'m1','model':'gemini-test','timestamp':'2026-08-01T19:00:00Z',
             'tokens':{'input':100,'cached':70,'thoughts':8,'output':2,'total':110}}
        p.write_text(json.dumps({'sessionId':'s','projectHash':'project','messages':[rec]}),encoding='utf8')
        row,=extra_sources.parse_file('Gemini CLI',p)
        self.assertEqual((row['input'],row['cached'],row['output'],row['total']),(30,70,10,110))

    def test_custom_roots_merge_and_isolate(self):
        data=self.base/'data';data.mkdir()
        root=self.base/'custom'; root.mkdir()
        f=root/'usage.csv';f.write_text("id,timestamp,tool,model,total\na,2026-08-01T10:00:00Z,Tool,Model,10\n",encoding="utf8")
        self.assertEqual(source_paths.set_roots(data,'Tool',[str(root),str(root)]),{'Tool':[str(root)]})
        extra_sources.set_roots(data,'外部用量',[str(root)])
        with patch('pathlib.Path.home',return_value=self.base), patch.dict(os.environ,{'APPDATA':str(self.base),'LOCALAPPDATA':str(self.base)}):
            found=extra_sources.discover(data)
            self.assertEqual(found['Tool'],[f])
            row,=extra_sources.parse_file('Tool',f)
            self.assertEqual(row['total'],10)
            self.assertEqual(list(extra_sources.parse_file('TRAE CN',f)),[])
            extra_sources.set_roots(data,'Tool',[])
            self.assertNotIn('Tool',extra_sources.discover(data))
            self.assertEqual(extra_sources.read_roots(data)['外部用量'],[str(root)])
        with self.assertRaises(ValueError):extra_sources.set_roots(data,'Tool',['relative'])

