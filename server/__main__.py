import argparse
import logging
import os
import signal
import sys
import threading

from .backup import BackupScheduler, backup_now
from .config import Config
from .http import CatalogServer
from .store import Store


def main():
    parser = argparse.ArgumentParser(description="Термо: сервер общего каталога")
    parser.add_argument("--backup-now", action="store_true", help="Create a separate manual backup of an existing database")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        config = Config.from_env(require_key=not args.backup_now)
        if args.backup_now:
            print(backup_now(config.database, config.backup_dir))
            return 0
        store = Store(config.database)
        store.initialize()
        httpd = CatalogServer((config.host, config.port), store, config.access_key,
                              allow_iframe=os.environ.get("TERMO_ALLOW_IFRAME") == "1")
        scheduler = BackupScheduler(config.database, config.backup_dir, config.backup_time, config.backup_retention)
        scheduler.start()
        logging.info("Server listening on %s:%s; database: %s; daily backup at %s server local time",
                     config.host, config.port, config.database, config.backup_time.strftime("%H:%M"))

        def stop(_signum, _frame):
            threading.Thread(target=httpd.shutdown, daemon=True).start()

        signal.signal(signal.SIGTERM, stop)
        try:
            httpd.serve_forever(poll_interval=0.5)
        except KeyboardInterrupt:
            pass
        finally:
            httpd.server_close()
            scheduler.stop()
        return 0
    except (ValueError, OSError, RuntimeError) as exc:
        logging.error("Cannot start: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
