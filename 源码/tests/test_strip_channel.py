import unittest
from unittest.mock import Mock

from strip_channel import StripChannel


class ChannelTest(unittest.TestCase):
    def setUp(self):
        self.server = Mock()
        self.server.live.sample.return_value = dict(second=10, started=10, points=[dict(second=10, tokens=0)])
        self.channel = StripChannel(self.server)
        self.channel.data.read = Mock(side_effect=lambda *args, **kwargs: {})
        self.request = dict(options=dict(floating=True), monitor="a"*32)

    def test_carry_same_cursor_and_selection(self):
        channel = self.channel
        channel.read(dict(self.request, handoff=True, main="Codex", peer="Antigravity"))
        first = channel.data.pace
        self.assertIsNotNone(first)
        self.assertEqual((channel.data.main, channel.data.peer), ("Codex", "Antigravity"))
        self.server.live.sample.assert_called_once_with("a"*32, after=-1)
        channel.read(dict(self.request, refresh=True))
        self.assertTrue(channel.data.read.call_args.kwargs["force"])
        self.assertIs(first, channel.data.pace)
        channel.read(dict(self.request, monitor="b"*32))
        self.assertIsNot(first, channel.data.pace)

    def test_tray_without_meter_does_not_keep_sampling(self):
        self.channel.read(self.request)
        self.server.live.sample.reset_mock()
        self.channel.read(dict(self.request, options=dict(floating=False)))
        self.server.live.sample.assert_not_called()
        self.assertIsNone(self.channel.data.pace)
        self.assertIsNone(self.channel.cursor)

    def test_invalid_options_and_parallel_queries_never_start_a_reader(self):
        for bad in ({}, dict(monitor="X"*32), dict(options=dict(floating=True, tool=42)),
                    dict(options=dict(floating=True, peer={})), dict(options=dict(floating="1"))):
            with self.assertRaises(ValueError):
                self.channel.read({**self.request, **bad} if bad else {})
        with self.channel.lock, self.assertRaises(ValueError):
            self.channel.read(self.request)
        self.server.live.sample.assert_not_called()

    def test_transient_failure_releases_lock(self):
        self.server.live.sample.side_effect = OSError()
        with self.assertRaises(OSError):
            self.channel.read(self.request)
        self.server.live.sample.side_effect = None
        self.assertIn("rate", self.channel.read(self.request))
