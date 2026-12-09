import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from ledger import Ledger


class LedgerTests(unittest.TestCase):
    def test_repeat_import_midnight_missing_price_and_rollback(self):
        with tempfile.TemporaryDirectory() as td:
            directory = Path(td)
            app = Ledger(directory)
            file = directory/"导入"/"sample.csv"
            file.parent.mkdir(exist_ok=True)
            header = "id,timestamp,tool,model,total,input,cached,write5,write1h,output,project,session\n"
            rows = ("one,2026-12-01T15:59:00Z,Editor,gpt-6.2-astra,100,50,25,0,0,25,P,S\n"
                    "two,2026-12-01T16:01:00Z,Editor,absent-model,12,,,,,,P,S\n")
            file.write_text(header+rows,encoding="utf8")
            with patch("adapters.discover",return_value={}), patch("extra_sources.discover",return_value={"外部用量":[file]}):
                app._scan()
                first = app.data("2026-12-01",7)["totals"]
                self.assertEqual((first["tokens"],first["pricedTokens"]),(100,100))
                self.assertGreater(first["cost"],0)
                second = app.data("2026-12-02",7)["totals"]
                self.assertEqual((second["tokens"],second["pricedTokens"]),(12,0))
                all_models = app.data("2026-12-01",7)["allModels"]
                self.assertEqual(sum(m["tokens"] for m in all_models),112)
                all_receipts = app.receipt("2026-12-01",period="all")
                self.assertEqual(all_receipts["date"],"全部历史")
                self.assertEqual(sum(m["tokens"] for m in all_receipts["rows"]),112)
                self.assertAlmostEqual(first["cost"],sum(i["cost"] for i in app.receipt("2026-12-01")["rows"][0]["items"]))
                self.assertTrue(all("rate" in i for i in app.receipt("2026-12-01")["rows"][0]["items"]))
                file.write_text(header+rows+rows,encoding="utf8")
                app._scan()
                self.assertEqual(app.data("2026-12-01",7)["totals"],first)
                file.write_text(header+rows+"broken",encoding="utf8")
                app._scan()
                self.assertEqual(app.data("2026-12-01",7)["totals"],first)
                self.assertIn("失败",app.status()["message"])
                self.assertEqual(Ledger(directory).data("2026-12-01",7)["totals"],first)

