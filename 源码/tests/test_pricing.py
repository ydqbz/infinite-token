import tempfile
import unittest
from http.client import IncompleteRead
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import pricing


def usage(model="gpt-6.2-sol", **changes):
    event = dict(model=model, input=80, cached=20, output=10, complete=True,
                 single_request=True, write5=0, write1h=0)
    event.update(changes)
    event["total"] = sum(event.get(k, 0) for k in pricing.LABELS) + event.get("unknown_write", 0)
    return event


class PriceTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.directory = Path(self.folder.name)
        self.catalog = pricing.catalog(self.directory)

    def estimate(self, **changes):
        return pricing.quote(usage(**changes), self.catalog)

    def test_standard_counts_cached_and_reasoning_once(self):
        value = self.estimate(reasoning=9)
        self.assertAlmostEqual(value["cost"], (80 * 2 + 20 * .10 + 10 * 10) / 1e6)
        self.assertEqual(sum(i["tokens"] for i in value["items"]), 110)

    def test_long_uses_all_input_and_strict_boundary(self):
        self.assertEqual(self.estimate(input=271980)["items"][0]["rate"], 2)
        self.assertEqual(self.estimate(input=271981)["items"][0]["rate"], 4)
        self.assertIsNone(self.estimate(input=271981, single_request=False)["cost"])
        self.assertIsNotNone(self.estimate(input=10, single_request=False)["cost"])

    def test_different_cache_write_durations(self):
        q = self.estimate(model="claude-sonnet-4-6", write5=3, write1h=9)
        self.assertAlmostEqual(q["cost"], (80*3 + 20*.30 + 10*15 + 3*3.75 + 9*6) / 1e6)
        self.assertIsNone(self.estimate(unknown_write=10)["cost"])
        q = self.estimate(write30=3, write12h=9)
        self.assertAlmostEqual(q["cost"], (80*2 + 20*.10 + 10*10 + 3*2.5 + 9*5) / 1e6)

    def test_google_and_haiku_long_bands(self):
        self.assertEqual(self.estimate(model="gemini-3.1-pro-preview", input=200000)["items"][0]["rate"], 4)
        self.assertEqual(self.estimate(model="claude-haiku-5-5", input=100000)["items"][0]["rate"], .5)

    def test_incomplete_unknown_and_bad_counts(self):
        for event in [usage(model="gpt-6.2-sol-unverified"), usage(complete=False),
                      usage(output=-3), dict(usage(), total=999), dict(usage(), cached=None)]:
            with self.subTest(event=event):
                self.assertIsNone(pricing.quote(event, self.catalog)["cost"])

    def test_openai_standard_table_only(self):
        doc = """### Standard pricing data
| Model | Input | Output | Cached input |
| --- | --- | --- | --- |
| gpt-4o | $1.20 | $2.50 | $0.10 |
### Batch pricing data
| Model | Input | Output | Cached input |
| --- | --- | --- | --- |
| gpt-4o | $0.60 | $1.25 | $0.05 |
"""
        row = next(r for r in self.catalog if r["model"] == "gpt-4o")
        self.assertEqual(pricing._openai(doc, row)[0]["input"], 1.2)
        with self.assertRaises(ValueError):
            pricing._openai(doc.replace("Input | Output", "Output | Input"), row)

    def test_anthropic_header_and_footnote(self):
        doc = """## Model pricing
| Model | Base input tokens | 5m cache writes | 1h cache writes | Cache hits and refreshes | Output tokens |
| :---- | :---- | :---- | :---- | :---- | :---- |
| Claude Sonnet 5.5 | $2 / MTok | $2.50 / MTok | $4 / MTok | $0.10 / MTok<sup>2</sup> | $10 / MTok |
## Cloud platform pricing
"""
        row = next(r for r in self.catalog if r["model"] == "claude-sonnet-5-5")
        self.assertEqual(pricing._anthropic(doc, row)[0]["cached"], .10)

    def test_google_paid_standard_text_not_audio_or_storage(self):
        doc = """## Gemini 3 Flash Preview  {% id="gemini-3-flash-preview" %}
{% tab title="Standard" %}
{% table %}
  * Feature
  * Free Tier
  * Paid Tier, per 1M tokens in USD
  ---
  * Input price
  * Free of charge
  * $0.50 (text / image / video)
  $1.00 (audio)
  ---
  * Output price (including thinking tokens)
  * Free of charge
  * $3.00
  ---
  * Context caching price
  * Free of charge
  * $0.05 (text / image / video)
  $0.10 (audio)
  $1.00 / 1,000,000 tokens per hour (storage price)
{% /table %}
"""
        row = next(r for r in self.catalog if r["model"] == "gemini-3-flash-preview")
        self.assertEqual(pricing._google(doc, row), ({"input": .50, "output": 3, "cached": .05}, None))
        swapped = doc.replace("* Free Tier\n  * Paid Tier, per 1M tokens in USD",
                              "* Paid Tier, per 1M tokens in USD\n  * Free Tier")
        with self.assertRaises(ValueError):
            pricing._google(swapped, row)
        incomplete = doc.replace("  * Output price (including thinking tokens)",
                                 '{% /tab %}\n{% tab title="Batch" %}\n  * Output price (including thinking tokens)')
        with self.assertRaises(ValueError):
            pricing._google(incomplete, row)

    def test_refresh_failure_preserves_checked_and_previous_rate(self):
        before = pricing.catalog(self.directory)
        with patch.object(pricing, "_fetch", side_effect=OSError("offline")):
            result = pricing.refresh(self.directory)
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["checked"], pricing.SNAPSHOT)
        self.assertTrue(result["attempted"])
        self.assertEqual(pricing.catalog(self.directory), before)
        self.assertFalse((self.directory / "price-history").exists())

    def test_partial_refresh_saves_only_verified_changes(self):
        def partial(company, rows, day):
            if company == "OpenAI":
                updated = dict(rows[0], input=7, checked=day)
                return {updated["model"]: updated}, "部分更新"
            return {}, "价格格式变动"
        with patch.object(pricing, "_refresh_company", side_effect=partial):
            progress = []
            result = pricing.refresh(self.directory, lambda completed, verified: progress.append((completed, verified)))
        self.assertEqual(result["state"], "partial")
        self.assertEqual([c for c,_ in progress], [1,2,3,4])
        self.assertEqual(progress[-1], (4,1))
        self.assertEqual(result["changedModels"], [self.catalog[0]["model"]])
        self.assertEqual(result["failedSources"], sorted(pricing.URLS))
        self.assertEqual(pricing.catalog(self.directory)[0]["input"], 7)
        self.assertEqual(len(list((self.directory/"price-history").glob("*.json"))), 1)
        self.assertEqual(pricing.status(self.directory), result)

    def test_unpriced_record_cannot_contribute_a_partial_receipt(self):
        result = self.estimate(model="gpt-5.5", write30=7)
        self.assertIsNone(result["cost"])
        self.assertEqual(result["items"], [])

    def test_missing_and_unknown_counters_do_not_become_zero(self):
        missing = usage(input=0)
        missing.pop("input")
        for record in (missing, dict(usage(), unknown_write=None)):
            self.assertIsNone(pricing.quote(record, self.catalog)["cost"])

    def test_corrupt_row_falls_back_to_its_own_last_good_snapshot(self):
        data = {"catalog": self.catalog}
        row = self.catalog[0]
        row["input"] = 7.25
        pricing._atomic_json(self.directory/"price-history"/"2026-12-09.json", data)
        row["long"]["output"] = -1
        pricing._atomic_json(self.directory/"price-catalog.json", data)
        restored = pricing.catalog(self.directory)
        self.assertEqual(restored[0]["input"], 7.25)
        self.assertEqual(restored[0]["long"]["output"], 60)
        self.assertEqual(pricing.status(self.directory)["state"], "partial")

    def test_invalid_catalog_metadata_cannot_break_startup_or_change_the_price_source(self):
        for model, checked in (([], "2026-12-09"), ("gpt-6.2-sol", None)):
            cache = {"catalog": [{"model": model, "checked": checked, "company": "OpenAI"}], "status": []}
            pricing._atomic_json(self.directory/"price-catalog.json", cache)
            self.assertEqual(pricing.catalog(self.directory), self.catalog)
            self.assertIsInstance(pricing.status(self.directory), dict)
        row = dict(self.catalog[0], url="https://example.invalid", title="wrong")
        pricing._atomic_json(self.directory/"price-catalog.json", {"catalog": [row]})
        self.assertEqual(pricing.catalog(self.directory)[0]["url"], pricing.URLS["OpenAI"])
        self.assertEqual(pricing.catalog(self.directory)[0]["title"], self.catalog[0]["title"])

    def test_failed_download_does_not_discard_two_successful_vendors(self):
        def fetch(url):
            if url == pricing.URLS["OpenAI"]:
                raise IncompleteRead(b"")
            return "fixture"
        def base(doc, row):
            keys = pricing.CLAUDE_FIELDS if row["company"] == "Anthropic" else pricing.GOOGLE_FIELDS
            return {k: row[k] for k in keys}, row["long"]
        with patch.object(pricing, "_fetch", side_effect=fetch), patch.dict(pricing.PARSERS, {"Anthropic":base, "Google":base}):
            result = pricing.refresh(self.directory)
        self.assertEqual(result["state"], "partial")
        expected = sum(r["company"] in ("Anthropic", "Google") for r in self.catalog)
        self.assertIn(f"{expected}/{len(self.catalog)}", result["message"])

    def test_dated_campaign_rates_and_unknown_intervals(self):
        book = pricing.RateBook(self.directory,self.catalog)
        def amount(day, **kwargs):
            event = usage(model="gpt-5.6-sol",input=1_000_000,cached=0,output=0,**kwargs)
            return pricing.quote_row(event,book.lookup(event["model"],day))["cost"]
        self.assertEqual(amount("2026-08-17"),10)
        self.assertEqual(amount("2026-08-24"),8)
        self.assertIsNone(amount("2026-08-21"))
        self.assertIsNone(amount("2026-11-23"))
        self.assertIsNone(amount("2026-12-10"))
        self.assertEqual(amount("2026-12-09"),10)

    def test_carried_rate_only_counts_on_its_verified_day(self):
        sample = next(row for row in self.catalog if row["model"]=="gpt-4o")
        row=dict(sample,checked="2026-12-04",input=1.23)
        pricing._atomic_json(self.directory/"price-history"/"2026-12-05.json",{"catalog":[row]})
        book=pricing.RateBook(self.directory,self.catalog)
        self.assertEqual(book.lookup(row["model"],"2026-12-04")["input"],1.23)
        self.assertFalse(book.lookup(row["model"],"2026-12-05")["applicable"])
        gap = book.lookup(row["model"], "2026-12-05")
        self.assertEqual((gap["evidenceState"], gap["lastObservedOn"]), ("reference","2026-12-04"))
        self.assertIsNone(gap["input"])

    def test_before_public_release_returns_no_price_even_with_later_snapshots(self):
        book = pricing.RateBook(self.directory, self.catalog)
        row = book.lookup("gpt-6.2-astra", "2026-10-10")
        self.assertEqual((row["evidenceState"], row["releasedOn"]), ("prelaunch","2026-11-17"))
        self.assertTrue(all(row[k] is None for k in [*pricing.LABELS,"checked","long","latestChange"]))
        self.assertEqual(book.lookup("gpt-6.2-astra","2026-11-17")["evidenceState"], "published")
        self.assertEqual(book.lookup("gpt-6.2-astra",pricing.SNAPSHOT)["evidenceState"], "verified")
        self.assertEqual(book.lookup("gpt-4o","2026-10-10")["evidenceState"], "unavailable")

    def test_historical_changes_only_show_verified_values_known_by_that_date(self):
        book = pricing.RateBook(self.directory, self.catalog)
        prior = book.lookup("gpt-5.6-sol","2026-08-17")
        self.assertIsNone(prior["latestChange"])
        changed = book.lookup("gpt-5.6-sol","2026-08-24")["latestChange"]
        self.assertEqual((changed["previousOn"], changed["observedOn"]), ("2026-08-20","2026-08-23"))
        self.assertIn({"band":"标准档","label":"普通输入","from":5,"to":4}, changed["items"])
        self.assertEqual(book.lookup("gpt-5.6-sol","2026-09-10")["latestChange"], changed)

    def test_rate_changes_include_discontinued_new_zero_and_context_threshold(self):
        old = {"write30":None,"write12h":0,"threshold":None,"long":None}
        new = {"write30":0,"write12h":None,"threshold":250000,"long":{"input":4}}
        changes = pricing._rate_changes(old, new)
        self.assertEqual(len(changes), 4)
        self.assertIn({"band":"标准档","label":pricing.LABELS["write30"],"from":None,"to":0}, changes)
        self.assertIn({"band":"标准档","label":pricing.LABELS["write12h"],"from":0,"to":None}, changes)
        self.assertIn({"band":"长上下文档","label":"普通输入","from":None,"to":4}, changes)
        self.assertIn({"band":"长上下文档","label":"输入门槛","from":None,"to":250000,"unit":"tokens"}, changes)
        self.assertEqual(pricing._rate_changes(new, dict(new, threshold=272000)), [
            {"band":"长上下文档","label":"输入门槛","from":250000,"to":272000,"unit":"tokens"}
        ])

    def test_old_snapshot_preserves_its_own_threshold_and_change(self):
        base = self.catalog[0]
        old = dict(base, checked="2026-12-08", threshold=250000)
        pricing._atomic_json(self.directory/"price-history"/"2026-12-08.json", {"catalog":[old]})
        book = pricing.RateBook(self.directory, self.catalog)
        prior = book.lookup(base["model"], "2026-12-08")
        self.assertEqual(prior["threshold"], 250000)
        self.assertEqual(pricing.quote_row(usage(model=base["model"],input=260000),prior)["band"], "长上下文档")
        current = book.lookup(base["model"], "2026-12-09")
        self.assertEqual(current["threshold"], 272000)
        self.assertIn({"band":"长上下文档","label":"输入门槛","from":250000,"to":272000,"unit":"tokens"},
                      current["latestChange"]["items"])

    def test_conflicting_intraday_observations_are_pending(self):
        sample=self.catalog[0]
        pricing._atomic_json(self.directory/"price-history"/"2026-12-09.json",
            {"catalog":[sample],"sameDayChanges":[sample["model"]]})
        self.assertFalse(pricing.RateBook(self.directory,self.catalog).lookup(sample["model"],"2026-12-09")["applicable"])

    def test_harness_peak_hours_cache_and_holidays(self):
        book=pricing.RateBook(self.directory,self.catalog)
        def charge(ts):
            event=usage(model="deepseek-flash",ts=ts)
            return pricing.quote_row(event,book.lookup("deepseek-flash",ts[:10]))
        self.assertEqual(charge("2026-11-05T01:00:00Z")["band"],"峰时档")
        self.assertEqual(charge("2026-11-05T03:59:59Z")["items"][1]["rate"],.006)
        self.assertEqual(charge("2026-11-05T04:00:00Z")["items"][1]["rate"],.003)
        self.assertEqual(charge("2026-10-02T06:00:00Z")["band"],"谷时档")
        self.assertEqual(charge("2026-11-07T06:00:00Z")["band"],"谷时档")
        self.assertIsNone(charge("2026-09-10T00:00:00Z")["cost"])
        self.assertIsNone(charge("2026-11-05")["cost"])

    def test_vendor_long_row_requires_input_and_output(self):
        row = self.catalog[0]
        short = {k: row[k] for k in pricing.OPEN_FIELDS}
        with patch.object(pricing, "_fetch", return_value="fixture"), patch.dict(pricing.PARSERS, {
            "OpenAI": lambda doc, record: (short, dict(row["long"], output=None))
        }):
            updates, note = pricing._refresh_company("OpenAI", [row], pricing.SNAPSHOT)
        self.assertEqual(updates, {})
        self.assertIn("未确认", note)

    def test_seeded_google_antigravity_models_and_transient_fetch_retry(self):
        hydrogen = next(r for r in self.catalog if r["model"] == "gemini-4-hydrogen")
        self.assertEqual((hydrogen["input"], hydrogen["cached"], hydrogen["output"]), (1.5, .075, 7.5))
        self.assertEqual({r["model"] for r in self.catalog if r["model"].startswith("gemini-4-")},
                         {"gemini-4-hydrogen", "gemini-4-argon", "gemini-4-carbon", "gemini-4-neon"})
        class Ok:
            def __init__(self, body):
                self.body = body
            def geturl(self):
                return pricing.URLS["Google"] + ".md"
            def read(self, n):
                return self.body
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
        err = HTTPError(pricing.URLS["Google"] + ".md", 502, "bad gateway", {}, None)
        with patch("pricing.time.sleep"), patch("pricing.urlopen", side_effect=[err, Ok(b"# markdown")]):
            self.assertEqual(pricing._fetch(pricing.URLS["Google"]), "# markdown")


if __name__ == "__main__":
    unittest.main()
