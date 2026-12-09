import hashlib
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from install_update import _extract, cleanup_finished, PROGRAM, STAGE_PREFIX, WORKER


class PortableInstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.stage = self.root / (STAGE_PREFIX + "test")
        self.stage.mkdir()
        self.archive = self.root / "release.zip"

    def make_package(self, items):
        with ZipFile(self.archive, "w") as package:
            for name, value in items:
                package.writestr(name, value)
        return hashlib.sha256(self.archive.read_bytes()).hexdigest()

    def test_verified_payload(self):
        digest = self.make_package([(PROGRAM, b"MZ-demo"), ("LICENSE", b"demo")])
        _extract(self.archive, digest, self.stage)
        self.assertEqual((self.stage / PROGRAM).read_bytes(), b"MZ-demo")

    def test_bad_digest_writes_nothing(self):
        self.make_package([(PROGRAM, b"MZ-demo")])
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            _extract(self.archive, "0" * 64, self.stage)
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_unsafe_paths_and_data_never_extracted(self):
        for unsafe in ("../test", "数据/settings.json", "license", "d:/sample", "bad.exe"):
            with self.subTest(unsafe=unsafe):
                digest = self.make_package([(PROGRAM, b"MZ-demo"), (unsafe, b"demo")])
                with self.assertRaisesRegex(ValueError, "文件清单"):
                    _extract(self.archive, digest, self.stage)
                self.assertEqual(list(self.stage.iterdir()), [])

    def test_cleanup_preserves_backups_and_active_transactions(self):
        (self.stage / WORKER).write_bytes(b"worker")
        cleanup_finished(self.root)
        self.assertTrue(self.stage.exists())
        (self.stage / "finished").touch()
        (self.stage / "old.exe").write_bytes(b"backup")
        cleanup_finished(self.root)
        self.assertTrue(self.stage.exists())
        (self.stage / "old.exe").unlink()
        cleanup_finished(self.root)
        self.assertFalse(self.stage.exists())
