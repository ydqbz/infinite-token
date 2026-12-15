"""Exercise new model discovery using synthetic public tables, without network calls."""
import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pricing


TODAY = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat()
MODEL = "gemini-8-example"
GOOGLE = """## Gemini 8 Example  {% id="gemini-8-example" %}
*[`gemini-8-example`](/docs/models/gemini-8-example)*
{% tab title="Standard" %}
{% table %}
  * Feature
  * Free Tier
  * Paid Tier, per 1M tokens in USD
  ---
  * Input price
  * Free of charge
  * $1.50
  ---
  * Output price (including thinking tokens)
  * Free of charge
  * $7.50
  ---
  * Context caching price
  * Free of charge
  * $0.075
  Implicit caching only (explicit caching is not supported).
{% /table %}
{% /tab %}
"""
CLAUDE = """## Model pricing
| Model | Base input tokens | 5m cache writes | 1h cache writes | Cache hits and refreshes | Output tokens |
| Claude Demo 8.2 | $2 / MTok | $2.50 / MTok | $4 / MTok | $0.1 / MTok | $10 / MTok |
| Claude Demo 8.1 | $3 / MTok | $3.75 / MTok | $6 / MTok | $0.3 / MTok | $15 / MTok |
"""
STATUS = """## Model status
| API model name | Current state | Deprecated | Tentative retirement date |
| claude-demo-8-2 | Active | N/A | N/A |
| claude-demo-8-1 | Retired | N/A | N/A |
"""


def deepseek_table():
    rows = [
        ("MODEL", "deepseek-demo", "deepseek-other"),
        ("MODEL VERSION", "DeepSeek-Demo-V1", "DeepSeek-Other-V3"),
        ("1M INPUT TOKENS(CACHE HIT)", "OFF-PEAK", "$0.1", "$0.2"),
        ("PEAK", "$0.2", "$0.4"),
        ("1M INPUT TOKENS(CACHE MISS)", "OFF-PEAK", "$1", "$2"),
        ("PEAK", "$2", "$4"),
        ("1M OUTPUT TOKENS", "OFF-PEAK", "$4", "$8"),
        ("PEAK", "$8", "$16"),
    ]
    return ("<table>" + "".join("<tr><td>" + "</td><td>".join(row) + "</td></tr>" for row in rows)
            + "</table>01:00 - 04:00 and 06:00 - 10:00 UTC, Monday through Friday, excluding Chinese public holidays")


def fetch(url):
    docs = {pricing.URLS["Google"]: GOOGLE, pricing.URLS["Anthropic"]: CLAUDE,
            pricing.URLS["DeepSeek"]: deepseek_table(), pricing.CLAUDE_STATUS: STATUS}
    if url == pricing.URLS["OpenAI"]:
        raise OSError("offline")
    return docs[url]


def google_rates(doc, day=TODAY):
    with patch("pricing._fetch", return_value=doc):
        rates, _ = pricing._refresh_company("Google", [], day)
    return rates


class TestPublicCatalog(unittest.TestCase):
    def test_vendor_hint_is_not_an_alias(self):
        self.assertEqual(pricing.provider_for("models/" + MODEL), "Google")
        self.assertEqual(pricing.provider_for("claude-demo-8-2"), "Anthropic")
        self.assertEqual(pricing.provider_for("deepseek-demo"), "DeepSeek")
        for invalid in (None, "models/foo", "https://models/" + MODEL, "private/" + MODEL,
                        "models/" + MODEL + "/../private", "Gemini 8 Example (High)"):
            self.assertFalse(pricing.provider_for(invalid))
        self.assertEqual(pricing.canonical_model(MODEL + "-preview"), MODEL + "-preview")

    def test_offline_recovery_only_reprices_the_observed_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("pricing._fetch", side_effect=fetch) as calls:
                status = pricing.refresh(root)
            self.assertEqual({call.args[0] for call in calls.call_args_list},
                             set(pricing.URLS.values()) | {pricing.CLAUDE_STATUS})
            self.assertEqual(set(status["addedModels"]),
                             {MODEL, "claude-demo-8-2", "deepseek-demo", "deepseek-other"})
            with patch("pricing._fetch", side_effect=OSError("offline")):
                self.assertEqual(pricing.refresh(root)["state"], "failed")
            for _ in range(2):
                book = pricing.RateBook(root, pricing.catalog(root))
                rate = book.lookup("models/" + MODEL, TODAY)
                self.assertEqual(rate["company"], "Google")
                self.assertIsNone(book.lookup(MODEL + "-beta", TODAY))
                self.assertFalse(book.lookup(MODEL, "2026-01-01")["applicable"])
                event = dict(model=MODEL, input=100, cached=30, output=9, total=139, complete=True)
                self.assertAlmostEqual(pricing.quote_row(event, rate)["cost"], 219.75 / 1e6)
                self.assertEqual(book.lookup("claude-demo-8-2", TODAY)["write5"], 2.5)
                ds = book.lookup("deepseek-other", TODAY)
                self.assertEqual((ds["input"], ds["peak"]["input"], ds["peak"]["cached"]), (2, 4, .4))
                # Force recovery from a committed daily snapshot.
                pricing._atomic_json(root / "price-catalog.json", {})

    def test_partial_refresh_does_not_replace_valid_cache_or_trust_stored_links(self):
        with tempfile.TemporaryDirectory() as tmp, patch("pricing._fetch", side_effect=fetch):
            pricing.refresh(tmp)
            path = Path(tmp) / "price-catalog.json"
            doc = pricing._read_json(path, {})
            for row in doc["catalog"]:
                if row["model"] == MODEL:
                    row.update(url="https://invalid.test", title="wrong")
            pricing._atomic_json(path, doc)
            with patch("pricing._fetch", side_effect=lambda url:
                       GOOGLE.replace("USD", "EUR") if url == pricing.URLS["Google"] else fetch(url)):
                status = pricing.refresh(tmp)
            self.assertIn("Google", status["failedSources"])
            self.assertFalse(status["addedModels"])
            row = next(r for r in pricing.catalog(tmp) if r["model"] == MODEL)
            self.assertEqual((row["input"], row["title"], row["url"]),
                             (1.5, MODEL, pricing.URLS["Google"] + "#" + MODEL))

    def test_google_rejects_uncertain_identifiers_units_and_tabs(self):
        for doc in (GOOGLE + GOOGLE, GOOGLE.replace("USD", "CNY"), GOOGLE.replace("Standard", "Batch"),
                    GOOGLE.replace("/models/gemini", "/models/another"),
                    GOOGLE.replace("$1.50", "$1.50 (audio)"), GOOGLE.replace("Input price", "Input price (audio)"),
                    GOOGLE.replace("$1.50", "$1.50\n  $9.00"), GOOGLE.replace(MODEL, MODEL + "-tts"),
                    GOOGLE.replace("Context caching price", "Storage price")):
            with self.subTest(doc=doc):
                self.assertFalse(google_rates(doc))

    def test_google_requires_one_matching_threshold_across_all_three_fields(self):
        tiered = GOOGLE
        for price in ("$1.50", "$7.50", "$0.075"):
            tiered = tiered.replace(price, price + ", prompts <= 150k tokens\n  $10, prompts > 150k")
        row = google_rates(tiered)[MODEL]
        self.assertEqual(row["threshold"], 150000)
        self.assertEqual(row["long"]["input"], 10)
        self.assertFalse(google_rates(tiered.replace("> 150k", "> 1500k", 1)))

    def test_google_promotional_schedule_respects_boundary(self):
        sale = GOOGLE
        for price in ("$1.50", "$7.50", "$0.075"):
            sale = sale.replace(price, price + " through June 30, 2027.\n  $2.50 starting July 1, 2027.")
        self.assertEqual(google_rates(sale, "2027-06-30")[MODEL]["input"], 1.5)
        self.assertEqual(google_rates(sale, "2027-07-01")[MODEL]["input"], 2.5)
        self.assertFalse(google_rates(sale.replace("July 1", "July 2")))

    def test_claude_requires_matching_active_api_id_and_complete_tiers(self):
        long_row = CLAUDE.splitlines()[2].replace("8.2", "8.2 (for prompts over 200,000 tokens)")
        doc = CLAUDE.replace("8.2", "8.2 (for prompts up to 200,000 tokens)")
        for prices, status in [(doc, STATUS), (doc + long_row, STATUS.replace("8-2", "8-3")),
                                (CLAUDE, STATUS + "| claude-demo-8-2-20300101 | Active | N/A | N/A |")]:
            with patch("pricing._fetch", side_effect=[prices, status]):
                self.assertFalse(pricing._refresh_company("Anthropic", [], TODAY)[0])
        with patch("pricing._fetch", side_effect=[doc + long_row, STATUS]):
            updated, _ = pricing._refresh_company("Anthropic", [], TODAY)
        self.assertEqual(updated["claude-demo-8-2"]["threshold"], 200000)

    def test_deepseek_flash_accepts_dated_builds_only_with_matching_product_and_full_rates(self):
        rows = [r for r in pricing._seed() if r["company"] == "DeepSeek"]
        table = deepseek_table().replace("deepseek-demo", "deepseek-flash<sup>(1)</sup>")
        for version in ("DeepSeek-V4.1-Flash-1017", "DeepSeek-V4.1-Flash-1214"):
            with self.subTest(version=version), patch("pricing._fetch", return_value=table.replace("DeepSeek-Demo-V1", version)):
                rates, problem = pricing._refresh_company("DeepSeek", rows, TODAY)
                self.assertFalse(problem)
                self.assertEqual((rates["deepseek-flash"]["input"], rates["deepseek-flash"]["peak"]["output"]), (1, 8))
        for version in ("DeepSeek-V4.1-Pro-1214", "DeepSeek-V4.1-Flash-1214-dev", "DeepSeek-V4.2-Flash-1214"):
            with self.subTest(version=version), patch("pricing._fetch", return_value=table.replace("DeepSeek-Demo-V1", version)):
                rates, problem = pricing._refresh_company("DeepSeek", rows, TODAY)
                self.assertTrue(problem)
                self.assertNotIn("deepseek-flash", rates)

    def test_deepseek_rejects_missing_or_misaligned_price_columns_and_changed_hours(self):
        for doc in [deepseek_table().replace("$16", "-"), deepseek_table().replace("10:00", "11:00"),
                    deepseek_table().replace("deepseek-other", "deepseek-demo"),
                    deepseek_table().replace("<td>$16</td>", "")]:
            with patch("pricing._fetch", return_value=doc):
                self.assertNotIn("deepseek-other", pricing._refresh_company("DeepSeek", [], TODAY)[0])
