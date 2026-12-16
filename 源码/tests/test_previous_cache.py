import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED

from install_update import PROGRAM, cleanup_previous
from updates import RELEASES


class PreviousCacheTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cache = self.root / "更新缓存"
        self.notes = self.root / "更新说明"
        self.cache.mkdir()
        self.notes.mkdir()

    def archive(self, version, *, embedded=None, extra=False, product="Infinite Token"):
        path = self.cache / f"Infinite-Token-v{version}-Windows-x64.zip"
        resource = f"ProductName\0\0{product}\0ProductVersion\0{embedded or version}\0"
        header = b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\0\0"
        with ZipFile(path, "w", ZIP_DEFLATED) as package:
            package.writestr(PROGRAM, header + resource.encode("utf-16le"))
            for name in ("LICENSE", "第三方许可.txt", "版本说明.md"):
                package.writestr(name, "example")
            if extra:
                package.writestr("数据/notes.txt", "custom")
        return path

    def note(self, version, *, origin=RELEASES, **extra):
        path = self.notes / (version + ".json")
        item = dict(version=version, body="example", url=origin + "/tag/v" + version)
        path.write_text(json.dumps(dict(version=version, notes=[item], **extra)), encoding="utf-8")
        return path

    def test_clean_only_older_items_and_keep_current_future_and_userdata(self):
        old = [self.archive("1.9.9"), self.note("1.9.9"), self.note("1.2.0")]
        keep = [self.archive("1.10.0"), self.note("1.10.0"), self.archive("2.0.0"), self.note("1.10.1")]
        for name in ("usage.sqlite3", "desktop.json", "price-history/2026-12-16.json",
                     "更新缓存/downloading.part", "更新缓存/backup.zip", "更新说明/1.8.0.tmp"):
            path = self.root / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"custom")
            keep.append(path)
        self.assertCountEqual(cleanup_previous(self.root, "1.10.0"),
                              [f.relative_to(self.root).as_posix() for f in old])
        self.assertTrue(all(f.is_file() for f in keep))
        self.assertTrue(all(not f.exists() for f in old))
        self.assertEqual(cleanup_previous(self.root, "1.10.0"), [])

    def test_preserve_damaged_unknown_or_misnamed_files(self):
        files = [self.archive("1.0.0", embedded="2.0.0"), self.archive("1.0.1", extra=True),
                 self.archive("1.0.2", product="Another program"), self.note("1.0.3", origin="https://example.org"),
                 self.note("1.0.4", custom="personal"), self.note("1.0.5").rename(self.notes / "1.0.6.json"),
                 self.note("01.0.7"), self.note("1.0.8-preview"), self.archive("1.0.9"), self.note("1.0.10")]
        for path in files[-2:]:
            path.write_bytes(b"invalid")
        self.assertEqual(cleanup_previous(self.root, "1.5.3"), [])
        self.assertTrue(all(f.is_file() for f in files))

    def test_skip_reparse_points_and_hard_links(self):
        file, doc, linked = self.archive("1.0.0"), self.note("1.0.0"), self.note("1.1.0")
        (self.root / "backup.json").hardlink_to(linked)
        original = Path.lstat

        def info(path):
            if path in (self.cache, doc):
                return type("Reparse", (), {"st_file_attributes": stat.FILE_ATTRIBUTE_REPARSE_POINT})
            return original(path)

        with patch.object(Path, "lstat", info):
            self.assertEqual(cleanup_previous(self.root, "1.5.3"), [])
        self.assertTrue(all(f.is_file() for f in (file, doc, linked)))

    def test_invalid_version_or_busy_file_does_not_abort(self):
        file = self.archive("1.0.0")
        with patch.object(Path, "unlink", side_effect=PermissionError):
            self.assertEqual(cleanup_previous(self.root, "1.5.3"), [])
        for version in (None, "invalid", "1.5.3-preview", "v1.5.3"):
            self.assertEqual(cleanup_previous(self.root, version), [])
        self.assertTrue(file.exists())

    def test_keep_replacement_created_during_validation(self):
        doc = self.note("1.0.0")
        original = Path.read_text

        def replace(path, **kwargs):
            body = original(path, **kwargs)
            path.write_bytes(b"personal")
            return body

        with patch.object(Path, "read_text", replace):
            self.assertEqual(cleanup_previous(self.root, "1.5.3"), [])
        self.assertEqual(doc.read_bytes(), b"personal")
