import datetime as dt
import http.client
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import antigravity_quota as ag
from app import Handler
from insights import Insights
from ledger import Ledger, ZONE


def document(*buckets):
    return json.dumps({"status":"SUCCESS", "response":"do not retain",
                       "command":{"name":"usage","data":{"groups":[
                           {"name":"Gemini Models","buckets":buckets}]}}}).encode()


class AntigravityQuotaTests(unittest.TestCase):
    now = 1790000000
    sample = {"window":"weekly", "remaining_fraction":.87919, "reset_time":"2026-09-26T22:16:37Z"}

    def test_structured_usage_and_zero(self):
        rows = ag.parse_snapshot(document(self.sample, dict(self.sample,window="5h",remaining_fraction=0)), self.now)
        self.assertEqual([(r["window"], r["remaining"]) for r in rows],
                         [("Gemini · 7天额度",87.919), ("Gemini · 5小时额度",0)])
        self.assertNotIn("do not retain", str(rows))
        self.assertEqual(rows[0]["origin"], "agy")
        self.assertEqual(rows[0]["observedAt"], self.now)

    def test_reject_unreliable_rows(self):
        sample = self.sample
        for bad in [dict(sample, remaining_fraction=f) for f in [-1, True, 1.2, "9", None, float("nan")]] + [
            dict(sample,reset_time="2026-09-26T12:33:00"), dict(sample,reset_time="2025-09-26T22:16:37Z"),
            dict(sample,window="other"), {"remaining_fraction":0}, [], 1]:
            self.assertFalse(ag.parse_snapshot(document(bad), self.now))
        valid = document(sample)
        for raw in (valid.replace(b"SUCCESS", b"ERROR"), valid.replace(b"usage",b"chat"),
                    b"", b"[]", b"{}" + b" "*600000, document(sample,dict(sample,remaining_fraction=.2))):
            self.assertFalse(ag.parse_snapshot(raw, self.now))

    def test_version_and_signature_checked_before_query(self):
        exe = Path(__file__)
        def command(code=0, output=b""):
            return subprocess.CompletedProcess([], code, output)
        with patch.object(ag,"_powershell",return_value=Path("system/powershell.exe")):
            with patch("subprocess.run",return_value=command(1)) as run:
                with self.assertRaisesRegex(ValueError,"签名"):
                    ag._query(exe)
                self.assertEqual(run.call_count,1)
            with patch("subprocess.run",side_effect=[command(),command(0,b"v1.5.21")]) as run:
                with self.assertRaisesRegex(ValueError,"升级"):
                    ag._query(exe)
                self.assertEqual(run.call_count,2)
            with patch("subprocess.run",side_effect=[command(),command(0,b"v1.5.22"),command(0,b"ok")]) as run:
                self.assertEqual(ag._query(exe),b"ok")
                self.assertEqual(run.call_args[0][0],[exe,"usage","--json"])

    def test_no_cli_call_on_get_or_refresh_and_do_not_infer_balance(self):
        with tempfile.TemporaryDirectory() as root, patch.object(ag,"query") as query:
            ledger = Ledger(Path(root))
            app = Insights(ledger,None)
            app._paths = lambda: {}
            day = dt.datetime.now(ZONE).date().isoformat()
            with ledger.db() as db:
                for i,(source,cost) in enumerate((("Antigravity",.2),("Antigravity",None),("Codex",.1))):
                    db.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?)",
                               (source,str(i),day,"a","p","s",60,"c",cost,"{}"))
            with patch.object(ag,"cli_path",return_value=None):
                result = app.quotas(force=True)
                self.assertFalse(result["antigravity"]["cli"])
                self.assertEqual(result["antigravity"]["today"],
                                 dict(tokens=120,pricedTokens=60,cost=.2,day=day))
                self.assertFalse(result["windows"])
            query.assert_not_called()
            query.return_value = ag.parse_snapshot(document(self.sample), self.now)
            args = {"action":"antigravity-cli"}
            result = app.save_quota(args)
            self.assertEqual(result["windows"],query.return_value)
            self.assertEqual(app.quotas(force=True)["windows"],query.return_value)
            with self.assertRaisesRegex(ValueError,"间隔"):
                app.save_quota(args)
            query.assert_called_once_with()
            app._ag_last = time.monotonic()-30
            query.side_effect = ValueError("failed")
            with self.assertRaisesRegex(ValueError,"failed"):
                app.save_quota(args)
            self.assertEqual(app.quotas()["windows"],query.return_value)
            self.assertFalse(Insights(ledger,None)._observed)
            self.assertFalse(app.manual.exists())


class ImageQuotaApiTests(unittest.TestCase):
    # Local Windows OCR output. The test has no dependency on the original image.
    sample = "Gemini模型\n每周限额\n96%剩余O\n6天18小时后置\n5小时限额\n100%剩余O"

    def open_server(self, folder):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.address = "127.0.0.1:" + str(server.server_port)
        server.url = "http://" + server.address
        server.preparing_install = threading.Event()
        server.insights = Insights(Ledger(folder), None)
        server.insights._paths = lambda: {}
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True).start()
        return server

    def request(self, server, path, payload=None, origin=None):
        conn = http.client.HTTPConnection(*server.server_address, timeout=3)
        try:
            headers = {"Origin": origin or server.url, "Content-Type": "application/json", "X-Infinite-Token": "1"}
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
            # A rejected origin gets its 403 before any request body is read.
            # Don't race that early close with a second send on Windows (10053).
            if origin and origin != server.url and body:
                headers["Content-Length"] = str(len(body))
                headers["Expect"] = "100-continue"
                conn.request("POST", "/api/quotas" + path, headers=headers)
            else:
                conn.request("POST" if body else "GET", "/api/quotas" + path, body, headers)
            response = conn.getresponse()
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            data = json.loads(response.read())
            self.assertNotIn("PRIVATE", str(data))
            return response.status, data
        finally:
            conn.close()

    def test_preview_import_and_full_restart(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(ag, "query") as query:
            folder = Path(tmp)
            stamp = int(time.time()) - 60
            body = {"text": "PRIVATE plan and account\n" + self.sample, "observedAt": stamp, "extra": "PRIVATE"}
            with self.open_server(folder) as server:
                try:
                    cache = server.insights._ag_cache
                    for route in ("/image/preview", "/image"):
                        self.assertEqual(self.request(server, route, body, "https://other.invalid")[0], 403)
                        for bad in ({"text": "PRIVATE"}, {"observedAt": stamp + 600},
                                    {"observedAt": stamp - 8 * 86400}, {"observedAt": False}):
                            self.assertEqual(self.request(server, route, {**body, **bad})[0], 400)
                    status, preview = self.request(server, "/image/preview", body)
                    self.assertEqual(status, 200)
                    self.assertFalse(cache.exists())
                    self.assertEqual(self.request(server, "")[1]["windows"], [])
                    weekly, short = preview["rows"]
                    self.assertEqual([weekly["remaining"], short["remaining"]], [96, 100])
                    self.assertEqual(weekly["resetAt"], stamp + (6 * 24 + 18) * 3600)
                    self.assertTrue(weekly["resetEstimated"])
                    self.assertIsNone(short["resetAt"])
                    status, saved = self.request(server, "/image", body)
                    self.assertEqual(status, 200)
                    self.assertEqual(saved["windows"], preview["rows"])
                    self.assertEqual(json.loads(cache.read_text("utf-8")), {
                        "observedAt": stamp, "origin": "ag-image",
                        "Gemini · 7天额度": [96, weekly["resetAt"]], "Gemini · 5小时额度": [100, None]})
                    self.assertFalse(server.insights.manual.exists())
                    self.assertEqual(self.request(server, "/image", {**body, "text": "PRIVATE"})[0], 400)
                finally:
                    server.shutdown()
            with self.open_server(folder) as server:
                try:
                    status, restored = self.request(server, "?refresh=1")
                    self.assertEqual(status, 200)
                    self.assertEqual(restored["windows"], preview["rows"])
                    self.assertEqual(restored["antigravity"]["app"], {"state":"cached", "observedAt":stamp})
                finally:
                    server.shutdown()
            query.assert_not_called()
