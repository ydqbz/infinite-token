"""Model discovery, exact official evidence and billing after catalog upgrades."""
import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import needs_refresh
from ledger import Ledger, ZONE
import historical_rates
import pricing

SHORT = """### Standard pricing data
| Model | Input | Output | Cached input |
| --- | --- | --- | --- |
| gpt-9-demo | $2 | $6 | $0.5 |
"""
LONG = """### Standard pricing data
| Model | Short context input | Short context output | Short context cached input | Short context 30m write | Short context 12h write | Long context input | Long context output | Long context cached input | Long context 30m write | Long context 12h write |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gpt-9-demo | $2 | $6 | $0.5 | $1 | $2 | $3 | $8 | $0.75 | $2 | $3 |
"""
TODAY = dt.datetime.now(ZONE).date().isoformat()
ASTRA = "gpt-6.3-astra"


class ModelDiscoveryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.seeds = pricing.catalog(self.root)

    def test_astra_release_and_independent_bands(self):
        book = pricing.RateBook(self.root, self.seeds)
        self.assertEqual(book.lookup(ASTRA, "2026-12-10")["evidenceState"], "prelaunch")
        self.assertEqual(book.lookup(ASTRA, "2026-12-11")["evidenceState"], "published")
        row = book.lookup(ASTRA, "2026-12-12")
        self.assertEqual(row["evidenceState"], "verified")
        self.assertEqual(row["checked"], "2026-12-12")
        self.assertFalse(book.lookup(ASTRA, "2026-12-13")["applicable"])
        self.assertFalse(book.lookup("gpt-6.2-astra", "2026-12-12")["applicable"])
        for n, rates in ((271970, [8, .4, 40, 10, 20]), (271971, [16, .8, 60, 20, 40])):
            event = dict(input=n, cached=10, write30=10, write12h=10, output=20,
                         total=n+50, complete=True, single_request=True)
            self.assertEqual([i["rate"] for i in pricing.quote_row(event, row)["items"]], rates)

    def test_catalog_release_metadata_is_not_billing_evidence(self):
        for day, url in historical_rates.CATALOG_RELEASES.values():
            self.assertEqual(dt.date.fromisoformat(day).isoformat(), day)
            self.assertTrue(url.startswith("https://"))
        app = Ledger(self.root)
        day = "2026-11-11"
        before = app.rate_book.lookup("gemini-4-hydrogen", day).copy()
        rows = {p["model"]:p for p in app.data(day, 7)["prices"]}
        self.assertTrue(all(p["releasedOn"] and p["releaseUrl"] for p in rows.values()))
        self.assertEqual(rows["gemini-4-hydrogen"]["releasedOn"], "2026-11-12")
        self.assertEqual(rows["claude-haiku-4-5-20251001"]["releasedOn"], "2025-10-15")
        self.assertEqual(rows[ASTRA]["releasedOn"], "2026-12-11")
        self.assertEqual(rows["gemini-4-hydrogen"]["evidenceState"], "unavailable")
        self.assertEqual(before, app.rate_book.lookup("gemini-4-hydrogen", day))

    def test_upgrade_invalidates_apparent_success_for_old_catalog(self):
        old = [r for r in self.seeds if r["model"] != ASTRA]
        pricing._atomic_json(self.root/"price-catalog.json", {
            "catalog":old, "status":dict(state="ok", attempted=dt.datetime.now(ZONE).isoformat(),
                                         totalModels=len(old), message="ok")})
        app = Ledger(self.root)
        self.assertTrue(needs_refresh(app))
        self.assertEqual(app.rate_book.lookup(ASTRA, "2026-12-12")["output"], 40)

    def test_discovery_reprices_only_verified_day_without_sending_log_ids(self):
        app = Ledger(self.root)
        log = self.root/"sample.jsonl"
        log.touch()
        rows = [dict(key=str(i), model=model, ts=day+"T08:00:00Z", total=n, input=n,
                     output=0, complete=True, single_request=True)
                for i,(model,day,n) in enumerate([("gpt-9-demo", TODAY, 500000),
                                                 ("gpt-9-demo", "2026-10-09", 100),
                                                 ("gpt-9-private", TODAY, 200)])]
        with patch("adapters.parse_file", return_value=rows):
            app._import_file("Codex", log, log.stat(), "dummy")
        self.assertTrue(app.new_model_check.is_set())
        pending = app.data(TODAY, 7)["prices"][0]
        self.assertEqual((pending["model"], pending["usedTokens"]), ("gpt-9-demo", 500000))
        self.assertEqual(pending["evidenceState"], "unpriced")
        with patch("pricing._fetch", return_value=SHORT) as fetch:
            app._refresh_prices()
        self.assertEqual(set(call.args[0] for call in fetch.call_args_list), set(pricing.URLS.values()))
        self.assertEqual(app.price_status()["addedModels"], ["gpt-9-demo"])
        for current in (app, Ledger(self.root)):
            group = current.data(TODAY, 7)
            self.assertEqual(group["totals"]["pricedTokens"], 500000)
            self.assertEqual(group["totals"]["cost"], 1)
            self.assertEqual(group["prices"][0]["company"], "OpenAI")
            self.assertFalse(group["prices"][1]["applicable"])
            self.assertEqual(current.data("2026-10-09", 7)["totals"]["pricedTokens"], 0)
        (self.root/"price-catalog.json").write_text("{}", encoding="utf-8")
        self.assertEqual(Ledger(self.root).data(TODAY, 7)["totals"]["cost"], 1)

    def test_conflicting_row_invalid_header_and_nonstandard_rows_are_excluded(self):
        for doc in [SHORT + "| gpt-9-demo | $9 | $6 | $0.5 |\n",
                    SHORT.replace("Input | Output", "Output | Input"),
                    SHORT.replace("Standard", "Fast"),
                    SHORT.replace("$6", "-"), SHORT.replace("gpt-9-demo","gpt-9/anything")]:
            with self.subTest(doc=doc), patch("pricing._fetch", return_value=doc):
                self.assertFalse(pricing._refresh_company("OpenAI", [], TODAY)[0])
        doc = SHORT + SHORT.replace("Standard", "Batch").replace("$6", "$3")
        with patch("pricing._fetch", return_value=doc):
            self.assertEqual(pricing._refresh_company("OpenAI", [], TODAY)[0]["gpt-9-demo"]["output"], 6)

    def test_tier_threshold_requires_model_specific_terms(self):
        terms = "Model ID: `gpt-9-demo`\nAbove 315,000 input tokens, long-context rates apply to the entire request."
        for text, accepted in ((terms, True), (terms.replace("demo","other"), False),
                               (terms.replace("rates apply", "rates do not apply"), False),
                               (terms.replace("long-context rates", "other rules"), False),
                               (terms.splitlines()[0], False)):
            with patch("pricing._fetch", side_effect=[LONG, text]):
                rows, _ = pricing._refresh_company("OpenAI", [], TODAY)
                self.assertEqual("gpt-9-demo" in rows, accepted)
                if accepted:
                    self.assertEqual(rows["gpt-9-demo"]["threshold"], 315000)

    def test_discovery_handles_more_than_twelve_tiered_models(self):
        line = LONG.splitlines()[-1]
        doc = LONG + "".join(line.replace("demo", f"demo{i}")+"\n" for i in range(14))
        with patch("pricing._fetch", return_value=doc), patch("pricing._openai_threshold", return_value=272000):
            rows, problem = pricing._refresh_company("OpenAI", [], TODAY)
        self.assertFalse(problem)
        self.assertEqual(len(rows), 15)

    def test_complete_older_cache_does_not_hide_newer_committed_archive(self):
        with patch("pricing._fetch", return_value=SHORT):
            pricing.refresh(self.root)
        status = dict(state="ok", attempted="2026-12-09T00:00:00+08:00", message="older",
                      totalModels=len(self.seeds))
        pricing._atomic_json(self.root/"price-catalog.json", {"catalog":self.seeds, "status":status})
        app = Ledger(self.root)
        self.assertEqual(app.rate_book.lookup("gpt-9-demo", TODAY)["input"], 2)
        self.assertEqual(app.price_status()["addedModels"], ["gpt-9-demo"])

    def test_dynamic_snapshots_retain_prior_days_and_reject_sameday_conflicts(self):
        with patch("pricing._fetch", return_value=SHORT):
            pricing.refresh(self.root)
        current = pricing.catalog(self.root)
        row = next(r for r in current if r["model"] == "gpt-9-demo")
        older = dict(row, checked="2026-12-10", input=7)
        pricing._atomic_json(self.root/"price-history"/"2026-12-10.json", {"catalog":[older]})
        with patch("pricing._fetch", return_value=SHORT.replace("$2", "$3")):
            pricing.refresh(self.root)
        book = pricing.RateBook(self.root, pricing.catalog(self.root))
        self.assertEqual(book.lookup(row["model"], "2026-12-10")["input"], 7)
        self.assertEqual(book.lookup(row["model"], TODAY)["evidenceState"], "conflict")
        with patch("pricing._fetch", side_effect=OSError("offline")):
            pricing.refresh(self.root)
        self.assertIn("gpt-9-demo", {r["model"] for r in pricing.catalog(self.root)})
