import unittest

from strip_rate import StripRate, MAX_AGE, MAX_BALANCES


def frame(now, *points, start=101, partial=False):
    return dict(started=start, second=now, sources=["Codex", "Claude Code", "Antigravity"],
                points=list(points), partial=partial)


def point(second, *tokens, source="Codex", partial=False):
    return dict(second=second, models=[dict(source=source, tokens=t) for t in tokens],
                tokens=sum(tokens), partial=partial)


def quota(**kw):
    return dict(dict(provider="Codex", window="7天额度", origin="local",
                     unit="%", remaining=63, observedAt=100, resetAt=5000), **kw)


class StripRateTests(unittest.TestCase):
    def setUp(self):
        self.meter = StripRate()

    def test_strip_matches_first_batch_and_distinguishes_gaps_from_idle(self):
        data = frame(103, point(101), point(103, 100000, 50000))
        reading = self.meter.update(data, False)
        self.assertEqual(reading, {"rate": "3,800", "rateHistory": [0, None, 3800]})
        self.assertEqual(self.meter.update(data, False), reading)
        self.assertEqual(self.meter.update(frame(112, *data["points"]), False)["rate"], "—")
        self.assertEqual(self.meter.update(frame(113, point(113)), False)["rate"], "0")

    def test_concurrent_tools_and_repeated_frames(self):
        codex, other = StripRate(), StripRate()
        a, b, both = [], [], []
        for second in range(101, 221):
            left = point(second, 150000 if second % 15 == 0 else 0)
            right = point(second, 100 if second % 15 == 1 else 0, source="Antigravity")
            a.append(left)
            b.append(right)
            both.append(dict(second=second, models=left["models"] + right["models"],
                             tokens=left["tokens"] + right["tokens"]))
            total = frame(second, *both[-60:])
            expected = codex.update(frame(second, *a[-60:]), False)["rateHistory"][-1]
            expected += other.update(frame(second, *b[-60:]), False)["rateHistory"][-1]
            reading = self.meter.update(total, True)
            self.assertAlmostEqual(reading["rateHistory"][-1], expected, delta=.0011)
            self.assertEqual(reading, self.meter.update(total, True))
        self.assertEqual(len(reading["rateHistory"]), 30)
        self.assertLessEqual(len(self.meter._rates), 61)

    def test_independent_active_seconds_and_new_snapshots(self):
        data = frame(105, point(101, 1, 2), point(102), point(103, 5, source="Claude Code"),
                     point(104, 4, partial=True), point(105, 9), partial=True)
        self.meter.update(data, True)
        self.assertEqual(self.meter.percent(quota(), 105), (62.99, True))
        self.meter.update(data, True)
        self.assertEqual(self.meter.percent(quota(observedAt=105), 105), (62.99, True))
        self.assertEqual(self.meter.percent(quota(origin="manual", observedAt=105), 105), (63, False))
        self.assertEqual(self.meter.percent(quota(remaining=61, observedAt=105), 105), (61, False))
        self.assertEqual(self.meter.percent(quota(window="5小时额度", ratePerSecond=.03), 105), (62.97, True))
        for provider, origin in [("Codex", "codex-app"), ("Antigravity", "ag-image"),
                                 ("Antigravity", "ag-app"), ("Antigravity", "agy")]:
            self.assertEqual(self.meter.percent(quota(provider=provider, origin=origin), 105), (63, False))
        self.meter.update(data, False)
        self.assertEqual(self.meter.percent(quota(), 105), (63, False))

    def test_hints_bounded_and_activity_expires(self):
        self.meter.update(frame(160, *(point(i, 1) for i in range(101, 161))), True)
        self.assertEqual(self.meter.percent(quota(), 160), (62.75, True))
        self.assertEqual(self.meter.percent(quota(remaining=.1), 160), (.01, True))
        self.assertEqual(self.meter.percent(quota(remaining=0), 160), (0, False))
        self.assertEqual(self.meter.percent(quota(), 1001), (63, False))
        for i in range(100):
            self.meter.percent(quota(window=str(i)), 160)
        self.assertLessEqual(len(self.meter._balances), MAX_BALANCES)
        self.meter.update(frame(161 + MAX_AGE), True)
        self.assertFalse(self.meter._active)
        self.assertFalse(self.meter._balances)

    def test_new_monitor_or_clock_rollback_clears_estimates(self):
        for replacement in (frame(110, point(110), start=110), frame(101, point(101))):
            self.meter.update(frame(105, point(101, 100)), True)
            self.assertEqual(self.meter.percent(quota(), 105), (62.99, True))
            self.assertEqual(self.meter.update(replacement, True), {"rate": "0", "rateHistory": [0]})
            self.assertEqual(self.meter.percent(quota(), 110), (63, False))
