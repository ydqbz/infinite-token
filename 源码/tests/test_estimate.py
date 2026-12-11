import tempfile
import unittest

from app import estimate
from ledger import Ledger


class EstimateTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ledger = Ledger(folder.name)
        self.query = {"date":["2026-11-05"], "model":["deepseek-flash"], "cached":["1000000"]}

    def test_local_time_history_and_sandboxed_quote(self):
        peak = estimate(self.ledger, dict(self.query, time=["11:59"]))
        off_peak = estimate(self.ledger, dict(self.query, time=["12:00"]))
        self.assertEqual((peak["band"], peak["cost"]), ("峰时档", .006))
        self.assertEqual((off_peak["band"], off_peak["cost"]), ("谷时档", .003))
        self.assertIsNone(estimate(self.ledger, dict(self.query, date=["2026-09-09"]))["cost"])
        with self.ledger.db() as db:
            self.assertEqual(db.execute("select count(*) from events").fetchone()[0], 0)

    def test_negative_quantities_and_zoned_time_rejected(self):
        for change in ({"input":["-1"]}, {"output":["2.5"]}, {"time":["10:30+05:00"]}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                estimate(self.ledger, dict(self.query, **change))
