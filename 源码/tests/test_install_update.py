import hashlib
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from install_update import _extract, cleanup_finished, stage_location, PROGRAM, STAGE_PREFIX, WORKER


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

    def test_follow_the_package_version_even_if_original_folder_is_older(self):
        old = self.root / "V1.2.0"
        self.assertEqual(stage_location(old / PROGRAM, old / "数据", "1.5.3"),
                         (self.root, STAGE_PREFIX + "V1.5.3-", "V1.2.0"))
        (self.root / "V1.5.3").mkdir()
        with self.assertRaises(FileExistsError):
            stage_location(old / PROGRAM, old / "数据", "1.5.3")

    def test_custom_installations_keep_their_location(self):
        for name, exe, data in [("工作 台", PROGRAM, "数据"), ("V1.2.0", "自定义.exe", "数据"),
                                ("V1.2.0", PROGRAM, "账本"), ("V1.5.3", PROGRAM, "数据")]:
            root = self.root / name
            self.assertEqual(stage_location(root / exe, root / data, "1.5.3"), (root, STAGE_PREFIX, ""))

    def test_sibling_stage_only_cleaned_by_its_owner_after_commit(self):
        root = self.root / "V1.5.3"
        root.mkdir()
        stage = self.root / (STAGE_PREFIX + "V1.5.3-test")
        stage.mkdir()
        (stage / WORKER).write_bytes(b"worker")
        for marker in ("1", "V1.2.0", ""):
            (stage / "finished").write_text(marker, encoding="utf8")
            cleanup_finished(root)
            self.assertTrue(stage.exists())
        (stage / "finished").write_text("V1.5.3", encoding="utf8")
        (stage / "backup").touch()
        cleanup_finished(root)
        self.assertTrue(stage.exists())
        (stage / "backup").unlink()
        cleanup_finished(root)
        self.assertFalse(stage.exists())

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
