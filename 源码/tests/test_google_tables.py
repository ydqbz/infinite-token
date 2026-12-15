"""Offline checks for Gemini's Markdown sections containing HTML tables."""
import tempfile
import unittest
from unittest.mock import patch

import pricing


MODEL = "gemini-8-table"
INTRO = """## Gemini 8 Table {#gemini-8-table}

*[`gemini-8-table`](/docs/models/gemini-8-table)*

"""
PAID = "Paid Tier, per 1M tokens in USD"
HEADER = ("Feature", "Free Tier", PAID)
LABELS = ("Input price", "Output price (including thinking tokens)", "Context caching price")
PRICES = ("$1.25 (text / image / video)   \n$6.00 (audio)", "$7.50",
          "$0.125 (text / image / video)   \n$0.60 (audio)   \n$3.00 / 1,000,000 tokens per hour (storage price)")


def table(prices=PRICES, header=HEADER, tab="Standard"):
    def row(tag, cells):
        body = "\n".join(f"<{tag}>\n\n{value}\n\n</{tag}>" for value in cells)
        return f"<tr>\n{body}\n</tr>"

    # The first body row uses th, unlike the remaining td rows.
    rows = [row("th" if i == 0 else "td", (label, "$9.99", price))
            for i, (label, price) in enumerate(zip(LABELS, prices))]
    return "\n".join([tab, "", "<table>", "<thead>", row("th", header), "</thead>",
                      "<tbody>", *rows, "</tbody>", "</table>", ""])


def rates(document):
    with patch("pricing._fetch", return_value=INTRO + document):
        return pricing._refresh_company("Google", [], "2026-12-15")[0]


class GoogleTables(unittest.TestCase):
    def test_only_standard_paid_text_not_free_audio_storage_or_batch(self):
        batch = table(("$0.50", "$2.00", "$0.05"), tab="Batch")
        row = rates(table() + batch)[MODEL]
        self.assertEqual((row["input"], row["output"], row["cached"]), (1.25, 7.5, .125))
        self.assertIsNone(row["threshold"])
        self.assertIsNone(row["long"])
        self.assertFalse(rates(batch))

    def test_long_context_prices_with_literal_comparison_signs(self):
        doc = table(("$2, prompts <= 200k tokens    \n$4, prompts > 200k tokens",
                     "$12, prompts <= 200k tokens    \n$18, prompts > 200k",
                     "$0.20, prompts <= 200k tokens    \n$0.40, prompts > 200k    \n"
                     "$4.50 / 1,000,000 tokens per hour (storage price)"))
        row = rates(doc)[MODEL]
        self.assertEqual(row["threshold"], 200000)
        self.assertEqual((row["input"], row["output"], row["cached"]), (2, 12, .2))
        self.assertEqual(row["long"], {"input": 4, "output": 18, "cached": .4})
        escaped = doc.replace(" <= ", " &lt;= ").replace(" > ", " &gt; ").replace("\n", "\r\n")
        self.assertEqual(rates(escaped)[MODEL], row)

    def test_malformed_standard_never_borrows_another_column_or_table(self):
        for reason, doc in {
            "misaligned header": table(header=("Feature", PAID, "Free Tier")),
            "missing header column": table(header=("Feature", PAID)),
            "missing paid cell": table().replace("<td>\n\n$7.50\n\n</td>", ""),
            "missing free cell": table().replace("<th>\n\n$9.99\n\n</th>", ""),
            "empty paid cell": table().replace("$7.50", ""),
            "missing cache row": table(PRICES[:2]),
            "wrong units": table().replace("1M tokens", "1K tokens"),
            "duplicate standard": table() + table(),
            "unclosed table": table().replace("</table>", ""),
            "missing standard table": "Standard\n",
            "duplicate input": table().replace("</tbody>", "<tr><td>Input price</td><td></td><td>$10</td></tr></tbody>"),
        }.items():
            with self.subTest(reason=reason):
                self.assertFalse(rates(doc + table(tab="Batch")))

    def test_invalid_refresh_keeps_last_verified_standard_price(self):
        def fetch(url):
            if url != pricing.URLS["Google"]:
                raise OSError("offline")
            return INTRO + document

        def current():
            return next(row for row in pricing.catalog(tmp) if row["model"] == MODEL)

        with tempfile.TemporaryDirectory() as tmp, patch("pricing._fetch", side_effect=fetch):
            document = table()
            pricing.refresh(tmp)
            previous = current()
            self.assertEqual(previous["input"], 1.25)
            document = table(header=("Feature", PAID, "Free Tier")) + table(tab="Batch")
            self.assertIn("Google", pricing.refresh(tmp)["failedSources"])
            self.assertEqual(current(), previous)
