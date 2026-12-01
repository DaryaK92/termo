from contextlib import closing
from datetime import datetime, time, timedelta
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from server.backup import backup_due, backup_now
from server.restore import restore
from server.store import Store


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store(self.root / 'catalog.sqlite3')
        self.store.initialize()
        self.backups = self.root / 'backups'

    def test_snapshot_includes_committed_wal_during_active_connection(self):
        with self.store.connection() as active:
            active.execute('BEGIN IMMEDIATE')
            active.execute("INSERT INTO products (manufacturer_id, name) VALUES (1, 'WAL transaction')")
            active.commit()
            wal = Path(str(self.store.path) + '-wal')
            self.assertTrue(wal.exists() and wal.stat().st_size > 0)
            snapshot = backup_now(self.store.path, self.backups)
            with closing(sqlite3.connect(snapshot)) as copy:
                self.assertEqual(copy.execute("SELECT COUNT(*) FROM products WHERE name='WAL transaction'").fetchone()[0], 1)
                self.assertEqual(copy.execute('PRAGMA quick_check').fetchone()[0], 'ok')

    def test_schedule_catches_up_once_and_retains_only_daily_snapshots(self):
        now = datetime(2026, 1, 1, 1, 59)
        self.assertIsNone(backup_due(self.store.path, self.backups, time(2), 2, now))
        day1 = backup_due(self.store.path, self.backups, time(2), 2, now.replace(hour=9))
        self.assertTrue(day1.exists())
        self.assertIsNone(backup_due(self.store.path, self.backups, time(2), 2, now.replace(hour=12)))
        manual = backup_now(self.store.path, self.backups, now)
        other = self.backups / 'dont-delete.txt'
        other.write_text('keep')
        for day in (1, 2):
            backup_due(self.store.path, self.backups, time(2), 2, now.replace(hour=2) + timedelta(days=day))
        self.assertEqual(sorted(p.name for p in self.backups.glob('termo-2026-*.sqlite3')),
                         ['termo-2026-01-02.sqlite3', 'termo-2026-01-03.sqlite3'])
        self.assertTrue(manual.exists())
        self.assertTrue(other.exists())

    def test_restore_keeps_a_pre_restore_copy_and_existing_wal(self):
        snapshot = backup_now(self.store.path, self.backups)
        self.store.create_product({'manufacturer_id': 1, 'name': 'Added after backup'})
        self.assertEqual(self.store.summary()['products'], 487)
        previous = restore(snapshot, self.store.path, self.backups)
        self.assertTrue(previous.exists())
        self.assertEqual(self.store.summary()['products'], 486)
        with closing(sqlite3.connect(previous)) as copy:
            self.assertEqual(copy.execute('SELECT COUNT(*) FROM products').fetchone()[0], 487)
        self.store.initialize()
        self.assertEqual(self.store.summary()['products'], 486)

    def test_corrupt_or_missing_source_does_not_replace_database(self):
        broken = self.root / 'broken.sqlite3'
        broken.write_bytes(b'not a sqlite database')
        with self.assertRaises(sqlite3.DatabaseError): restore(broken, self.store.path, self.backups)
        with self.assertRaises(FileNotFoundError): backup_now(self.root / 'missing.sqlite3', self.backups)
        self.assertEqual(self.store.summary()['products'], 486)


if __name__ == '__main__': unittest.main()
