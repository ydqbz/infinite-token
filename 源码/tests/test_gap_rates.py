"""Historical quotes when the desktop client was offline between two price checks."""
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pricing
from flow import ProjectFlow
from ledger import Ledger


BEFORE, AFTER = "2026-12-20", "2026-12-24"
FIRST, MIDDLE, LAST = "2026-12-21", "2026-12-22", "2026-12-23"
ASTRA = "gpt-6.3-astra"


class SnapshotClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 26, tzinfo=timezone.utc).astimezone(tz)


def usage(**changes):
    event = dict(input=271970, cached=10, write30=10, write12h=10, output=20,
                 complete=True, single_request=True)
    event.update(changes)
    event.setdefault("total", sum(event.get(key, 0) for key in pricing.LABELS)
                     + event.get("unknown_write", 0))
    return event


class GapRateTests(unittest.TestCase):
    def setUp(self):
        # The snapshot loader rejects observations newer than the local clock.
        clock = patch.object(pricing.dt, "datetime", SnapshotClock)
        clock.start()
        self.addCleanup(clock.stop)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.history = self.root / "price-history"
        self.history.mkdir()
        self.rows = {r["model"]: r for r in pricing.catalog(self.root)}

    def save(self, date, *rows, conflicts=()):
        doc = dict(catalog=rows, sameDayChanges=conflicts)
        (self.history / (date + ".json")).write_text(json.dumps(doc), encoding="utf8")

    def book(self, model=ASTRA, **after):
        row = self.rows[model]
        self.save(BEFORE, dict(row, checked=BEFORE))
        self.save(AFTER, dict(row, checked=AFTER, **after))
        return pricing.RateBook(self.root, list(self.rows.values()))

    def assert_gap(self, row):
        self.assertEqual(row["evidenceState"], "inferred")
        self.assertEqual((row["observedBefore"], row["observedAfter"]), (BEFORE, AFTER))
        self.assertEqual((row["effectiveFrom"], row["effectiveTo"]), (FIRST, LAST))
        self.assertIsNone(row["checked"])

    def test_three_missing_dates_are_inferred_without_writing_fake_snapshots(self):
        book = self.book()
        for day in (FIRST, MIDDLE, LAST):
            row = book.lookup(ASTRA, day)
            self.assertTrue(row["applicable"])
            self.assert_gap(row)
            quote = pricing.quote_row(usage(), row)
            self.assert_gap(quote)
            self.assertAlmostEqual(quote["cost"], (271970*8 + 10*.4 + 10*10 + 10*20 + 20*40)/1e6)
        for day in (BEFORE, AFTER):
            verified = book.lookup(ASTRA, day)
            self.assertEqual((verified["evidenceState"], verified["checked"]), ("verified", day))
        self.assertEqual(sorted(f.stem for f in self.history.iterdir()), [BEFORE, AFTER])

    def test_per_request_threshold_and_cache_tiers_are_preserved(self):
        row = self.book().lookup(ASTRA, MIDDLE)
        for tokens, expected in [(271970, [8, .4, 40, 10, 20]), (271971, [16, .8, 60, 20, 40])]:
            quote = pricing.quote_row(usage(input=tokens), row)
            self.assertEqual([item["rate"] for item in quote["items"]], expected)

    def test_partial_or_ambiguous_usage_remains_pending(self):
        row = self.book().lookup(ASTRA, MIDDLE)
        self.assertTrue(row["applicable"])
        for changes in (dict(unknown_write=1), dict(total=9), dict(complete=False),
                        dict(input=271971, single_request=False)):
            with self.subTest(changes=changes):
                quote = pricing.quote_row(usage(**changes), row)
                self.assertIsNone(quote["cost"])
                self.assertFalse(quote["items"])

    def test_any_rate_or_threshold_change_blocks_inference(self):
        long = self.rows[ASTRA]["long"]
        for changes in (dict(input=9), dict(cached=0), dict(write12h=None),
                        dict(threshold=271000), dict(long=dict(long, output=61))):
            with self.subTest(changes=changes):
                row = self.book(**changes).lookup(ASTRA, MIDDLE)
                self.assertFalse(row["applicable"])
                self.assertIsNone(pricing.quote_row(usage(), row)["cost"])
        peak = self.rows["deepseek-flash"]["peak"]
        book = self.book("deepseek-flash", peak=dict(peak, cached=.009))
        self.assertFalse(book.lookup("deepseek-flash", MIDDLE)["applicable"])

    def test_peak_band_uses_event_time_on_missing_day(self):
        row = self.book("deepseek-flash").lookup("deepseek-flash", MIDDLE)
        self.assert_gap(row)
        for clock, expected in (("03:59:59", .30), ("04:00:00", .15)):
            event = usage(input=1000000, output=0, cached=0, write30=0, write12h=0,
                          ts=f"{MIDDLE}T{clock}Z")
            self.assertAlmostEqual(pricing.quote_row(event, row)["cost"], expected)

    def test_real_intermediate_change_cannot_be_skipped(self):
        self.save(MIDDLE, dict(self.rows[ASTRA], checked=MIDDLE, input=12))
        book = self.book()
        self.assertEqual(book.lookup(ASTRA, MIDDLE)["input"], 12)
        for day in (FIRST, LAST):
            self.assertFalse(book.lookup(ASTRA, day)["applicable"])

    def test_conflicts_block_both_adjacent_gaps_even_if_row_unavailable(self):
        for rows in ([], [dict(self.rows[ASTRA], checked=MIDDLE)]):
            with self.subTest(has_row=bool(rows)):
                self.save(MIDDLE, *rows, conflicts=[ASTRA])
                book = self.book()
                self.assertEqual(book.lookup(ASTRA, MIDDLE)["evidenceState"], "conflict")
                for day in (FIRST, LAST):
                    self.assertFalse(book.lookup(ASTRA, day)["applicable"])

    def test_published_interval_takes_priority_and_must_not_be_extended(self):
        rule = dict(self.rows[ASTRA], effectiveFrom=MIDDLE, effectiveTo=MIDDLE, input=12)
        with patch.object(pricing.historical_rates, "schedules", return_value=[rule]):
            book = self.book()
            published = book.lookup(ASTRA, MIDDLE)
            self.assertEqual((published["evidenceState"], published["input"]), ("published", 12))
            for day in (FIRST, LAST):
                self.assertFalse(book.lookup(ASTRA, day)["applicable"])

    def test_matching_snapshots_on_published_price_cut_do_not_erase_the_transition(self):
        model = "gpt-5.6-sol"
        for day in ("2026-08-20", "2026-08-23"):
            self.save(day, dict(self.rows[model], checked=day))
        book = pricing.RateBook(self.root, list(self.rows.values()))
        for day in ("2026-08-21", "2026-08-22"):
            self.assertFalse(book.lookup(model, day)["applicable"])

    def test_carried_forward_row_is_not_a_new_observation(self):
        carried = dict(self.rows[ASTRA], checked=BEFORE)
        self.save(BEFORE, carried)
        self.save(AFTER, carried)
        book = pricing.RateBook(self.root, [carried])
        self.assertFalse(book.lookup(ASTRA, MIDDLE)["applicable"])
        self.assertFalse(book.lookup(ASTRA, AFTER)["applicable"])
        self.assertFalse(book.lookup(ASTRA, "2026-12-10")["applicable"])

    def test_recovered_snapshot_uses_checked_date_instead_of_archive_name(self):
        self.save(FIRST, dict(self.rows[ASTRA], checked=BEFORE))
        self.save("2026-12-25", dict(self.rows[ASTRA], checked=AFTER))
        book = pricing.RateBook(self.root, list(self.rows.values()))
        self.assert_gap(book.lookup(ASTRA, MIDDLE))

    def test_no_backdating_or_cross_model_matching(self):
        self.save(BEFORE, dict(self.rows[ASTRA], checked=BEFORE))
        self.save(AFTER, dict(self.rows["gpt-6.2-astra"], checked=AFTER))
        book = pricing.RateBook(self.root, list(self.rows.values()))
        self.assertFalse(book.lookup(ASTRA, MIDDLE)["applicable"])
        self.assertFalse(book.lookup("gpt-4o", "2026-12-02")["applicable"])
        self.assertIsNone(book.lookup("gpt-6.3-astra-custom", MIDDLE))

    def test_gemini_resource_prefix_preserves_model_identity(self):
        book = self.book("gemini-4-hydrogen")
        self.assert_gap(book.lookup("models/gemini-4-hydrogen", MIDDLE))
        self.assertFalse(book.lookup("gemini-4-argon", MIDDLE)["applicable"])

    def test_startup_reprices_v154_without_new_evidence_or_source_logs(self):
        import hashlib
        self.book()
        app = Ledger(self.root)
        # v1.5.4 already knew both prices, but left the usage unpriced.
        digest = hashlib.sha256(json.dumps(app.rate_book.signature_rows(), sort_keys=True).encode()).hexdigest()
        payload = json.dumps(usage(model=ASTRA, ts="2026-12-21T16:00:00Z"))
        with app.db() as db:
            db.execute("UPDATE meta SET v=? WHERE k='price_signature'", ("1.5.1-daily-ag1:" + digest,))
            db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?)",
                       ("Codex","1",MIDDLE,ASTRA,"P","S",272020,"OpenAI",None,payload))
        for _ in range(2):
            app = Ledger(self.root)
            day = app.data(MIDDLE, 7)
            receipt = app.receipt(MIDDLE)["rows"][0]
            self.assert_gap(receipt["evidence"][0])
            for item in (day["totals"], day["trend"][-1], day["models"][0], day["allModels"][0],
                         day["sessions"][0], day["projects"][0], receipt):
                self.assertEqual((item["inferredTokens"],item["pricedTokens"],item["tokens"]), (272020,)*3)
                self.assertEqual(item["events"],1)
                self.assertAlmostEqual(item["cost"],2.176864)
            with app.db() as db:
                self.assertEqual(db.execute("SELECT payload FROM events").fetchone()[0],payload)

    def test_refresh_fills_gap_then_replaces_with_actual_day_without_stale_totals(self):
        self.save(BEFORE,dict(self.rows[ASTRA],checked=BEFORE))
        app = Ledger(self.root)
        flow = ProjectFlow(app)
        with app.db() as db:
            for i, complete in enumerate((True, False)):
                payload = json.dumps(usage(model=ASTRA,complete=complete,ts=MIDDLE+"T03:30:00Z"))
                db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?)",
                           ("Codex",str(i),MIDDLE,ASTRA,"P","S",272020,"OpenAI",None,payload))

        def check(cost, inferred=0):
            day = app.data(MIDDLE,7)
            receipt = app.receipt(MIDDLE)["rows"][0]
            usage_flow = flow.read(MIDDLE,7)
            for group in (day["totals"],day["trend"][-1],day["allModels"][0],receipt,usage_flow["totals"],
                          usage_flow["models"][0]["projects"][0]):
                self.assertAlmostEqual(group["cost"],cost)
                self.assertEqual(group["tokens"],544040)
                self.assertEqual(group["pricedTokens"],272020 if cost else 0)
                self.assertEqual(group.get("inferredTokens",0),inferred)
            return receipt

        with patch("pricing.refresh",return_value={"state":"ok"}):
            check(0)
            self.save(AFTER,dict(self.rows[ASTRA],checked=AFTER))
            app._refresh_prices()
            self.assert_gap(check(2.176864,272020)["evidence"][0])
            self.save(MIDDLE,dict(self.rows[ASTRA],checked=MIDDLE,input=10))
            app._refresh_prices()
            evidence = check(2.720804)["evidence"][0]
            self.assertEqual((evidence["evidenceState"],evidence["checked"]),("verified",MIDDLE))
            self.save(MIDDLE,dict(self.rows[ASTRA],checked=MIDDLE,input=10),conflicts=[ASTRA])
            app._refresh_prices()
            check(0)
