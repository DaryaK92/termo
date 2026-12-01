"""Configuration for the self-contained Windows server distribution."""
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile


CONFIG_NAME = "server.json"


def data_directory():
    override = os.environ.get("TERMO_WINDOWS_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    base = os.environ.get("PROGRAMDATA")
    if not base:
        raise RuntimeError("PROGRAMDATA is not set; Windows server data directory is unknown")
    return Path(base).resolve() / "TermoCatalog"


def restrict_directory(directory):
    """Only SYSTEM and local Administrators should read the shared key and database."""
    if os.name != "nt":
        directory.chmod(0o700)
        return
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    command = [str(Path(system_root) / "System32" / "icacls.exe"), str(directory),
               "/inheritance:r", "/grant:r", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F"]
    result = subprocess.run(command, capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError("Cannot secure the server data directory; run setup as an administrator")


def validate(config):
    if not isinstance(config, dict) or config.get("version") != 1:
        raise ValueError("Unsupported Windows server configuration")
    key = config.get("access_key")
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", key):
        raise ValueError("Invalid server access key")
    port = config.get("port")
    if isinstance(port, bool) or not isinstance(port, int) or not 1024 <= port <= 65535:
        raise ValueError("Invalid server port")
    value = config.get("backup_time")
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
        raise ValueError("Invalid daily backup time")
    retention = config.get("backup_retention")
    if isinstance(retention, bool) or not isinstance(retention, int) or not 1 <= retention <= 3650:
        raise ValueError("Invalid backup retention")
    return config


def initialize(directory=None):
    """Create a private configuration only once, preserving existing data and keys."""
    directory = Path(directory or data_directory()).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    restrict_directory(directory)
    config_path = directory / CONFIG_NAME
    if config_path.exists():
        return validate(json.loads(config_path.read_text(encoding="utf-8")))
    config = {"version": 1, "access_key": secrets.token_urlsafe(32), "port": 8000,
              "backup_time": "02:00", "backup_retention": 30}
    # Publish atomically and never silently replace a configuration created by another process.
    fd, temporary = tempfile.mkstemp(prefix=".server-config-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(config, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary, config_path)
        except FileExistsError:
            return validate(json.loads(config_path.read_text(encoding="utf-8")))
    finally:
        Path(temporary).unlink(missing_ok=True)
    return config


def configure_environment(directory=None):
    directory = Path(directory or data_directory()).resolve()
    config = validate(json.loads((directory / CONFIG_NAME).read_text(encoding="utf-8")))
    os.environ.update({
        "TERMO_HOST": "0.0.0.0",
        "TERMO_PORT": str(config["port"]),
        "TERMO_ACCESS_KEY": config["access_key"],
        "TERMO_DB_PATH": str(directory / "catalog.sqlite3"),
        "TERMO_BACKUP_DIR": str(directory / "backups"),
        "TERMO_BACKUP_TIME": config["backup_time"],
        "TERMO_BACKUP_RETENTION": str(config["backup_retention"]),
    })
    return config
