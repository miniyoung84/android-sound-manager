"""Entry point: `python -m soundmanager`, the `soundmanager` command, or the desktop shortcut."""

from __future__ import annotations

import logging
import logging.handlers
import os
import sys
import traceback
from pathlib import Path

# Must match the AppUserModelID written into the shortcuts (scripts/install_shortcuts.ps1) so
# Windows groups the window under our icon and taskbar pinning relaunches the app correctly.
APP_ID = "ChaseChoi.AndroidSoundManager"
ASSETS = Path(__file__).resolve().parent / "assets"
LOG_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "AndroidSoundManager"

log = logging.getLogger("soundmanager")


LOG_BYTES = 1024 * 1024  # app.log is rotated at this size...
LOG_BACKUPS = 3  # ...keeping app.log.1 to app.log.3


def _setup_logging() -> Path:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_file = LOG_DIR / "app.log"
    handler = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=LOG_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8"
    )
    logging.basicConfig(
        handlers=[handler],
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    return log_file


def single_instance_lock(path: Path):
    """Take the lock that keeps a second copy of the app from running; None if one already is.

    Two copies would share the disconnect journal, and one's cleanup on reconnect could remove
    the other's upload in progress. The returned QLockFile must be kept until the app exits. A
    lock left behind by a crash is noticed (its process is gone) and taken over.
    """
    from PySide6.QtCore import QLockFile

    path.parent.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(path))
    lock.setStaleLockTime(0)  # stale only when its process is gone, never because it's old
    return lock if lock.tryLock(0) else None


def _set_windows_app_id() -> None:
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)


def main() -> int:
    log_file = _setup_logging()
    _set_windows_app_id()

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox

    from .ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("Sound Manager by The Bakery")
    icon_path = ASSETS / "icon.ico"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    # With no console (pythonw / shortcut), unhandled errors would vanish. Log and show them.
    def excepthook(exc_type, exc, tb):
        details = "".join(traceback.format_exception(exc_type, exc, tb))
        log.error("Unhandled exception:\n%s", details)
        QMessageBox.critical(
            None, "Unexpected error", f"{exc}\n\nDetails were saved to:\n{log_file}"
        )

    sys.excepthook = excepthook

    lock = single_instance_lock(LOG_DIR / "app.lock")
    if lock is None:
        QMessageBox.information(
            None,
            "Sound Manager",
            "Sound Manager is already open. Switch to it from the taskbar.",
        )
        return 1

    log.info("Starting Android Sound Manager")
    window = MainWindow()
    window.show()
    try:
        return app.exec()
    finally:
        lock.unlock()


if __name__ == "__main__":
    sys.exit(main())
