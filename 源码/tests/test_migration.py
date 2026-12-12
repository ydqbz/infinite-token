import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import migration


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.base = root / "V1.0.1"
        self.target = self.base / "数据"
        self.original = root / "V1.0.0" / "数据"
        self.original.mkdir(parents=True)
        self.target.mkdir(parents=True)
        self.db = self.original / "usage.sqlite3"

    def start_database(self):
        db = sqlite3.connect(self.db)
        self.addCleanup(db.close)
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
            CREATE TABLE events(source,uid,day,model,project,session,tokens,company,cost,payload, PRIMARY KEY(source,uid));
            CREATE TABLE files(source,path,size,mtime,error, PRIMARY KEY(source,path));
            CREATE TABLE notes(source PRIMARY KEY,nfiles,note);
            CREATE TABLE meta(k PRIMARY KEY,v);
            INSERT INTO meta VALUES ('retained','yes');
        """)
        db.commit()
        return db

    def install(self):
        return migration.install_previous(self.base, self.target)

    def test_wal_backup_keeps_existing_files_and_skips_instance_artifacts(self):
        db = self.start_database()
        db.execute("INSERT INTO meta VALUES('wal','visible')")
        db.commit()
        for rel in ("price-catalog.json", "price-history/2026-12-09.json", "导入/demo.csv",
                    "导入/ignore.txt", "instance.json", "instance.lock"):
            path = self.original/rel
            path.parent.mkdir(exist_ok=True)
            path.write_text("old", encoding="utf-8")
        cached = self.target/"price-catalog.json"
        cached.write_text("keep", encoding="utf-8")
        self.assertTrue(self.install())
        with closing(sqlite3.connect(self.target/"usage.sqlite3")) as new:
            self.assertEqual(new.execute("SELECT v FROM meta WHERE k='wal'").fetchone(), ("visible",))
        self.assertEqual(cached.read_text(), "keep")
        self.assertTrue((self.target/"导入"/"demo.csv").exists())
        self.assertTrue((self.target/"price-history"/"2026-12-09.json").exists())
        for rel in ("导入/ignore.txt", "instance.lock", "instance.json"):
            self.assertFalse((self.target/rel).exists())
        self.assertFalse(self.install())

    def test_csv_corrections_keep_original_timestamps_when_copied_in_reverse_order(self):
        self.start_database()
        imports = self.original / "导入"
        imports.mkdir()
        for name, stamp in (("a-correction.csv", 1_790_000_002), ("z-original.csv", 1_790_000_001)):
            path = imports / name
            path.write_text(name, encoding="utf-8")
            os.utime(path, (stamp, stamp))
        self.assertTrue(self.install())
        for path in imports.glob("*.csv"):
            migrated = self.target / "导入" / path.name
            self.assertEqual(migrated.stat().st_mtime_ns, path.stat().st_mtime_ns)

    def test_unknown_schema_or_non_database_is_never_published(self):
        self.db.write_bytes(b"not a sqlite database"*10)
        self.assertFalse(self.install())
        self.assertFalse((self.target/"usage.sqlite3").exists())
        self.db.unlink()
        with closing(sqlite3.connect(self.db)) as old:
            old.execute("CREATE TABLE events(source,uid)")
        self.assertFalse(self.install())
        self.assertFalse((self.target/"usage.sqlite3").exists())

    def test_110_prefers_latest_ledger_and_keeps_101_files_layout(self):
        old = self.start_database()
        latest_dir = self.original.parent.parent / "V1.0.1" / "数据"
        latest = latest_dir / "usage.sqlite3"
        with closing(sqlite3.connect(latest)) as db:
            old.backup(db)
            db.execute("ALTER TABLE files ADD COLUMN present INTEGER NOT NULL DEFAULT 1")
            db.execute("INSERT INTO meta VALUES('format_101','1')")
            db.commit()
        new = self.original.parent.parent / "V1.1.0"
        self.assertTrue(migration.install_previous(new,new/"数据"))
        with closing(sqlite3.connect(new/"数据"/"usage.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT v FROM meta WHERE k='format_101'").fetchone(),('1',))

    def test_copy_failure_prevents_publication_and_can_retry(self):
        self.start_database()
        (self.original/"price-catalog.json").write_text("{}")
        with patch.object(migration.shutil, "copyfile", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                self.install()
        self.assertEqual(list(self.target.iterdir()), [])
        self.assertTrue(self.install())

    def test_manual_120_upgrade_preserves_110_settings(self):
        old = self.start_database()
        root = self.base.parent
        source = root/"V1.1.0"/"数据"
        source.mkdir(parents=True)
        with closing(sqlite3.connect(source/"usage.sqlite3")) as db:
            old.backup(db)
        (source/"interface.json").write_text('{"pageSize":28}')
        (source/"source-roots.json").write_text('{"Custom":[]}')
        base = root/"V1.2.0"
        dest = base/"数据"
        self.assertTrue(migration.install_previous(base,dest))
        self.assertEqual(json.loads((dest/"interface.json").read_text()), {"pageSize":28})
        self.assertEqual(json.loads((dest/"source-roots.json").read_text()), {"Custom":[]})

    def test_legacy_parent_headers_and_delta_keys(self):
        path = self.target/"session.jsonl"
        records = []
        def add(kind, payload, index):
            records.append(dict(type=kind, payload=payload, timestamp=f"2026-11-20T12:00:{index:02d}Z"))
        def count(index, total):
            add("event_msg", dict(type="token_count", info={"total_token_usage":{"total_tokens":total}}), index)
        add("session_meta", {"id":"child","forked_from_id":"parent","timestamp":"2026-11-20T12:00:03Z"}, 0)
        count(1, 1)
        add("session_meta", {"id":"old-parent-header"}, 2)
        count(3, 2)
        count(4, 2)
        add("turn_context", {"turn_id":"t1"}, 5)
        count(6, 4)
        path.write_text("\n".join(map(json.dumps, records))+"\n", encoding="utf-8")
        ids = []
        for owner, sec, total in (("parent",1,1),("old-parent-header",3,2),("t1",6,4)):
            parts = ("codex", owner, f"2026-11-20T12:00:{sec:02d}+00:00", [("total_tokens",total)])
            ids.append(hashlib.sha256(json.dumps(parts,separators=(",",":")).encode()).hexdigest())
        self.assertEqual(list(migration.old_codex_ids(path)), ids)


if __name__ == "__main__":
    unittest.main()
