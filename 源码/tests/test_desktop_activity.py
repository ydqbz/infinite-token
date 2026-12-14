"""Only synthetic data, including all identifiers and filenames."""
import datetime as dt
import http.client
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

import app
from desktop_activity import activity
from ledger import Ledger, ZONE, usage_day


DAY = dt.date(2026, 1, 2)
PRIVATE = "NOT-FOR-DESKTOP"


class DesktopActivityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = Ledger(tmp.name)
        self.sequence = 0

    def event(self, stamp, tokens, cost=None, session="a", model="alpha", source="Codex"):
        self.sequence += 1
        day = usage_day(stamp) if stamp is not None else DAY.isoformat()
        payload = json.dumps({"ts":stamp, "project":PRIVATE, "summary":PRIVATE, "prompt":PRIVATE})
        with self.ledger.db() as db:
            db.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (source,PRIVATE+str(self.sequence),day,model,r"C:\mock\\"+PRIVATE,
                        PRIVATE+session,tokens,PRIVATE,cost,payload))

    def test_empty_and_unpriced_are_not_charged(self):
        empty = activity(self.ledger,"Codex",today=DAY)
        self.assertEqual(empty["week"],[0]*7)
        self.assertEqual(empty["recent"],[])
        self.assertEqual(empty["today"]["tokens"],0)
        self.event(None, 119)
        result = activity(self.ledger,"Codex",today=DAY)
        self.assertEqual(result["recent"],[dict(model="alpha",tokens=119,time="—")])
        self.assertEqual(result["today"]["pricedTokens"],0)
        self.assertEqual(result["today"]["cost"],0)

    def test_seven_days_china_time_and_one_tool_only(self):
        # Beijing Dec 27 to Jan 2, inclusive. Reuse session IDs across dates
        # and tools to catch joins which would disclose unrelated activity.
        self.event("2025-12-26T15:59:59Z", 901, 2)
        self.event("2025-12-26T16:00:00Z", 50, 2)
        self.event("2025-12-31T23:59:59+08:00", 80)
        self.event("2026-01-01T15:59:59Z", 20)
        self.event("2026-01-01T16:00:00Z", 30, .45)
        self.event("2026-01-02T17:00:00+09:00", 40, 0)
        self.event("2026-01-03T05:59:59+14:00", 60)
        self.event("2026-01-02T12:30:00Z", 900, 5, source="Antigravity", model="gemini")
        self.event("2026-01-02T16:00:00Z", 902, 4)
        result = activity(self.ledger,"Codex",today=DAY)
        self.assertEqual(result["week"], [50,0,0,0,80,20,130])
        self.assertEqual(result["recent"], [dict(model="alpha",tokens=130,time="23:59")])
        self.assertEqual(result["today"]["pricedTokens"],70)
        self.assertEqual(result["today"]["tokens"],130)
        self.assertAlmostEqual(result["today"]["cost"],.45)
        other = activity(self.ledger,"Antigravity",today=DAY)
        self.assertEqual(other["week"],[0]*6+[900])
        self.assertEqual(other["recent"],[dict(model="gemini",tokens=900,time="20:30")])
        self.assertEqual(other["today"]["cost"],5)

    def test_three_most_recent_sessions_instant_before_display_rounding(self):
        self.event("2026-01-02T00:00:19Z", 20, session="one", model="first")
        self.event("2026-01-02T08:00:11+08:00", 50, session="two", model="second")
        self.event("2026-01-02T07:57:00+08:00", 5, session="three", model="old")
        self.event("2026-01-01T23:59:59Z", 6, session="three", model="new")
        self.event("2026-01-02T07:59:18+08:00", 999, session="four", model="not-shown")
        result = activity(self.ledger,"Codex",today=DAY)
        self.assertEqual(result["recent"],[
            dict(model="first",tokens=20,time="08:00"),
            dict(model="second",tokens=50,time="08:00"),
            dict(model="2个模型",tokens=11,time="07:59")])
        self.assertEqual(result["today"]["tokens"],1080)
        self.assertNotIn(PRIVATE, json.dumps(result))
        self.assertNotIn("not-shown", json.dumps(result))

    def test_minimized_tray_has_global_totals_but_strip_stays_per_tool(self):
        self.event("2026-01-02T01:00:00Z", 37, .25)
        self.event("2026-01-02T02:00:00Z", 43, None, source="Antigravity")
        self.event("2025-10-03T02:00:00Z", 501, 8)
        result = activity(self.ledger, "Codex", today=DAY, include_totals=True)
        self.assertEqual(result.pop("todayTotals"),dict(tokens=80,pricedTokens=37,cost=.25))
        self.assertEqual(result, activity(self.ledger, "Codex", today=DAY))
        self.assertEqual(result["today"]["tokens"],37)

    def test_peer_is_a_separate_daily_total_without_history_or_private_fields(self):
        self.event("2026-01-02T01:00:00Z", 37, .25)
        self.event("2026-01-02T02:00:00Z", 43, None, source="Antigravity")
        self.event("2026-01-02T03:00:00Z", 50, .75, source="Antigravity", model=PRIVATE)
        self.event("2026-01-01T04:00:00Z", 501, 8, source="Antigravity")
        result = activity(self.ledger, "Codex", peer="Antigravity", today=DAY, include_totals=True)
        self.assertEqual(result["peerToday"], dict(tokens=93,pricedTokens=50,cost=.75))
        self.assertEqual(result["todayTotals"], dict(tokens=130,pricedTokens=87,cost=1))
        self.assertEqual(result["week"][-1], 37)
        self.assertNotIn(PRIVATE,json.dumps(result))
        empty = activity(self.ledger, "Codex", peer="Claude Code", today=DAY)
        self.assertEqual(empty["peerToday"], dict(tokens=0,pricedTokens=0,cost=0))

    def test_numeric_timestamp_and_midnight(self):
        latest = dt.datetime(2026,1,2,23,59,59,tzinfo=ZONE).timestamp()
        self.event(latest, 10, session="one")
        self.event(latest-61.5, 20, session="two")
        self.event("2026-01-02T15:59:59.999999Z", 5,session="three")
        rows = activity(self.ledger,"Codex",today=DAY)["recent"]
        self.assertEqual([(r["time"], r["tokens"]) for r in rows],
                         [("23:59",5),("23:59",10),("23:58",20)])

    def test_mislabeled_private_identifiers_not_forwarded(self):
        for i,model in enumerate((r"C:\mock\\"+PRIVATE,PRIVATE+"@example.org",PRIVATE+"\nline")):
            self.event("2026-01-02T02:12:00Z",10,session=str(i),model=model)
        result = activity(self.ledger,"Codex",today=DAY)
        self.assertNotIn(PRIVATE,json.dumps(result))
        self.assertEqual(result["today"]["tokens"],30)
        self.assertEqual(len(result["recent"]),3)

    def test_local_api_ignores_main_window_history_and_redacts(self):
        today = dt.datetime.now(ZONE).date()
        self.event(today.isoformat()+"T12:09:56+08:00",42,source="Claude Code")
        self.event(today.isoformat()+"T13:00:00+08:00",80)
        self.event("2020-01-01T12:00:00Z",123,source="Claude Code")
        server = ThreadingHTTPServer(("127.0.0.1",0),app.Handler)
        server.address = "127.0.0.1:"+str(server.server_port)
        server.ledger = self.ledger
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever,kwargs={"poll_interval":.02},daemon=True).start()
        self.addCleanup(server.shutdown)

        def request(query, host=server.address):
            conn = http.client.HTTPConnection(*server.server_address,timeout=3)
            try:
                conn.request("GET","/api/desktop-activity?"+query, headers={"Host":host})
                response = conn.getresponse()
                self.assertEqual(response.getheader("Cache-Control"),"no-store")
                return response.status, json.loads(response.read())
            finally:
                conn.close()

        status, result = request("date=2020-01-01&source=Claude%20Code")
        self.assertEqual(status,200)
        self.assertEqual(set(result),{"source","today","week","recent"})
        self.assertEqual(result["source"],"Claude Code")
        self.assertEqual(result["week"],[0]*6+[42])
        self.assertEqual(result["recent"],[dict(model="alpha",time="12:09",tokens=42)])
        self.assertNotIn(PRIVATE,json.dumps(result))
        self.assertEqual(request("source=Codex","not-the-app.invalid")[0],403)
        self.assertEqual(request("source=Codex&peer=Claude%20Code")[1]["peerToday"]["tokens"],42)
        self.assertEqual(request("source=Codex&peer="+"x"*65)[0],400)
        for source in ("","%20%20","a"*65):
            self.assertEqual(request("source="+source)[0],400)
