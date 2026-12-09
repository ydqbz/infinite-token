import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from ledger import Ledger


class LedgerTests(unittest.TestCase):
    def test_historical_prices_survive_refresh_and_reconcile_across_views(self):
        import pricing
        with tempfile.TemporaryDirectory() as td:
            directory = Path(td)
            app = Ledger(directory)
            file = directory/"usage.csv"
            header = "id,timestamp,tool,model,total,input,cached,write5,write1h,output,project,session\n"
            dates = ["2026-08-17","2026-08-21","2026-08-24"]
            file.write_text(header+"".join(
                f"{i},{day}T04:00:00Z,Editor,gpt-5.6-sol,100000,100000,0,0,0,0,P,S\n"
                for i,day in enumerate(dates)), encoding="utf8")
            with patch("adapters.discover",return_value={}), patch("extra_sources.discover",return_value={"外部用量":[file]}):
                app._scan()
            offers = pricing.catalog(directory)
            offer = next(r for r in offers if r["model"]=="gpt-5.6-sol")
            # Simulate next month's verified snapshot, then open an existing ledger.
            pricing._atomic_json(directory/"price-history"/"2026-12-31.json",{
                "catalog":[dict(offer,input=42,checked="2026-12-31")]})
            app = Ledger(directory)
            for day,cost,qty in zip(dates,[.5,0,.4],[100000,0,100000]):
                data=app.data(day,10)
                receipt=app.receipt(day)["rows"][0]
                for group in [data["totals"],data["models"][0],data["projects"][0],data["sessions"][0],
                              data["trend"][-1],receipt]:
                    self.assertAlmostEqual(group["cost"],cost)
                    self.assertEqual(group["pricedTokens"],qty)
            history=app.receipt(dates[-1],period="all")["rows"][0]
            self.assertAlmostEqual(history["cost"],.9)
            self.assertEqual(history["tokens"],300000)
            self.assertEqual(history["pricedTokens"],200000)
            self.assertEqual({item["rate"] for item in history["items"]},{4,5})
            self.assertEqual(len(history["evidence"]),2)
            self.assertTrue(all(p["effectiveFrom"] and p["effectiveTo"] and p["url"] for p in history["evidence"]))
            self.assertAlmostEqual(data["allModels"][0]["cost"],history["cost"])

    def test_csv_correction_reprices_unknown_model_and_zero_retracts_only_one_id(self):
        with tempfile.TemporaryDirectory() as td:
            directory = Path(td)
            app = Ledger(directory)
            file = directory/"input.csv"
            header = "id,timestamp,tool,model,total,input,cached,write5,write1h,output\n"
            other = "other,2026-12-08T12:00:00Z,Editor,gpt-6.2-astra,50,50,0,0,0,0\n"
            with patch("adapters.discover",return_value={}), patch("extra_sources.discover",return_value={"外部用量":[file]}):
                for model,amount,expected,priced in [
                    ("gpt-6.2-astra",100,150,150), ("new-model",90,140,50), ("new-model",0,50,50)
                ]:
                    file.write_text(header+other+f"same,2026-12-08T12:00:00Z,Editor,{model},{amount},{amount},0,0,0,0\n",encoding="utf8")
                    app._scan()
                    data = app.data("2026-12-08",7)
                    self.assertEqual(data["totals"]["tokens"],expected)
                    self.assertEqual(data["totals"]["pricedTokens"],priced)
                    self.assertEqual(sum(g["tokens"] for g in data["allModels"]),expected)
                    receipts = app.receipt("2026-12-08",period="all",company="OpenAI")["rows"]
                    self.assertEqual(sum(g["tokens"] for g in receipts),priced)

    def test_missing_source_clears_file_count_and_old_errors(self):
        with tempfile.TemporaryDirectory() as td:
            app = Ledger(td)
            bad = Path(td)/"bad.csv"
            bad.write_text("broken",encoding="utf8")
            with patch("adapters.discover",return_value={}), patch("extra_sources.discover",return_value={"外部用量":[bad]}):
                app._scan()
            with patch("adapters.discover",return_value={}), patch("extra_sources.discover",return_value={}):
                app._scan()
                source = next(s for s in app.data("2026-12-08",7)["sources"] if s["source"]=="外部用量")
                self.assertEqual(source["files"],0)
                self.assertNotIn("读取失败",source["note"])

    def test_upgrade_only_replaces_confirmed_legacy_ids(self):
        with tempfile.TemporaryDirectory() as td:
            app = Ledger(td)
            day = "2026-12-08"
            stamp = day+"T12:00:00Z"
            def event(key,count):
                return dict(key=key,ts=stamp,model="unknown",total=count,complete=False)
            log = Path(td)/"test.jsonl"
            log.touch()
            with patch("adapters.parse_file",return_value=[event("old",10),event("only-in-old-db",9)]):
                app._import_file("Codex",log,log.stat(),"before")
            with app.db() as db:
                db.execute("INSERT INTO legacy_codex SELECT uid FROM events")
            with patch("adapters.parse_file",return_value=[event("response",12)]), patch("migration.old_codex_ids",return_value=["old"]):
                app._import_file("Codex",log,log.stat(),"after")
                app._import_file("Codex",log,log.stat(),"after")
            self.assertEqual(app.data(day,7)["totals"]["tokens"],21)
            with app.db() as db:
                self.assertEqual([r[0] for r in db.execute("SELECT uid FROM legacy_codex")],["only-in-old-db"])
            with patch("adapters.parse_file",return_value=[]), patch("migration.old_codex_ids",return_value=["only-in-old-db"]):
                app._import_file("Codex",log,log.stat(),"replay-only")
            self.assertEqual(app.data(day,7)["totals"]["tokens"],12)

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

