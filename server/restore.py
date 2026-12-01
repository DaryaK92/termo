"""Restore a checked backup with SQLite; stop the server before running this tool."""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

from .backup import backup_now
from .config import Config
from .store import SCHEMA_VERSION


def restore(backup, database, backup_dir):
    backup = Path(backup).expanduser().resolve()
    database = Path(database).expanduser().resolve()
    if backup == database or not backup.is_file():
        raise ValueError("Choose an existing backup file different from the database")
    with closing(sqlite3.connect(backup.as_uri() + "?mode=ro", uri=True, timeout=15)) as source:
        if source.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("Backup failed SQLite integrity check")
        version = source.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
        if not version or version[0] != SCHEMA_VERSION:
            raise ValueError("This backup has an unsupported schema version")
        source.execute("SELECT id, manufacturer_id, name FROM products LIMIT 1").fetchall()
        source.execute("SELECT id, name FROM manufacturers LIMIT 1").fetchall()
        database.parent.mkdir(parents=True, exist_ok=True)
        before = backup_now(database, backup_dir) if database.exists() else None
        # SQLite replaces the destination transactionally, handling any -wal/-shm files.
        with closing(sqlite3.connect(str(database), timeout=15)) as destination:
            source.backup(destination)
            if destination.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise ValueError("Restored database failed SQLite integrity check")
    return before


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", help="Path to a .sqlite3 backup")
    parser.add_argument("--yes-server-stopped", action="store_true", help="Confirm that all catalog server processes are stopped")
    args = parser.parse_args()
    if not args.yes_server_stopped:
        parser.error("Stop the server and pass --yes-server-stopped")
    try:
        config = Config.from_env(require_key=False)
        previous = restore(args.backup, config.database, config.backup_dir)
        if previous:
            print(f"Previous database saved to: {previous}")
        print(f"Restored: {config.database}")
        return 0
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(f"Restore failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
