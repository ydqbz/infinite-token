"""Per-ledger Codex visibility is a presentation preference, not a data purge."""
import http.client
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from app import Handler
from preferences import Preferences


class QuotaPreferenceTests(unittest.TestCase):
    def test_weekly_visibility_is_boolean_and_survives_reopen(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.address = "127.0.0.1:" + str(server.server_port)
        server.url = "http://" + server.address
        server.preferences = Preferences(folder)
        server.preparing_install = threading.Event()
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True).start()
        self.addCleanup(server.shutdown)

        def request(payload=None):
            conn = http.client.HTTPConnection(*server.server_address, timeout=3)
            try:
                headers = {"Origin": server.url, "Content-Type": "application/json", "X-Infinite-Token": "1"}
                body = json.dumps(payload) if payload is not None else None
                conn.request("POST" if body else "GET", "/api/preferences", body, headers)
                response = conn.getresponse()
                return response.status, json.loads(response.read())
            finally:
                conn.close()

        self.assertEqual(request(), (200, {}))
        saved = {"themeAccent": "#212121", "codexWeeklyOnly": True}
        self.assertEqual(request(saved), (200, saved))
        server.preferences = Preferences(folder)
        self.assertEqual(request(), (200, saved))
        self.assertEqual(Preferences(folder / "other-ledger").get(), {})
        for bad in (0, 1, "true", None):
            self.assertEqual(request({"codexWeeklyOnly": bad})[0], 400)
        self.assertEqual(request(), (200, saved))
        self.assertEqual(request({"codexWeeklyOnly": False}), (200, dict(saved, codexWeeklyOnly=False)))
