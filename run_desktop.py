import sys

from platformdirs import user_log_path

if sys.stderr is None or sys.stdout is None:
    log_dir = user_log_path("GameImageHelper", appauthor=False, ensure_exists=True)
    log = (log_dir / "application.log").open("a", encoding="utf-8", buffering=1)
    if sys.stderr is None:
        sys.stderr = log
    if sys.stdout is None:
        sys.stdout = log

from game_image_helper.desktop import main

if __name__ == "__main__":
    raise SystemExit(main())
