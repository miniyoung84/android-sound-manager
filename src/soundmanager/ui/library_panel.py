"""Library tab: sounds on the PC. Import from YouTube or video/audio files, preview, send to phone.

Works without a phone; only "Send to phone" needs one.
"""

from __future__ import annotations

import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QFile, QObject, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import adb, audio, incoming, library, procs, youtube
from .common import (
    TOP_LEVEL,
    DropTable,
    FolderFilter,
    folder_label,
    human_size,
    in_folder,
    message,
    summarize,
)

if TYPE_CHECKING:
    from .main_window import MainWindow

IMPORT_FILTER = (
    "Audio, video or zip ("
    + " ".join(
        f"*{e}"
        for e in library.AUDIO_EXTENSIONS + library.VIDEO_EXTENSIONS + incoming.ZIP_EXTENSIONS
    )
    + ");;All files (*)"
)


class _Progress(QObject):
    """Carries download progress from the worker thread to the UI thread."""

    changed = Signal(float)


class LibraryPanel(QWidget):
    def __init__(
        self, main: MainWindow, directory: Path, durations: library.DurationCache | None = None
    ):
        super().__init__()
        self.main = main
        self.directory = directory
        self.durations = durations  # remembers sound lengths (None: this session only)
        self.all_items: list[library.LibraryItem] = []  # everything, subfolders included
        self.items: list[library.LibraryItem] = []  # the rows shown (the folder filter applied)
        self._cancel: threading.Event | None = None
        self._busy = False
        self._player = None
        self._audio_out = None
        self._progress = _Progress(self)

        # --- YouTube row
        self.url = QLineEdit()
        self.url.setPlaceholderText(
            "Paste a YouTube link (or another video site) and press Download"
        )
        self.url.returnPressed.connect(self.download)
        self.download_button = QPushButton("Download audio")
        self.download_button.clicked.connect(self.download)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.hide()
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setMaximumWidth(160)
        self.bar.hide()
        self._progress.changed.connect(lambda f: self.bar.setValue(int(f * 1000)))
        self.update_button = QPushButton("Update downloader")
        self.update_button.setToolTip(
            "Get the latest yt-dlp. Try this if YouTube downloads stop working."
        )
        self.update_button.clicked.connect(self.update_downloader)
        yt_row = QHBoxLayout()
        yt_row.addWidget(self.url, 1)
        yt_row.addWidget(self.download_button)
        yt_row.addWidget(self.bar)
        yt_row.addWidget(self.cancel_button)
        yt_row.addWidget(self.update_button)

        # --- actions row
        import_button = QPushButton("Import")
        import_button.setToolTip(
            "Add audio files, take the audio out of videos, or add a whole folder or zip file"
        )
        import_menu = QMenu(self)
        import_menu.addAction("Files (audio, video or zip)…", self.import_dialog)
        import_menu.addAction("A folder…", self.import_folder_dialog)
        import_button.setMenu(import_menu)
        self.play_button = QPushButton("▶ Play")
        self.play_button.clicked.connect(self.play)
        stop_button = QPushButton("■ Stop")
        stop_button.clicked.connect(self.stop)
        edit_button = QPushButton("Edit…")
        edit_button.setToolTip("Trim, fade, and adjust volume (saves a new copy)")
        edit_button.clicked.connect(self.edit)
        self.send_button = QPushButton("Send to phone")
        self.send_menu = QMenu(self)
        self.send_menu.aboutToShow.connect(self._build_send_menu)
        self.send_button.setMenu(self.send_menu)
        folder_button = QPushButton("Open folder")
        folder_button.clicked.connect(self.open_folder)
        trash_button = QPushButton("Move to Recycle Bin")
        trash_button.clicked.connect(self.trash)
        refresh_button = QPushButton("Refresh")
        refresh_button.clicked.connect(self.refresh)
        actions = QHBoxLayout()
        for w in (import_button, self.play_button, stop_button, edit_button, self.send_button):
            actions.addWidget(w)
        actions.addStretch()
        for w in (folder_button, trash_button, refresh_button):
            actions.addWidget(w)
        # --- folders row
        self.folder_filter = FolderFilter()
        self.folder_filter.currentIndexChanged.connect(lambda _: self._show_items())
        new_folder_button = QPushButton("New folder…")
        new_folder_button.setToolTip("Make a folder inside the one shown")
        new_folder_button.clicked.connect(self.new_folder)
        self.move_button = QPushButton("Move to folder")
        self.move_menu = QMenu(self)
        self.move_menu.aboutToShow.connect(self._build_move_menu)
        self.move_button.setMenu(self.move_menu)
        folders = QHBoxLayout()
        folders.addWidget(QLabel("Folder:"))
        folders.addWidget(self.folder_filter)
        folders.addWidget(new_folder_button)
        folders.addWidget(self.move_button)
        folders.addStretch()

        self.busy_widgets = [
            import_button,
            self.download_button,
            self.update_button,
            trash_button,
            refresh_button,
            new_folder_button,
            self.move_button,
        ]

        # --- table
        self.table = DropTable(0, 5)
        self.table.setHorizontalHeaderLabels(["Name", "Folder", "Length", "Size", "Added"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 460)
        self.table.setColumnWidth(1, 180)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.files_dropped.connect(self.import_paths)
        self.table.doubleClicked.connect(lambda _: self.play())

        hint = QLabel(
            f"{directory}  ·  drag audio or video files, folders or zip files here to import "
            "(into the folder shown)  ·  "
            "sounds sent to the phone go into a folder of the same name there  ·  "
            "only download audio you have the rights to use"
        )
        hint.setStyleSheet("color: gray;")
        hint.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addLayout(yt_row)
        layout.addLayout(actions)
        layout.addLayout(folders)
        layout.addWidget(self.table)
        layout.addWidget(hint)

    # ------------------------------------------------------------------ state

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for w in self.busy_widgets:
            w.setEnabled(not busy)
        self.table.setAcceptDrops(not busy)

    def _run(self, fn, on_done=None, on_error=None, label: str | None = None) -> None:
        """Run *fn* on the media thread; *label* names it if the app is closed meanwhile."""
        self._set_busy(True)

        def done(result):
            self._set_busy(False)
            if on_done:
                on_done(result)

        def failed(exc):
            self._set_busy(False)
            if on_error:
                on_error(exc)
            else:
                self.main.show_error(exc)

        on_start = None
        waiting = self.main.media_runner.waiting_text()
        if waiting and label:  # queued behind other work: say so until it starts
            before = self.main.statusBar().currentMessage()
            self.main.status(waiting, 0)

            def on_start():
                if before:
                    self.main.status(before, 0)
                else:
                    self.main.statusBar().clearMessage()

        self.main.media_runner.submit(fn, done, failed, label=label, on_start=on_start)

    def _selected(self) -> list[library.LibraryItem]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self.items[r] for r in rows if r < len(self.items)]

    # ------------------------------------------------------------------ listing

    def refresh(self, select: Path | None = None, show_folder: str | None = None) -> None:
        directory, durations = self.directory, self.durations

        def work():
            items = library.list_library(directory, cache=durations)
            return items, library.list_folders(directory)

        self._run(work, lambda result: self._populate(*result, select, show_folder))

    def _populate(self, items, folders, select=None, show_folder: str | None = None) -> None:
        self.all_items = items
        self.folder_filter.set_folders(folders)
        if show_folder is not None and (i := self.folder_filter.findData(show_folder)) >= 0:
            self.folder_filter.blockSignals(True)
            self.folder_filter.setCurrentIndex(i)
            self.folder_filter.blockSignals(False)
        self._show_items(select)

    def _show_items(self, select: Path | None = None) -> None:
        """Fill the table with the sounds in the folder the filter shows."""
        shown = self.folder_filter.folder()
        items = [it for it in self.all_items if in_folder(it.folder, shown)]
        self.items = items
        self.table.clearSelection()
        self.table.setRowCount(len(items))
        for row, it in enumerate(items):
            added = datetime.fromtimestamp(it.mtime).strftime("%Y-%m-%d %H:%M")
            values = (
                it.name,
                folder_label(it.folder),
                library.format_duration(it.duration),
                human_size(it.size),
                added,
            )
            for col, value in enumerate(values):
                self.table.setItem(row, col, QTableWidgetItem(value))
            if select is not None and it.path == select:
                self.table.selectRow(row)
                self.table.scrollToItem(self.table.item(row, 0))

    def target_folder(self) -> Path:
        """Where new sounds go: the folder shown (the top level when showing all)."""
        return library.folder_path(self.directory, self.folder_filter.target())

    # ------------------------------------------------------------------ folders

    def new_folder(self) -> None:
        if self._busy:
            return
        parent = self.folder_filter.target()
        where = f" inside “{folder_label(parent)}”" if parent else ""
        name, ok = QInputDialog.getText(self, "New folder", f"Name of the new folder{where}:")
        name = name.strip()
        if not ok or not name:
            return
        if not library.valid_folder_name(name):
            message(
                self,
                "New folder",
                "That name can't be used for a folder. Avoid \\ / : * ? \" < > | and names "
                "starting with a dot.",
            )
            return
        folder = f"{parent}/{name}" if parent else name
        if folder.count("/") + 1 > adb.MAX_SUBFOLDER_DEPTH:
            message(
                self,
                "New folder",
                f"Folders can be at most {adb.MAX_SUBFOLDER_DEPTH} levels deep.",
            )
            return
        try:
            library.make_folder(self.directory, folder)
        except (library.LibraryError, OSError) as exc:
            self.main.show_error(exc)
            return
        self.main.status(f"Made the folder {folder_label(folder)}.")
        self.refresh(show_folder=folder)

    def _build_move_menu(self) -> None:
        self.move_menu.clear()
        if not self._selected():
            self.move_menu.addAction("Select sounds in the list first").setEnabled(False)
            return
        self.move_menu.addAction(TOP_LEVEL, lambda: self.move_to(""))
        for folder in library.list_folders(self.directory):
            self.move_menu.addAction(folder_label(folder), lambda f=folder: self.move_to(f))

    def move_to(self, folder: str) -> None:
        selected = self._selected()
        if not selected or self._busy:
            return
        self.stop()  # release a file that is playing so it can be moved
        directory = self.directory
        moved: list[Path] = []

        def work():
            for it in selected:
                procs.check_cancelled()
                moved.append(library.move_to_folder(it.path, directory, folder))

        def done(_):
            where = folder_label(folder) if folder else "the top level"
            self.main.status(f"Moved {len(moved)} sound(s) to {where}.")
            self.refresh(select=moved[-1] if moved else None)

        def failed(exc):
            self.main.show_error(exc)
            self.refresh()

        self._run(work, done, failed, label="the move")

    # ------------------------------------------------------------------ import

    def download(self) -> None:
        if self._busy:
            return
        try:
            url = youtube.validate_url(self.url.text())
        except youtube.YoutubeError as exc:
            message(self, "Download", str(exc))
            return
        self._cancel = threading.Event()
        cancel, directory, progress = self._cancel, self.target_folder(), self._progress
        self.bar.setValue(0)
        self.bar.show()
        self.cancel_button.show()
        self.main.status("Downloading…", 0)

        def finish():
            self.bar.hide()
            self.cancel_button.hide()
            self._cancel = None

        def done(path: Path):
            finish()
            self.url.clear()
            self.main.status(f"Added {path.name} to the library.")
            self.refresh(select=path)

        def failed(exc):
            finish()
            if isinstance(exc, youtube.Cancelled):
                self.main.status("Download cancelled.")
                return
            self.main.statusBar().clearMessage()
            if isinstance(exc, youtube.YoutubeError):
                hint = "If downloads keep failing, try “Update downloader”."
                exc = youtube.YoutubeError(f"{exc}\n\n{hint}")
            self.main.show_error(exc)

        self._run(
            lambda: youtube.download_audio(
                url, directory, progress=progress.changed.emit, cancel=cancel
            ),
            done,
            failed,
            label="the download",
        )

    def update_downloader(self) -> None:
        if self._busy:
            return
        current = youtube.installed_version()
        question = (
            f"Update the YouTube downloader (yt-dlp {current}) to the latest version?\n\n"
            "This downloads it from the Python Package Index. The new version is used after "
            "you restart the app."
        )
        if not message(self, "Update downloader", question, ask=True):
            return
        self.main.status("Updating the downloader…", 0)

        def done(versions):
            old, new = versions
            if old == new:
                self.main.status(f"The downloader is already up to date ({new}).")
            else:
                self.main.status(f"Downloader updated {old} → {new}. Restart the app to use it.", 0)

        self._run(youtube.update_downloader, done, label="the downloader update")

    def cancel(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
            self.main.status("Cancelling…", 0)

    def import_dialog(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Import audio or video", "", IMPORT_FILTER)
        self.import_paths(paths)

    def import_folder_dialog(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Import a folder of sounds")
        if path:
            self.import_paths([path])

    def import_paths(self, paths: list[str]) -> None:
        """Import files, folders and zip files (into the folder shown). A folder or zip becomes
        a folder of the same name, keeping what's inside it in its subfolders."""
        if not paths or self._busy:
            return
        directory, target = self.directory, self.folder_filter.target()
        found = incoming.Found()
        added: list[Path] = []
        failed_files: list[str] = []

        def work():
            # Looking through big folders or zips takes a while: done here, not in the window.
            scan = incoming.find(paths, library.AUDIO_EXTENSIONS + library.VIDEO_EXTENSIONS)
            found.sources, found.skipped = scan.sources, scan.skipped
            if not found.sources:
                return
            with (
                tempfile.TemporaryDirectory(
                    prefix=incoming.TEMP_PREFIX, ignore_cleanup_errors=True
                ) as temp,
                incoming.Extractor(Path(temp)) as extract,
            ):
                for source in found.sources:
                    procs.check_cancelled()  # between files: each is either imported or not
                    folder = incoming.join_folder(target, source.folder)
                    try:
                        local = extract.local_file(source)
                    except incoming.Skip as exc:
                        failed_files.append(f"{incoming.clean_display(source.shown)}: {exc}")
                        continue
                    try:
                        name = None if source.loose else source.name  # the cleaned name
                        added.append(library.import_file(local, directory, folder, name))
                    except audio.AudioError as exc:
                        failed_files.append(f"{incoming.clean_display(source.shown)}: {exc}")
                    finally:
                        extract.discard(local)

        def report():
            left_out = found.skipped + failed_files
            if left_out and not added:
                message(self, "Nothing imported", summarize(left_out))
            elif left_out:
                message(
                    self,
                    "Import",
                    f"Imported {len(added)} file(s). These weren't:\n\n" + summarize(left_out),
                )

        def done(_):
            self.main.status(f"Imported {len(added)} file(s) into the library.")
            self.refresh(select=added[-1] if added else None)
            report()

        def failed(exc):
            self.main.show_error(exc)
            if added:
                self.refresh(select=added[-1])

        self.main.status("Importing…", 0)
        self._run(work, done, failed, label="the import")

    # ------------------------------------------------------------------ actions

    def _build_send_menu(self) -> None:
        self.send_menu.clear()
        selected = self._selected()
        if self.main.device() is None:
            self.send_menu.addAction("Connect your phone first").setEnabled(False)
            return
        if not selected:
            self.send_menu.addAction("Select sounds in the list first").setEnabled(False)
            return
        for name in adb.SOUND_FOLDERS:
            self.send_menu.addAction(f"To {name}", lambda n=name: self.send_to(n))
        if len(selected) == 1:
            self.send_menu.addSeparator()
            sub = self.send_menu.addMenu("Send and set as")
            self.main.add_set_on_phone_actions(sub, self.send_and_set)

    def send_and_set(self, panel, keys: list[str]) -> None:
        selected = self._selected()
        if len(selected) != 1:
            return
        item, dev = selected[0], self.main.device()
        if dev is not None and self.main.confirm_send_and_set(panel, keys, item.name):
            panel.send_and_set(item.path, keys, dev.phone_id)

    def send_to(self, folder: str) -> None:
        selected = self._selected()
        panel = self.main.folder_panel(folder)
        if not selected or panel is None:
            return
        panel.upload_paths([str(it.path) for it in selected])
        self.main.status(f"Sending {len(selected)} file(s) to the phone's {folder} folder…")

    def edit(self) -> None:
        from .editor_dialog import EditorDialog

        selected = self._selected()
        if not selected:
            message(self, "Edit", "Select a sound in the list first.")
            return
        self.stop()
        # The edited copy is saved next to the original, in the same folder.
        dialog = EditorDialog(self.main, selected[0].path, selected[0].path.parent, self)
        accepted = dialog.exec()  # the dialog deletes itself once closed
        saved = dialog.saved_path
        if accepted and saved is not None:
            self.main.status(f"Saved {saved.name} to the library.")
            self.refresh(select=saved)

    def open_folder(self) -> None:
        """Open the folder shown (the library itself when showing all) in Explorer."""
        folder = self.target_folder()
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def trash(self) -> None:
        selected = self._selected()
        if not selected:
            return
        names = "\n".join(it.name for it in selected)
        if not message(
            self, "Move to Recycle Bin", f"Move to the Recycle Bin?\n\n{names}", ask=True
        ):
            return
        self.stop()
        failed = [it.name for it in selected if not QFile.moveToTrash(str(it.path))]
        if failed:
            message(self, "Couldn't move", "These couldn't be moved:\n\n" + "\n".join(failed))
        self.refresh()

    # ------------------------------------------------------------------ preview

    def play(self) -> None:
        selected = self._selected()
        if not selected:
            return
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

        if self._player is None:
            self._player = QMediaPlayer(self)
            self._audio_out = QAudioOutput(self)
            self._player.setAudioOutput(self._audio_out)
        self._player.setSource(QUrl.fromLocalFile(str(selected[0].path)))
        self._player.play()
        self.main.status(f"Playing {selected[0].name}")

    def stop(self) -> None:
        if self._player is not None:
            self._player.stop()
            self._player.setSource(QUrl())  # release the file so it can be moved/deleted

    def shutdown(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
        self.stop()
