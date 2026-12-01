"""Consistent SQLite backups, including committed data still in the WAL."""
from contextlib import closing
from datetime import datetime
import logging
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import uuid

LOGGER = logging.getLogger(__name__)
DAILY_NAME = re.compile(r"^termo-(\d{4}-\d{2}-\d{2})\.sqlite3$")


def _make_snapshot(database, destination):
    database = Path(database).resolve()
    destination = Path(destination)
    if not database.is_file():
        raise FileNotFoundError(f"Database does not exist: {database}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".termo-backup-", suffix=".tmp", dir=destination.parent)
    os.close(fd)
    temp = Path(temp_name)
    try:
        # The online backup API takes a coherent snapshot while the application is running;
        # copying only the .sqlite3 file would omit uncheckpointed WAL transactions.
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=15)) as source:
            with closing(sqlite3.connect(str(temp), timeout=15)) as target:
                source.backup(target)
                result = target.execute("PRAGMA quick_check").fetchall()
                if result != [("ok",)]:
                    raise RuntimeError(f"SQLite backup integrity check failed: {result}")
        try:
            temp.chmod(0o600)
        except OSError:
            pass
        with temp.open("r+b") as file:
            os.fsync(file.fileno())
        os.replace(temp, destination)
    finally:
        temp.unlink(missing_ok=True)
    return destination


def prune_daily_backups(backup_dir, retention):
    backup_dir = Path(backup_dir)
    daily = sorted((path for path in backup_dir.iterdir() if path.is_file() and DAILY_NAME.fullmatch(path.name)),
                   key=lambda path: path.name, reverse=True)
    for path in daily[retention:]:
        path.unlink()


def backup_due(database, backup_dir, backup_time, retention, now=None):
    """Create at most one daily snapshot; catch up after downtime when started after the due time."""
    now = now or datetime.now().astimezone()
    if (now.hour, now.minute) < (backup_time.hour, backup_time.minute):
        return None
    backup_dir = Path(backup_dir)
    destination = backup_dir / f"termo-{now.date().isoformat()}.sqlite3"
    if destination.exists():
        return None
    _make_snapshot(database, destination)
    prune_daily_backups(backup_dir, retention)
    LOGGER.info("Daily backup created: %s", destination)
    return destination


def backup_now(database, backup_dir, now=None):
    """Manual backups do not overwrite daily or earlier manual snapshots."""
    now = now or datetime.now().astimezone()
    destination = Path(backup_dir) / f"termo-manual-{now:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}.sqlite3"
    return _make_snapshot(database, destination)


class BackupScheduler:
    def __init__(self, database, backup_dir, backup_time, retention, poll_seconds=30):
        self.database = database
        self.backup_dir = backup_dir
        self.backup_time = backup_time
        self.retention = retention
        self.poll_seconds = poll_seconds
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, name="termo-backup", daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread.is_alive():
            self.thread.join(timeout=20)

    def _run(self):
        while not self.stop_event.is_set():
            try:
                backup_due(self.database, self.backup_dir, self.backup_time, self.retention)
            except Exception:
                # Keep retrying; do not let a full disk or permission problem kill the server.
                LOGGER.exception("Daily backup failed; will retry")
            self.stop_event.wait(self.poll_seconds)
