from dataclasses import dataclass
from datetime import time
import os
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Config:
    host: str
    port: int
    database: Path
    backup_dir: Path
    backup_time: time
    backup_retention: int
    access_key: str

    @classmethod
    def from_env(cls, require_key=True):
        database = Path(os.environ.get("TERMO_DB_PATH", str(ROOT / "data" / "catalog.sqlite3"))).expanduser().resolve()
        backup_dir = Path(os.environ.get("TERMO_BACKUP_DIR", str(database.parent / "backups"))).expanduser().resolve()
        key = os.environ.get("TERMO_ACCESS_KEY", "")
        if require_key and not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", key):
            raise ValueError("TERMO_ACCESS_KEY must contain 16–128 ASCII letters, digits, '-' or '_'; generate a random key before starting the server")
        try:
            port = int(os.environ.get("TERMO_PORT", "8000"))
            retention = int(os.environ.get("TERMO_BACKUP_RETENTION", "30"))
        except ValueError as exc:
            raise ValueError("TERMO_PORT and TERMO_BACKUP_RETENTION must be integers") from exc
        if not 1 <= port <= 65535:
            raise ValueError("TERMO_PORT must be between 1 and 65535")
        if not 1 <= retention <= 3650:
            raise ValueError("TERMO_BACKUP_RETENTION must be between 1 and 3650")
        raw_time = os.environ.get("TERMO_BACKUP_TIME", "02:00")
        if not re.fullmatch(r"\d{2}:\d{2}", raw_time):
            raise ValueError("TERMO_BACKUP_TIME must be HH:MM")
        try:
            hour, minute = (int(part) for part in raw_time.split(":"))
            backup_time = time(hour, minute)
        except ValueError as exc:
            raise ValueError("TERMO_BACKUP_TIME must be a valid time in HH:MM format") from exc
        if backup_dir == database:
            raise ValueError("The backup directory must not be the database file")
        return cls(os.environ.get("TERMO_HOST", "127.0.0.1"), port, database, backup_dir, backup_time, retention, key)
