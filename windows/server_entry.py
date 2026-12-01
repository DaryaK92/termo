"""Entry point frozen into the Windows server executable by PyInstaller."""
import sys
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.windows_config import configure_environment, data_directory, initialize


def main():
    if sys.argv[1:] == ["--initialize"]:
        initialize()
        print(f"Windows server configured: {data_directory()}")
        return 0
    configure_environment()
    if len(sys.argv) > 1 and sys.argv[1] == "--restore":
        del sys.argv[1]
        from server.restore import main as restore_main
        return restore_main()
    from server.__main__ import main as server_main
    return server_main()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"Windows server error: {exc}", file=sys.stderr)
        raise SystemExit(1)
