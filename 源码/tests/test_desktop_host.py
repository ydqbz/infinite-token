from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import app
import desktop_host
from desktop_host import DesktopHost


class DesktopHostTests(unittest.TestCase):
    def setUp(self):
        self.url = "http://127.0.0.1:12345"
        self.host = DesktopHost(self.url, ".", "C:/App/Infinite Token.exe")
        self.enterContext(patch.object(desktop_host, "HOST", Path(sys.executable)))
        self.launch = self.enterContext(patch("desktop_host.subprocess.Popen"))
        self.browser = self.enterContext(patch("desktop_host.open_browser"))
        self.launch.return_value.poll.return_value = None
        self.addCleanup(self.host.close)

    def test_tray_duplicate_and_concurrent_restores_only_start_one_process(self):
        with patch.object(desktop_host, "_winapi") as win:
            self.host.show(tray=True)
            self.host.show(tray=True)
            win.SetEvent.assert_not_called()
            with ThreadPoolExecutor(4) as pool:
                list(pool.map(lambda _: self.host.show(), range(10)))
            self.launch.assert_called_once()
            self.assertEqual(self.launch.call_args.args[0][1:], [
                self.url, str(Path.cwd() / "窗口缓存"), str(os.getpid()), "tray", self.host.startup_exe, "#111315"])
            self.assertEqual(win.SetEvent.call_count, 10)
            self.assertFalse(self.host.exit_requested(-3600))
            self.launch.return_value.poll.return_value = 0
            self.assertTrue(self.host.exit_requested(0))
            self.assertTrue(self.host.exit_requested(0))
            win.CloseHandle.assert_called_once_with(win.CreateEventW.return_value)
            self.browser.assert_not_called()

    def test_startup_color_is_the_saved_hex_value_or_default(self):
        for bad in (None, True, ["#ffff00"], "#abc", '#111315"', "#111315\n", "white"):
            self.assertEqual(app.launch_background({"themeBg": bad}), "#111315")
        self.host.background = app.launch_background({"themeBg": "#EeEbE6"})
        self.enterContext(patch.object(desktop_host, "_winapi"))
        self.addCleanup(self.host.close)
        self.host.show()
        self.assertEqual(self.launch.call_args.args[0][-1], "#EeEbE6")

    @unittest.skipUnless(os.name == "nt", "Windows event handles")
    def test_restore_before_winforms_registers_its_waiter(self):
        win = desktop_host._winapi
        self.host.show()
        self.host.show()
        name = "Local\\InfiniteToken.Show." + str(os.getpid())
        event = win.CreateEventW(0, False, False, name)
        try:
            self.assertEqual(win.WaitForSingleObject(event, 0), 0)
            self.assertEqual(win.WaitForSingleObject(event, 0), win.WAIT_TIMEOUT)
        finally:
            win.CloseHandle(event)

    def test_browser_fallback_and_crash_restart_grace_at_exit(self):
        for code in (2, 7):
            with self.subTest(code=code), patch.object(desktop_host, "_winapi"), patch("desktop_host.time") as clock:
                self.host.show()
                self.launch.return_value.poll.return_value = code
                clock.monotonic.return_value = 1000
                self.assertFalse(self.host.exit_requested(0))
                clock.monotonic.return_value = 1181
                self.assertTrue(self.host.exit_requested(0))
                self.assertFalse(self.host.exit_requested(1170))

    def test_unavailable_host_reverts_to_browser_only_on_explicit_open(self):
        with patch.object(desktop_host, "_winapi") as win:
            self.launch.side_effect = OSError("missing host")
            self.host.show(tray=True)
            self.browser.assert_not_called()
            self.assertTrue(self.host.exit_requested(0))
            self.host.show()
            self.browser.assert_called_once_with(self.url)
            self.assertFalse(self.host.exit_requested(0))
            self.assertEqual(win.CloseHandle.call_count, 2)


class DesktopLifecycleTests(unittest.TestCase):
    def test_explicit_quit_waits_for_active_jobs_and_stops_scheduling_work(self):
        server = MagicMock()
        server.stopping.wait.side_effect = [False]*5 + [True]
        server.preparing_install.is_set.side_effect = [True] + [False]*4
        server.desktop.exit_requested.return_value = True
        server.ledger.status.side_effect = [{"scanning": True}] + [{"scanning": False}]*4
        server.ledger.price_busy = False
        server.ledger.live_busy = False
        server.updates.status.side_effect = [{"phase": s} for s in ("downloading", "installing", "current")]
        app.maintain(server, True, True)
        server.shutdown.assert_called_once()
        self.assertEqual(server.stopping.wait.call_count, 5)
        server.ledger.request_scan.assert_not_called()
        server.ledger.refresh_prices.assert_not_called()

    def test_headless_mode_has_no_idle_timeout(self):
        server = MagicMock()
        server.stopping.wait.side_effect = [False, True]
        server.preparing_install.is_set.return_value = False
        server.preferences.scan_seconds.return_value = 180
        app.maintain(server, False, False)
        server.desktop.exit_requested.assert_not_called()
        server.shutdown.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows portable launcher")
    def test_startup_path_is_only_supplied_for_the_default_portable_ledger(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(app, "BASE", base))
        self.enterContext(patch.object(sys, "frozen", True, create=True))
        self.enterContext(patch("app.migration.install_previous"))
        self.enterContext(patch("app.Ledger"))
        self.enterContext(patch("app.LiveMonitors"))
        self.enterContext(patch("app.threading.Thread"))
        self.enterContext(patch("app.ThreadingHTTPServer.serve_forever"))
        for extra in ([], ["--data-dir", str(base / "test")], ["--no-browser"]):
            argv = ["app", "--tray", "--no-update-check", "--no-price-refresh", *extra]
            with self.subTest(extra=extra), patch("sys.argv", argv), patch("app.DesktopHost") as create:
                app.main()
                self.assertEqual(create.call_args.args[2], "-" if "--data-dir" in extra else sys.executable)
                if "--no-browser" in extra:
                    create.return_value.show.assert_not_called()
                else:
                    create.return_value.show.assert_called_once_with(tray=True)
                create.return_value.close.assert_called_once()

    def test_partial_price_refresh_retries_with_progressive_backoff(self):
        import datetime as dt
        now = dt.datetime.now(app.ZONE)
        ledger = MagicMock()
        ledger.price_status.return_value = {"state": "partial", "attempted": (now - dt.timedelta(seconds=90)).isoformat()}
        self.assertFalse(app.needs_refresh(ledger, 0))
        ledger.price_status.return_value = {"state": "partial", "attempted": (now - dt.timedelta(seconds=125)).isoformat()}
        self.assertTrue(app.needs_refresh(ledger, 0))
        self.assertFalse(app.needs_refresh(ledger, 1))
        ledger.price_status.return_value = {"state": "ok", "attempted": (now - dt.timedelta(seconds=600)).isoformat()}
        self.assertFalse(app.needs_refresh(ledger, 0))
