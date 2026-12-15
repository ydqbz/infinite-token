"""Fixed-clock checks for startup, rollover and price retries without vendor traffic."""
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import http.client
import json
import threading
import unittest
from unittest.mock import MagicMock, patch

import app


class DailyPricesTests(unittest.TestCase):
    def setUp(self):
        self.now = dt.datetime(2026, 12, 14, 23, 59, 59, tzinfo=app.ZONE)

        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz):
                return self.now.astimezone(tz)

        self.enterContext(patch.object(app.dt, "datetime", Clock))
        self.ledger = MagicMock()
        self.ledger.new_model_check = threading.Event()
        self.ledger.price_status.return_value = dict(state="bundled")
        self.schedule = app.PriceSchedule(self.ledger, True)

        def start():
            self.ledger.new_model_check.clear()
            self.ledger.price_status.return_value = dict(state="refreshing", refreshing=True)
            return self.ledger.price_status()

        self.ledger.refresh_prices.side_effect = start

    def finish(self, state="ok", started=None):
        self.ledger.price_status.return_value = dict(state=state, attempted=(started or self.now).isoformat())

    def test_concurrent_open_and_restore_coalesce_and_same_day_relaunch_uses_cache(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _: self.schedule.check(), range(10)))
        self.ledger.refresh_prices.assert_called_once()
        self.finish()
        app.PriceSchedule(self.ledger, True).check()
        self.ledger.refresh_prices.assert_called_once()
        self.now += dt.timedelta(seconds=1)
        app.PriceSchedule(self.ledger, True).check()
        self.assertEqual(self.ledger.refresh_prices.call_count, 2)

    def test_first_maintenance_tick_after_midnight_or_sleep_checks_once(self):
        self.finish()
        self.schedule.check()
        server = MagicMock()
        server.prices = self.schedule
        server.preparing_install.is_set.return_value = False
        server.desktop.exit_requested.return_value = False
        server.preferences.scan_seconds.return_value = 180
        for elapsed in (1, 3 * 86400 + 60):
            self.now += dt.timedelta(seconds=elapsed)
            server.stopping.wait.side_effect = [False, False, True]
            app.maintain(server, True, True)
            self.ledger.refresh_prices.assert_called_once()
            self.ledger.refresh_prices.reset_mock()
            self.finish()

    def test_yesterdays_inflight_check_does_not_consume_today(self):
        started = self.now
        self.schedule.check(manual=True)
        self.now += dt.timedelta(seconds=4)
        self.schedule.check()
        self.ledger.refresh_prices.assert_called_once()
        self.finish("partial", started)
        self.schedule.check()
        self.assertEqual(self.ledger.refresh_prices.call_count, 2)
        self.finish("failed")
        self.assertEqual(self.schedule.describe(self.ledger.price_status())["nextCheck"], "2026-12-15T00:02:03+08:00")

    def test_retry_deadline_progresses_is_capped_by_midnight_and_resets_after_success(self):
        self.now += dt.timedelta(seconds=1)
        self.schedule.check()
        for i, seconds in enumerate((120, 300, 900, 1800, 3600, 3600)):
            self.finish("partial" if i % 2 else "failed")
            status = self.schedule.describe(self.ledger.price_status())
            self.assertTrue(status["autoRefresh"])
            self.assertEqual(status["nextCheck"], (self.now + dt.timedelta(seconds=seconds)).isoformat())
            self.now += dt.timedelta(seconds=seconds-1)
            self.schedule.check()
            self.assertEqual(self.ledger.refresh_prices.call_count, i+1)
            self.now += dt.timedelta(seconds=1)
            self.schedule.check()
            self.assertEqual(self.ledger.refresh_prices.call_count, i+2)
        self.now = self.now.replace(hour=23, minute=59, second=59)
        self.finish("partial")
        self.assertEqual(self.schedule.describe(self.ledger.price_status())["nextCheck"], "2026-12-16T00:00:00+08:00")
        self.finish()
        self.schedule.check()
        self.assertEqual(self.schedule.failures, 0)

    def test_disabled_auto_still_allows_explicit_refresh(self):
        schedule = app.PriceSchedule(self.ledger, False)
        self.ledger.new_model_check.set()
        schedule.check()
        self.ledger.refresh_prices.assert_not_called()
        self.assertNotIn("nextCheck", schedule.describe(self.ledger.price_status()))
        schedule.check(manual=True)
        self.ledger.refresh_prices.assert_called_once()

    def test_tray_restore_api_and_dashboard_share_the_same_check(self):
        server = self.enterContext(app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler))
        server.address = "127.0.0.1:" + str(server.server_port)
        server.url = "http://" + server.address
        server.ledger = self.ledger
        server.prices = self.schedule
        server.instance = "test"
        server.preparing_install = threading.Event()
        server.desktop = MagicMock()
        self.ledger.data.side_effect = lambda *args, **kwargs: dict(priceStatus=self.ledger.price_status())
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True).start()
        self.addCleanup(server.shutdown)

        def request(method, path):
            conn = http.client.HTTPConnection(*server.server_address, timeout=3)
            try:
                conn.request(method, path, headers={"X-Infinite-Token":"1", "X-App-Instance":"test"})
                response = conn.getresponse()
                self.assertIn(response.status, (200, 202))
                return json.loads(response.read())
            finally:
                conn.close()

        self.finish()
        self.now += dt.timedelta(seconds=1)
        self.assertTrue(request("POST", "/api/window")["ok"])
        self.assertTrue(request("POST", "/api/prices/refresh")["refreshing"])
        self.assertTrue(request("GET", "/api/data")["priceStatus"]["refreshing"])
        self.ledger.refresh_prices.assert_called_once()
        server.desktop.show.assert_called_once()
        self.finish("partial")
        status = request("GET", "/api/prices/status")
        self.assertEqual(status["nextCheck"], "2026-12-15T00:02:00+08:00")
        self.assertEqual(request("GET", "/api/data")["priceStatus"], status)
