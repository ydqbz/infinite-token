"""Synthetic session state only. No transcripts or step bodies are required."""
import io
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import adapters
from activity_signals import ActivitySignals
from antigravity_signals import AntigravitySignals, _approval
from live_usage import LiveUsage


def varint(n):
    return bytes([128 | (n & 127)]) + varint(n >> 7) if n > 127 else bytes([n])


def field(n, value):
    if isinstance(value, int):
        return varint(n * 8) + varint(value)
    return varint(n * 8 + 2) + varint(len(value)) + value


def stamp(t):
    return field(1, t) + field(2, 250_000_000)


class AntigravitySignalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'antigravity'
        self.db = self.root / 'conversations' / 'sample.db'
        self.db.parent.mkdir(parents=True)
        self.con = sqlite3.connect(self.db, isolation_level=None)
        self.addCleanup(self.con.close)
        self.con.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE steps(idx INTEGER PRIMARY KEY, step_type, status, metadata BLOB);
            CREATE TABLE executor_metadata(idx INTEGER PRIMARY KEY, data BLOB);
            CREATE TABLE gen_metadata(idx INTEGER PRIMARY KEY, data BLOB);
        """)
        self.start = int(time.time()) - 15
        self.signals = AntigravitySignals()

    def step(self, idx, step_type, status, t, end=None):
        meta = field(1, stamp(self.start + t)) + field(3, 1)
        if end is not None:
            finish = stamp(self.start + end)
            meta += field(6, finish) + field(7, finish) + field(8, finish)
        self.con.execute('INSERT OR REPLACE INTO steps(idx,step_type,status,metadata) VALUES(?,?,?,?)',
                         (idx, step_type, status, meta))

    def tool(self, idx, status, request=None, extra=b''):
        self.step(idx, 132, status, -45)
        header = field(1, 132) + field(4, status) + field(5, b'header')
        if request is not None:
            header += field(56, field(request, b'PRIVATE'))
        self.con.execute('UPDATE steps SET step_payload=? WHERE idx=?',
                         (header + extra + field(140, b'PRIVATE'), idx))

    def activity(self, t):
        if not t:
            self.meter = ActivitySignals()
            self.meter.started = self.start
        self.meter.now = self.start + t
        for event in self.poll(t):
            self.meter.observe('Antigravity', *event)
        return self.meter.snapshot().get('Antigravity', {})

    def finish(self, idx, reason=4, extra=b''):
        metadata = field(1, reason) + field(2, 1) + field(3, idx) + extra + field(9, b'x' * 36)
        self.con.execute('INSERT INTO executor_metadata(data) VALUES(?)', (metadata,))

    def poll(self, t=0, **kwargs):
        return list(self.signals.poll([self.root], self.start + t, t == 0, **kwargs))

    def test_wal_shared_cursor_final_reply_only(self):
        tail = adapters.AntigravityTail()
        def tick(t):
            tail.poll([self.root], self.start, t == 0)
            with patch('source_paths.selected_files', side_effect=AssertionError):
                return self.poll(t, files=tail.files)
        self.assertEqual(tick(0), [])
        self.step(0, 14, 3, 0)
        self.assertEqual(tick(1), [('sample', 'start', self.start + .25, '')])
        self.step(1, 15, 3, 1, 1)
        self.assertNotIn('done', [event[1] for event in tick(2)])
        self.step(2, 132, 2, 2)
        self.assertEqual(tick(3), [('sample', 'progress', self.start + 2.25, '')])
        self.step(130, 15, 3, 3, 4)
        self.finish(130)
        self.assertEqual(tick(5), [('sample', 'done', self.start + 4.25, '')])
        with patch('sqlite3.connect', side_effect=AssertionError):
            self.assertEqual(tick(6), [])
        self.con.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        self.assertEqual(tick(7), [])

    def test_no_startup_or_stale_replay(self):
        self.step(1, 15, 3, -2, -1)
        self.finish(1)
        self.assertEqual(self.poll(), [])
        self.finish(1)
        self.assertEqual(self.poll(1), [])
        self.step(2, 15, 3, 2, 3)
        self.finish(2)
        self.assertEqual(self.poll(600), [])

    def test_accept_delayed_commit_once_across_scan_gap(self):
        self.poll()
        self.step(1, 15, 3, 0, 1)
        self.finish(1)
        self.assertEqual(self.poll(1), [])  # commit between sampling the clock and querying
        self.assertEqual(self.poll(2), [('sample', 'done', self.start + 1.25, '')])
        self.assertEqual(self.poll(3, files={}), [])
        self.con.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        self.assertEqual(self.poll(4), [])

    def test_no_sidecars_when_app_closed_and_no_work_when_schema_unknown(self):
        self.poll()
        self.step(1, 14, 3, 0)
        self.con.close()
        unknown = self.db.with_name('unknown.db')
        with sqlite3.connect(unknown, isolation_level=None) as tmp:
            tmp.execute('CREATE TABLE unrelated(dummy)')
        tmp.close()
        self.assertEqual(self.poll(1), [])
        self.assertEqual(list(self.db.parent.glob('*.db-*')), [])
        with patch('sqlite3.connect', side_effect=AssertionError):
            self.assertEqual(self.poll(2), [])

    def test_no_false_completion_on_tool_auto_continue_or_error(self):
        self.poll()
        self.step(15, 15, 3, 0, 1)
        for t, (idx, reason, extra) in enumerate([
            (14, 4, b''), (15, 4, field(4, 1)), (15, 1, b''), (15, 2, b'')
        ], start=2):
            self.finish(idx, reason, extra)
            self.assertNotIn('done', [event[1] for event in self.poll(t)])
        self.step(16, 132, 3, 5, 6)
        self.finish(16)
        self.assertNotIn('done', [event[1] for event in self.poll(7)])

    def test_question_requires_waiting_and_specific_step_type(self):
        self.poll()
        self.step(2, 132, 9, 0)
        self.assertEqual(self.poll(1), [])
        self.step(3, 138, 9, 1)
        self.assertEqual(self.poll(2), [('sample', 'ask', self.start + 1.25, '')])
        self.assertEqual(self.poll(3), [])
        self.step(3, 138, 3, 1, 3)
        self.assertEqual([s[1] for s in self.poll(4)], ['answer'])
        self.step(4, 138, 9, 4)
        self.assertEqual([s[1] for s in self.poll(5)], ['ask'])
        self.step(4, 138, 6, 4)
        self.assertEqual([s[1] for s in self.poll(6)], ['cancel'])

    def test_approval_uses_only_field_headers(self):
        class HeadersOnly(io.BytesIO):
            def __len__(self):
                return len(self.getvalue())
            def read(self, n=-1):
                if n != 1 or self.getvalue()[self.tell()] == 0xff:
                    raise AssertionError('attempted to read body')
                return super().read(n)

        body = b'\xff' * 32768
        for variant in (3, 19, 21, 23):
            data = (field(1, 132) + field(4, 9) + field(5, body) + field(133, body)
                    + field(56, field(variant, body)) + field(140, body))
            self.assertTrue(_approval(HeadersOnly(data), 132, 9))

    def test_permission_badge_once_and_immediate_resume(self):
        self.con.execute('ALTER TABLE steps ADD COLUMN step_payload BLOB')
        self.activity(0)
        self.tool(2, 2)
        self.assertFalse(self.activity(1))
        self.tool(2, 9, 21)
        pending = self.activity(2)
        self.assertEqual((pending['waiting'], pending['running']), (1, 0))
        self.assertTrue(pending['details'][0].startswith('待授权'))
        self.assertNotIn('PRIVATE', str(pending))
        self.con.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        self.assertEqual(self.activity(3)['askId'], pending['askId'])
        self.tool(2, 2, extra=field(147, field(1, field(21, b'PRIVATE'))))
        resumed = self.activity(4)
        self.assertEqual((resumed['waiting'], resumed['running']), (0, 1))
        self.tool(2, 9, 21)
        self.assertNotEqual(self.activity(5)['askId'], pending['askId'])
        self.tool(2, 6)
        self.assertFalse(self.activity(6))

    def test_approval_parallel_to_question_and_later_steps(self):
        self.con.execute('ALTER TABLE steps ADD COLUMN step_payload BLOB')
        self.activity(0)
        self.tool(1, 9, 3)
        self.step(2, 138, 9, 1)
        self.assertTrue(self.activity(2)['details'][0].startswith('待授权'))
        self.step(2, 138, 3, 1, 2)
        self.assertEqual(self.activity(3)['waiting'], 1)
        for idx in range(3, 30):
            self.step(idx, 132, 3, 3)
        self.assertEqual(self.activity(4)['waiting'], 1)
        self.tool(1, 3)
        self.step(30, 15, 3, 4, 5)
        self.finish(30)
        completed = self.activity(6)
        self.assertEqual((completed['waiting'], completed['completed']), (0, 1))

    def test_non_approval_and_malformed_requests_are_ignored(self):
        self.con.execute('ALTER TABLE steps ADD COLUMN step_payload BLOB')
        self.activity(0)
        self.tool(1, 9)
        self.tool(2, 3, 21)
        self.tool(3, 9, 22)
        self.tool(4, 9, extra=field(147, field(1, field(21, b'PRIVATE'))))
        self.tool(5, 9, extra=field(56, b'\xaa\x01\xf0\x01'))
        self.tool(6, 9, extra=field(56, b'\x80'))
        self.assertFalse(self.activity(1))

    def test_permission_reaches_live_meter_without_tokens_or_repeat_sound(self):
        self.con.execute('ALTER TABLE steps ADD COLUMN step_payload BLOB')
        now = self.start
        meter = LiveUsage(self.root, roots={'Antigravity': [self.root]},
                          clock=lambda: now, monotonic=lambda: now)
        self.addCleanup(meter.stop)
        self.assertFalse(meter.sample()['activity'])
        self.tool(1, 9, 21)
        now += 1
        frame = meter.sample()
        self.assertEqual(frame['points'][-1]['tokens'], 0)
        self.assertIn('askId', frame['activity']['Antigravity'])
        self.assertNotIn('PRIVATE', str(frame))
        self.assertNotIn('approval:', str(frame))
        now += 5
        waiting = meter.sample()['activity']['Antigravity']
        self.assertEqual(waiting['waiting'], 1)
        self.assertNotIn('askId', waiting)
        self.tool(1, 3)
        now += 1
        self.assertEqual(meter.sample()['activity']['Antigravity']['waiting'], 0)

    def test_partial_data_and_different_schema_are_ignored(self):
        self.poll()
        self.step(1, 15, 3, 0, 1)
        self.con.execute('INSERT INTO executor_metadata(data) VALUES(?)', (b'\x08\x04\x10\x80',))
        self.assertNotIn('done', [event[1] for event in self.poll(2)])
        self.con.execute('UPDATE steps SET metadata=?', (b'\x0a\x80',))
        self.finish(1)
        self.assertEqual(self.poll(3), [])
        self.con.execute('DROP TABLE executor_metadata')
        self.step(2, 14, 3, 3)
        self.assertEqual(self.poll(4), [])
        self.con.close()
        self.db.unlink()
        self.assertEqual(self.poll(5), [])


if __name__ == '__main__':
    unittest.main()
