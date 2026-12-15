import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import antigravity_quota as ag
from insights import Insights
from ledger import Ledger


PANEL = "使用量\nGemini 模型\n每周限额 96% 剩余\n6天18小时后重置\n5 小时限额 100% 剩余"
OCR = "使 用 量\nGemini 模 型\n每 周 限 额 96 ％ 剩 余 O\n6 天 18 小 时 后 置\n5 小 时 限 额 100 ％ 剩 余 O"
ENGLISH = "Usage Gemini Models Weekly limit 69% remaining Resets in 2d 3h 5-hour limit 8.5% remaining Resets in 1h 3m"


class PanelTests(unittest.TestCase):
    def test_visible_panel_and_ocr_no_assumed_5h_deadline(self):
        for text, origin in ((PANEL, "ag-app"), (OCR, "ag-image")):
            rows = ag.parse_panel(text, 2000, origin)
            self.assertEqual([r["remaining"] for r in rows], [96, 100])
            self.assertEqual([r["window"] for r in rows], ["Gemini · 7天额度", "Gemini · 5小时额度"])
            self.assertTrue(all(r["origin"] == origin and r["sharedGroup"] == "Gemini" for r in rows))
            self.assertEqual(rows[0]["resetAt"], 2000 + (6 * 24 + 18) * 3600)
            self.assertTrue(rows[0]["resetEstimated"])
            self.assertIsNone(rows[1]["resetAt"])
            self.assertFalse(rows[1]["resetEstimated"])

    def test_other_percentages_languages_and_reset_precision(self):
        weekly, short = ag.parse_panel(ENGLISH, 1000)
        self.assertEqual((weekly["remaining"], short["remaining"]), (69, 8.5))
        self.assertEqual(weekly["resetAt"], 1000 + (2 * 24 + 3) * 3600)
        self.assertEqual(short["resetAt"], 1000 + 63 * 60)
        text = PANEL.replace("96%", "0%").replace("6天18小时", "8天")
        self.assertEqual(ag.parse_panel(text, 1000)[0]["remaining"], 0)
        self.assertIsNone(ag.parse_panel(text, 1000)[0]["resetAt"])

    def test_ignore_spurious_readings(self):
        for text in (PANEL + PANEL, PANEL.replace("Gemini", "Other"), PANEL.replace("96%", "101%"),
                     PANEL.replace("96%", "-1%"), PANEL.replace("剩余", "已用"), PANEL[:-2],
                     PANEL.replace("每周限额", "5小时限额"), "a" * 18000 + PANEL, 42):
            self.assertFalse(ag.parse_panel(text, 1000))
        self.assertFalse(ag.parse_panel(PANEL, float("nan")))
        self.assertFalse(ag.parse_panel(PANEL, 1000, "manual"))

    def test_private_text_excluded_persistent_window_expiration_and_newer_samples(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(ag, "query") as cli:
            ledger = Ledger(Path(temp))

            def open_app():
                app = Insights(ledger, None)
                app._paths = lambda: {}
                return app

            app = open_app()
            now = time.time()
            result = app.save_antigravity_image("Private NAME 1234\n" + OCR, now)
            self.assertEqual(result["antigravity"]["app"], {"state": "cached", "observedAt": now})
            self.assertNotIn("Private", str(result))
            self.assertNotIn("Private", app._ag_cache.read_text(encoding="utf-8"))
            self.assertFalse(app.manual.exists())
            self.assertEqual(open_app().quotas()["windows"], result["windows"])
            with patch("insights.time.time", return_value=now + 5 * 3600):
                self.assertEqual(open_app().quotas()["windows"], result["windows"][:1])
            with patch("insights.time.time", return_value=now + 7 * 86400):
                self.assertEqual(open_app().quotas()["windows"], [])
            with self.assertRaises(ValueError):
                app.save_antigravity_image(PANEL, now + 5)
            with self.assertRaises(ValueError):
                app.save_antigravity_image(PANEL, now - 10)
            with self.assertRaises(ValueError):
                app.save_antigravity_image(PANEL, now - 9 * 86400)
            app._ag_update("live", ag.parse_panel(ENGLISH, time.time()))
            result = app.quotas(force=True)
            self.assertEqual(result["antigravity"]["app"]["state"], "live")
            self.assertEqual([row["remaining"] for row in result["windows"]], [69, 8.5])
            app._ag_update("not-open", [])
            self.assertEqual(app.quotas()["antigravity"]["app"]["state"], "cached")
            self.assertEqual(app.quotas()["windows"], result["windows"])
            cli.assert_not_called()

    def test_invalid_or_extra_cache_values_are_never_exposed(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp) / "panel.json"
            ag.write_cache(cache, ag.parse_panel(OCR, 1000, "ag-image"))
            raw = json.loads(cache.read_text("utf-8"))
            raw["untrusted"] = "Private"
            cache.write_text(json.dumps(raw), encoding="utf-8")
            self.assertNotIn("Private", str(ag.read_cache(cache, 1234)))
            for invalid in ({"observedAt": 1500}, {"origin": "local"}, {"Gemini · 7天额度": [300, 1200]},
                            {"Gemini · 5小时额度": [50, 90_000]}, {"Gemini · 5小时额度": [None, None]}):
                cache.write_text(json.dumps({**raw, **invalid}), encoding="utf-8")
                self.assertFalse(ag.read_cache(cache, 1234))

    def test_signature_read_may_change_access_time_but_never_binary_identity(self):
        path = Mock()
        attrs = dict(st_dev=7, st_ino=8, st_mtime_ns=20, st_size=100, st_atime_ns=30)
        path.stat.return_value = Mock(**attrs)
        identity = ag._binary_identity(path)
        for field in attrs:
            path.stat.return_value = Mock(**{**attrs, field: 101})
            self.assertEqual(ag._binary_identity(path) == identity, field == "st_atime_ns")

    def test_signature_and_foreground_are_required_to_probe(self):
        path = Path(__file__)
        with patch.object(ag, "app_paths", return_value={path}), \
                patch.object(sys, "frozen", True, create=True), patch.object(Path, "is_file", return_value=True), \
                patch.object(ag, "_foreground") as foreground, patch.object(ag, "_check_google") as signature, \
                patch.object(ag, "_probe") as probe:
            stop, update = Mock(), Mock()
            stop.is_set.return_value = False
            stop.wait.side_effect = [False, False, False, False, True]
            foreground.side_effect = [None, (99, path), (99, path), None, (99, path), (99, path)]
            signature.side_effect = [False, True, True]
            probe.return_value = ag.parse_panel(ENGLISH, time.time())
            ag.watch(stop, update)
            self.assertEqual(probe.call_count, 1)
            update.assert_any_call("unreadable", [])
            update.assert_any_call("live", probe.return_value)
            self.assertEqual(signature.call_count, 3)

    def test_multi_pool_panels_and_new_desktop_labels(self):
        both = ("使用量\nGemini 模型\n每周限制 92% 剩余\n6天12小时后重置\n五小时限制 100% 剩余\n"
                "Claude 和 GPT 模型\n周限额 75% 剩余\n不到 1 分钟后重置\n5小时限额 40% 剩余")
        rows = ag.parse_panel(both, 2000, "ag-app")
        self.assertEqual([(r["window"], r["remaining"], r["sharedGroup"]) for r in rows], [
            ("Gemini · 7天额度", 92.0, "Gemini"),
            ("Gemini · 5小时额度", 100.0, "Gemini"),
            ("Claude与GPT · 7天额度", 75.0, "Claude与GPT"),
            ("Claude与GPT · 5小时额度", 40.0, "Claude与GPT"),
        ])
        self.assertEqual(rows[2]["resetAt"], 2060)
        english = "Usage Gemini Models Weekly Limit 88% remaining Resets in <1m Five Hour Limit 99.5% remaining Claude and GPT models Weekly Limit 50% left 5-hour limit 60% remaining Resets in 2h"
        self.assertEqual(len(ag.parse_panel(english, 1000, "ag-image")), 4)
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp) / "panel.json"
            ag.write_cache(cache, rows)
            self.assertEqual(ag.read_cache(cache, 2005), rows)

    def test_spaced_patched_chinese_and_fast_watch_polling(self):
        shot = ("使用量\nGemini 模型\n每周限额 80% 剩余\n5 天 15 小时 后重置\n"
                "5 小时限额 89% 剩余\n4 小时 8 分钟 后重置")
        rows = ag.parse_panel(shot, 5000, "ag-app")
        self.assertEqual([(r["window"], r["remaining"], r["resetAt"]) for r in rows], [
            ("Gemini · 7天额度", 80.0, 5000 + (5 * 24 + 15) * 3600),
            ("Gemini · 5小时额度", 89.0, 5000 + (4 * 60 + 8) * 60),
        ])
        patched = ("使用量\nGemini 模型\n每周限制 80% 剩余每周限制\n不到 1 分钟后刷新\n"
                   "5 小时限额 89% 剩余五小时限制\n几秒后刷新\n"
                   "Claude 和 GPT 模型\n每週限額 75% 剩餘\n3 天后更新\n5 小時限制 90% 剩餘\n1 小時後重設")
        patched_rows = ag.parse_panel(patched, 2000, "ag-app")
        self.assertEqual([(r["window"], r["remaining"], r["resetAt"]) for r in patched_rows], [
            ("Gemini · 7天额度", 80.0, 2060),
            ("Gemini · 5小时额度", 89.0, 2060),
            ("Claude与GPT · 7天额度", 75.0, 2000 + 3 * 86400),
            ("Claude与GPT · 5小时额度", 90.0, 2000 + 3600),
        ])
        path = Path(__file__)
        with patch.object(ag, "app_paths", return_value={path}), \
                patch.object(Path, "is_file", return_value=True), \
                patch.object(ag, "_foreground", return_value=(99, path)), \
                patch.object(ag, "_check_google", return_value=True), \
                patch.object(ag, "_probe", return_value=rows):
            stop, update = Mock(), Mock()
            stop.is_set.return_value = False
            stop.wait.side_effect = [False, True]
            ag.watch(stop, update)
            self.assertEqual(stop.wait.call_args_list[-1].args[0], 2)
