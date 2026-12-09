import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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
            result = pricing.refresh(self.directory)
        self.assertEqual(result["state"], "partial")
        self.assertEqual(pricing.catalog(self.directory)[0]["input"], 7)
        self.assertEqual(len(list((self.directory/"price-history").glob("*.json"))), 1)
        self.assertEqual(pricing.status(self.directory), result)


if __name__ == "__main__":
    unittest.main()
