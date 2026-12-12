import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ledger import Ledger


class CsvCorrectionsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def export(self, name, modified, *rows):
        path = self.root / name
        with path.open("w", encoding="utf8") as stream:
            stream.write("id,timestamp,tool,model,total,input,cached,write5,write1h,output\n")
            for tool, count in rows:
                stream.write(f"call,2026-12-08T12:00:00Z,{tool},gpt-6.2-astra,{count},{count},0,0,0,0\n")
        stamp = 1_790_000_000 + modified
        os.utime(path, (stamp, stamp))
        return path

    def scan(self, ledger, *files):
        with patch("adapters.discover", return_value={}), \
                patch("extra_sources.discover", return_value={"外部用量": list(files)}):
            ledger._scan()
        self.assertNotIn("中断", ledger.status()["message"])
        return ledger.data("2026-12-08", 7)

    def test_newer_wins_in_bulk_incremental_and_reverse_order(self):
        old = self.export("z.csv", 1, ("Editor", 100))
        new = self.export("a.csv", 2, ("Editor", 120))
        for label, initial in (("bulk", []), ("forward", [old]), ("reverse", [new])):
            with self.subTest(label=label):
                ledger = Ledger(self.root / label)
                if initial:
                    self.scan(ledger, *initial)
                totals = self.scan(ledger, old, new)["totals"]
                self.assertEqual((totals["tokens"], totals["events"]), (120, 1))
                self.assertAlmostEqual(totals["cost"], 120 * 8 / 1_000_000)

    def test_tied_mtime_uses_stable_path_and_last_row_within_file(self):
        first = self.export("a.csv", 1, ("Editor", 100), ("Other", 7))
        second = self.export("b.csv", 1, ("Editor", 121), ("Editor", 112))
        for index, order in enumerate(((first, second), (second, first))):
            ledger = Ledger(self.root / str(index))
            data = self.scan(ledger, *order)
            self.assertEqual({r["source"]: r["tokens"] for r in data["models"]},
                             {"外部用量 · Editor": 112, "外部用量 · Other": 7})

    def test_retraction_survives_restart_and_allows_newer_correction(self):
        old = self.export("old.csv", 1, ("Editor", 100))
        retract = self.export("retract.csv", 2, ("Editor", 0))
        ledger = Ledger(self.root / "data")
        self.assertEqual(self.scan(ledger, retract)["totals"]["events"], 0)
        ledger = Ledger(ledger.directory)
        self.assertEqual(self.scan(ledger, old)["totals"]["events"], 0)
        self.export("old.csv", 3, ("Editor", 130))
        self.assertEqual(self.scan(ledger, old, retract)["totals"]["tokens"], 130)

    def test_upgrade_replays_legacy_markers_once_and_keeps_unavailable_entries(self):
        old = self.export("old.csv", 1, ("Editor", 100), ("Other", 7))
        new = self.export("new.csv", 2, ("Editor", 120))
        ledger = Ledger(self.root / "data")
        self.scan(ledger, old)
        with ledger.db() as db:
            db.execute("DROP TABLE csv_versions")
            for path in (old, new):
                stat = path.stat()
                db.execute("INSERT OR REPLACE INTO files(source,path,size,mtime,error) VALUES(?,?,?,?,?)",
                           ("外部用量", str(path), stat.st_size, "1.1.0:" + str(stat.st_mtime_ns), ""))
        ledger = Ledger(ledger.directory)
        self.assertEqual(self.scan(ledger, new)["totals"]["tokens"], 127)
        self.assertEqual(self.scan(ledger, old, new)["totals"]["tokens"], 127)
        with patch("extra_sources.parse_file") as parse:
            self.scan(ledger, old, new)
            parse.assert_not_called()

    def test_bad_file_rolls_back_both_retraction_and_version(self):
        original = self.export("original.csv", 1, ("Editor", 100))
        invalid = self.export("bad.csv", 3, ("Editor", 0), ("Other", -1))
        correction = self.export("fix.csv", 2, ("Editor", 120))
        ledger = Ledger(self.root / "data")
        self.scan(ledger, original)
        self.assertEqual(self.scan(ledger, invalid)["totals"]["tokens"], 100)
        self.assertIn("失败", ledger.status()["message"])
        self.assertEqual(self.scan(ledger, correction)["totals"]["tokens"], 120)
