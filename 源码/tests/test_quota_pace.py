import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from insights import Insights, merge_window, public_window


def snapshot(stamp, amount, reset=5000):
    return dict(provider="Codex", window="5小时额度", unit="%", remaining=amount,
                observedAt=stamp, resetAt=reset, origin="local")


class QuotaPaceTests(unittest.TestCase):
    def test_window_rate_uses_distinct_times_only(self):
        rows = [snapshot(0, 55), snapshot(120, 53), snapshot(120, 53), snapshot(360, 49)]
        merged = merge_window(rows)
        result = public_window(merge_window([merged, *rows]))
        self.assertAlmostEqual(result["ratePerSecond"], 6/360)
        self.assertEqual(result["rateSpan"], 360)
        self.assertNotIn("_samples", result)
        self.assertNotIn("ratePerSecond", public_window(merge_window([rows[0], rows[0]])))

    def test_cut_feedback_when_balance_increases_reset_changes_or_clock_has_gap(self):
        base = [snapshot(0, 50), snapshot(120, 48)]
        for change in [snapshot(180, 67), snapshot(180, 40, reset=6000), snapshot(1300, 45)]:
            with self.subTest(change=change):
                self.assertNotIn("ratePerSecond", public_window(merge_window([*base, change])))
        flat = [snapshot(i, 61) for i in range(3601)]
        merged = merge_window(flat)
        self.assertLessEqual(len(merged["_samples"]),122)
        self.assertEqual(public_window(merge_window([merged]))["ratePerSecond"],0)

    def test_manual_history_survives_reload_and_unit_changes_start_over(self):
        class Ledger:
            pass
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger()
            ledger.directory = Path(tmp)
            def open_insights():
                ins = Insights(ledger, None)
                ins._paths = lambda: {}
                ins._ag_summary = lambda: None
                return ins
            record = dict(provider="示例",window="每周",unit="%",remaining=80)
            with patch("insights.time.time", return_value=1000):
                open_insights().save_quota(record)
            with patch("insights.time.time", return_value=1120):
                open_insights().save_quota({**record,"remaining":78})
            row, = open_insights().quotas()["windows"]
            self.assertAlmostEqual(row["ratePerSecond"],2/120)
            with patch("insights.time.time", return_value=1240):
                row, = open_insights().save_quota({**record,"unit":"Token","remaining":9900})["windows"]
                self.assertNotIn("ratePerSecond",row)
            doc = json.loads((Path(tmp)/"quota-snapshots.json").read_text("utf-8"))
            doc[0]["_samples"] = [None, {"unexpected": 1}, ["x",3]]
            (Path(tmp)/"quota-snapshots.json").write_text(json.dumps(doc),encoding="utf-8")
            self.assertEqual(open_insights().quotas()["windows"][0]["remaining"],9900)
