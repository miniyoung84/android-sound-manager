"""Helpers shared by the window's tabs."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QMessageBox, QTableWidget, QWidget

from .. import adb
from ..audio import AudioError
from ..backup import BackupError
from ..companion import CompanionError
from ..library import LibraryError
from ..tools import ToolNotFoundError
from ..youtube import YoutubeError

if TYPE_CHECKING:
    from .main_window import MainWindow

AUDIO_EXTENSIONS = (".mp3", ".ogg", ".m4a", ".wav", ".opus", ".flac", ".aac")


def human_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"


def escape(text: str) -> str:
    """Escape text for a rich-text QLabel (names come from the phone)."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def message(parent, title: str, text: str, ask: bool = False, icon=None) -> bool:
    """Message box that always renders *text* as plain text (it may contain phone data).

    With ask=True it is a Yes/Cancel question whose default (Enter) is Cancel.
    """
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(text)
    if ask:
        box.setIcon(QMessageBox.Icon.Question)
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
    else:
        box.setIcon(icon or QMessageBox.Icon.Information)
    return box.exec() == QMessageBox.StandardButton.Yes


def error_text(exc: BaseException) -> str:
    if isinstance(
        exc,
        (
            adb.AdbError,
            AudioError,
            YoutubeError,
            ToolNotFoundError,
            CompanionError,
            BackupError,
            LibraryError,
            OSError,
        ),
    ):
        return str(exc)
    return f"{type(exc).__name__}: {exc}"


ALL_FOLDERS = "All folders"
TOP_LEVEL = "Top level"


class FolderFilter(QComboBox):
    """Picks which folder a sound list shows: every folder, the top level, or one subfolder
    (with everything in the folders inside it).

    folder() is None for "All folders", "" for the top level, else the subfolder ("A/B").
    """

    def __init__(self):
        super().__init__()
        self.setMinimumWidth(220)
        self.setToolTip("Show the sounds in one folder and the folders inside it")
        self.set_folders([])

    def folder(self) -> str | None:
        return self.currentData()

    def set_folders(self, folders: list[str]) -> None:
        """Offer *folders* (and the folders above them), keeping the current choice if it still
        exists. Emits no signal."""
        current = self.currentData() if self.count() else None
        self.blockSignals(True)
        self.clear()
        self.addItem(ALL_FOLDERS, None)
        if folders:
            self.addItem(TOP_LEVEL, "")
            for f in with_parents(folders):
                self.addItem(folder_label(f), f)
        i = self.findData(current) if current is not None else 0
        self.setCurrentIndex(max(i, 0))
        self.blockSignals(False)

    def target(self) -> str:
        """Where new sounds go: the folder shown, or the top level when showing all."""
        return self.folder() or ""


def folder_label(folder: str) -> str:
    return adb.display_name(folder).replace("/", "  ›  ")


def _folder_sort_key(folder: str) -> list[str]:
    # Part by part, so "A/B" stays right under "A" (a plain sort would put "A B" between them).
    return [part.casefold() for part in folder.split("/")]


def with_parents(folders) -> list[str]:
    """*folders* plus every folder above them ("A/B" adds "A"), sorted as a tree."""
    out = set()
    for folder in folders:
        parts = folder.split("/")
        out.update("/".join(parts[:i]) for i in range(1, len(parts) + 1))
    out.discard("")
    return sorted(out, key=_folder_sort_key)


def in_folder(subfolder: str, shown: str | None) -> bool:
    """Whether a sound in *subfolder* is listed when the filter shows *shown*: None shows
    everything, "" only the top level, and a folder also shows the folders inside it."""
    if shown is None:
        return True
    if shown == "":
        return subfolder == ""
    return subfolder == shown or subfolder.startswith(shown + "/")


def summarize(lines: list[str], limit: int = 12) -> str:
    shown = lines[:limit]
    if len(lines) > limit:
        shown.append(f"… and {len(lines) - limit} more")
    return "\n".join(shown)


class DropTable(QTableWidget):
    """Table that accepts local files and folders (zip files included) dragged in from
    Explorer."""

    files_dropped = Signal(list)

    def __init__(self, rows: int, cols: int):
        super().__init__(rows, cols)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragDropMode(QTableWidget.DragDropMode.DropOnly)

    @staticmethod
    def _local_files(event) -> list[str]:
        data = event.mimeData()
        urls = data.urls() if data.hasUrls() else []
        paths = [Path(u.toLocalFile()) for u in urls if u.isLocalFile()]
        return [str(p) for p in paths if p.is_file() or p.is_dir()]

    def dragEnterEvent(self, event):
        if self.acceptDrops() and self._local_files(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        files = self._local_files(event) if self.acceptDrops() else []
        if files:
            event.acceptProposedAction()
            self.files_dropped.emit(files)
        else:
            event.ignore()


class PhonePanel(QWidget):
    """Base for tabs that act on the selected phone in the background.

    While a task runs, the panel's action widgets are disabled so the same action can't be
    queued twice, and results are delivered back on the UI thread.
    """

    def __init__(self, main: MainWindow):
        super().__init__()
        self.main = main
        self.action_widgets: list[QWidget] = []
        self._busy = False

    def has_undo(self) -> bool:
        return False

    def undo_widget(self) -> QWidget | None:
        return None

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        enabled = self.main.device() is not None and not busy
        for w in self.action_widgets:
            w.setEnabled(enabled)
        if (undo := self.undo_widget()) is not None:
            undo.setEnabled(enabled and self.has_undo())

    def run(
        self,
        fn: Callable[[], Any],
        on_done: Callable[[Any], None] | None = None,
        on_error: Callable[[BaseException], None] | None = None,
        label: str | None = "work on the phone",
    ) -> None:
        """Run *fn* in the background with this panel's actions disabled meanwhile.

        *label* names it if the user closes the app while it runs (None for plain reads,
        which are simply dropped)."""
        self.set_busy(True)

        def done(result):
            self.set_busy(False)
            if on_done:
                on_done(result)

        def failed(exc):
            self.set_busy(False)
            self.main.show_error(exc)
            if on_error:  # runs last so its more specific status message wins
                on_error(exc)

        self.main.runner.submit(fn, done, failed, label=label)

    def refresh(self) -> None:  # pragma: no cover - overridden
        raise NotImplementedError
