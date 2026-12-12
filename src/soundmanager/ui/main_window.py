"""Main desktop window: pick a connected phone and manage its sounds and contact ringtones."""

from __future__ import annotations

import logging
import secrets
import tempfile
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path, PurePosixPath

from PySide6.QtCore import QStandardPaths, Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import adb, backup, companion, incoming, library, phone_sounds, procs, sound_links
from ..journal import Journal
from ..tools import tool_status
from .app_sounds_panel import AppSoundsPanel
from .common import (
    AUDIO_EXTENSIONS,
    DropTable,
    FolderFilter,
    PhonePanel,
    error_text,
    escape,
    folder_label,
    human_size,
    in_folder,
    message,
    summarize,
)
from .contacts_panel import ContactsPanel
from .library_panel import LibraryPanel
from .tasks import TaskRunner
from .wifi_dialog import WifiDialog

log = logging.getLogger(__name__)

AUDIO_FILTER = (
    "Audio or zip files ("
    + " ".join(f"*{e}" for e in AUDIO_EXTENSIONS + incoming.ZIP_EXTENSIONS)
    + ");;All files (*)"
)
DEFAULT_LIBRARY = library.DEFAULT_LIBRARY
DEVICE_POLL_MS = 2500
# On close, how long to wait for a running step (an upload, a setting) to finish before quitting.
STOP_WAIT_MS = 30000

# Phone folder tab -> sound type in phone_sounds.SOUND_KEYS, and its human name.
FOLDER_SOUND = {
    "Ringtones": ("ringtone", "ringtone"),
    "Notifications": ("notification", "notification sound"),
    "Alarms": ("alarm", "alarm"),
}

# Kept as module attributes so tests can stub the dialogs.
_message = message


def _slot_label(key: str, keys: list[str]) -> str:
    return "Default" if len(keys) == 1 else f"SIM {keys.index(key) + 1}"


def _documents_dir() -> Path:
    """The user's real Documents folder (Windows may have moved it, e.g. into OneDrive)."""
    path = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    return Path(path) if path else Path.home() / "Documents"


def _links_or_nothing(dev: adb.AdbDevice, paths: list[str]) -> dict[str, sound_links.SoundLinks]:
    """sound_links.find_links, but a failed lookup (other than a disconnect) only means the
    user isn't told what uses the files; it doesn't stop the delete or upload."""
    try:
        return sound_links.find_links(dev, paths) if paths else {}
    except adb.AdbError as exc:
        if adb.is_disconnect_error(exc):
            raise
        return {}


def _lost_links_text(lost: list[tuple[str, sound_links.SoundLinks]]) -> str:
    """Explain which defaults/contacts couldn't be moved to a replaced sound."""
    lines = [f"  {adb.display_name(name)}: {links.describe()}" for name, links in lost]
    return (
        "These may not have been moved to the new version of the sound (the phone disconnected, "
        "the app was closed, or the phone hadn't finished cataloguing it). Any that weren't now "
        "use the phone's default sound; set them again to fix that:\n\n" + "\n".join(lines)
    )


# --------------------------------------------------------------------------- widgets


class FolderPanel(PhonePanel):
    """One phone folder (e.g. /sdcard/Ringtones) shown as a table with actions."""

    def __init__(self, main: MainWindow, folder: str, remote_dir: str):
        super().__init__(main)
        self.folder = folder
        self.remote_dir = remote_dir
        self.sound, self.sound_name = FOLDER_SOUND[folder]
        self.all_files: list[adb.RemoteFile] = []  # everything, subfolders included
        self.files: list[adb.RemoteFile] = []  # the rows shown (the folder filter applied)
        self.keys: list[str] = []
        self.defaults: dict[str, phone_sounds.DefaultSound] = {}
        self.undo_snapshot: phone_sounds.Snapshot | None = None
        self.undo_phone = ""  # undo only ever applies to the phone it was made on
        self.undo_text = ""
        self._refresh_token = 0

        self.folder_filter = FolderFilter()
        self.folder_filter.currentIndexChanged.connect(lambda _: self._show_files())

        self.table = DropTable(0, 5)
        self.table.setHorizontalHeaderLabels(["Name", "Folder", "Default", "Size", "Modified"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 420)
        self.table.setColumnWidth(1, 180)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.files_dropped.connect(self.upload_paths)

        buttons = QHBoxLayout()
        upload_button = QPushButton("Upload")
        upload_button.setToolTip("Send audio files, a folder or a zip file to the phone")
        upload_menu = QMenu(self)
        upload_menu.addAction("Files (audio or zip)…", self.upload)
        upload_menu.addAction("A folder…", self.upload_folder)
        upload_button.setMenu(upload_menu)
        buttons.addWidget(upload_button)
        self.action_widgets.append(upload_button)
        for text, slot in (
            ("Download", self.download),
            ("Delete", self.delete),
            ("Refresh", self.refresh),
        ):
            btn = QPushButton(text)
            btn.clicked.connect(slot)
            buttons.addWidget(btn)
            self.action_widgets.append(btn)
        buttons.addSpacing(12)
        buttons.addWidget(QLabel("Folder:"))
        buttons.addWidget(self.folder_filter)
        buttons.addStretch()

        # Changing a default is always: open menu -> pick an entry -> confirm. Never one click.
        self.set_button = QPushButton(f"Set as {self.sound_name}")
        self.set_menu = QMenu(self)
        self.set_menu.aboutToShow.connect(self._build_set_menu)
        self.set_button.setMenu(self.set_menu)
        self.undo_button = QPushButton("Undo")
        self.undo_button.clicked.connect(self.undo)
        buttons.addWidget(self.set_button)
        buttons.addWidget(self.undo_button)
        self.action_widgets.append(self.set_button)

        self.current_label = QLabel()
        self.current_label.setTextFormat(Qt.TextFormat.RichText)
        self.current_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        hint = QLabel(
            f"{remote_dir}  ·  drag audio files, folders or zip files here to upload (into the "
            "folder shown; sounds from the PC library keep their library folder)"
        )
        hint.setStyleSheet("color: gray;")

        layout = QVBoxLayout(self)
        layout.addLayout(buttons)
        layout.addWidget(self.current_label)
        layout.addWidget(self.table)
        layout.addWidget(hint)
        self.set_busy(False)

    def has_undo(self) -> bool:
        return self.undo_snapshot is not None

    def undo_widget(self):
        return self.undo_button

    def set_busy(self, busy: bool) -> None:
        super().set_busy(busy)
        self.table.setAcceptDrops(self.main.device() is not None and not busy)

    # ------------------------------------------------------------------ refresh

    def clear(self) -> None:
        self._refresh_token += 1
        self.all_files, self.files, self.keys, self.defaults = [], [], [], {}
        self.table.setRowCount(0)
        self.folder_filter.set_folders([])
        self.current_label.clear()
        self.set_busy(False)

    def refresh(self) -> None:
        dev = self.main.device()
        if not dev:
            self.clear()
            return
        self._refresh_token += 1
        token = self._refresh_token
        remote_dir, sound = self.remote_dir, self.sound

        def work():
            files = dev.list_dir(remote_dir)
            keys = phone_sounds.available_keys(dev, sound)
            defaults = {k: phone_sounds.get_default(dev, k) for k in keys}
            return files, keys, defaults

        def done(result):
            if token == self._refresh_token:  # ignore results from an older refresh
                self._populate(*result)

        self.run(work, done, label=None)

    def _populate(self, files, keys, defaults) -> None:
        self.all_files, self.keys, self.defaults = files, keys, defaults
        parts = []
        for key, d in defaults.items():
            prefix = "" if len(keys) == 1 else f"{_slot_label(key, keys)}: "
            parts.append(f"{prefix}<b>{escape(adb.display_name(d.title))}</b>")
        text = f"Current {self.sound_name}: " + "  ·  ".join(parts) if parts else ""
        self.current_label.setText(text)
        self.folder_filter.set_folders(sorted({f.subfolder for f in files} - {""}, key=str.lower))
        self._show_files()

    def _show_files(self) -> None:
        """Fill the table with the files in the folder the filter shows."""
        shown = self.folder_filter.folder()
        files = [f for f in self.all_files if in_folder(f.subfolder, shown)]
        self.files = files

        slots_by_path: dict[str, list[str]] = {}
        for key, d in self.defaults.items():
            if d.path:
                slots_by_path.setdefault(d.path, []).append(_slot_label(key, self.keys))

        bold = QFont()
        bold.setBold(True)
        self.table.clearSelection()
        self.table.setRowCount(len(files))
        for row, f in enumerate(files):
            when = datetime.fromtimestamp(f.mtime).strftime("%Y-%m-%d %H:%M")
            slots = slots_by_path.get(phone_sounds.to_storage_path(f.path), [])
            marker = ("★ " + ", ".join(slots)) if slots else ""
            name = adb.display_name(f.name)  # so it can't pass for another name
            values = (name, folder_label(f.subfolder), marker, human_size(f.size), when)
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if slots:
                    item.setFont(bold)
                self.table.setItem(row, col, item)

    def target_dir(self, local: Path | None = None) -> str:
        """Where to upload *local*: a sound from the PC library goes into the subfolder of the
        same name as its library folder; anything else into the folder shown."""
        subfolder = None
        if local is not None:
            subfolder = library.library_folder(local, self.main.library_panel.directory)
        if subfolder is None:
            subfolder = self.folder_filter.target()
        return self.subfolder_dir(subfolder)

    def subfolder_dir(self, subfolder: str) -> str:
        """The phone folder for *subfolder* ("" = the sound folder itself), spelled the way the
        phone already spells any part of it ("cartoons" rather than "Cartoons")."""
        if not subfolder:
            return self.remote_dir
        known: dict[str, str] = {}
        for f in self.all_files:
            levels = f.subfolder.split("/") if f.subfolder else []
            for i in range(1, len(levels) + 1):
                known.setdefault(adb.name_key("/".join(levels[:i])), "/".join(levels[:i]))
        parts = subfolder.split("/")
        spelled = [
            known[key].split("/")[i]
            if (key := adb.name_key("/".join(parts[: i + 1]))) in known
            else part
            for i, part in enumerate(parts)
        ]
        return f"{self.remote_dir}/{'/'.join(spelled)}"

    def names_in(self, remote_dir: str) -> set[str]:
        """Names (as adb.name_key) of the files known to be in *remote_dir*."""
        key = adb.name_key(remote_dir)
        return {adb.name_key(f.name) for f in self.all_files if adb.name_key(f.directory) == key}

    # ------------------------------------------------------------------ defaults

    def _selected(self) -> list[adb.RemoteFile]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self.files[r] for r in rows if r < len(self.files)]

    def _build_set_menu(self) -> None:
        self.set_menu.clear()
        selected = self._selected()
        if len(selected) != 1 or not self.keys:
            self.set_menu.addAction("Select one sound in the list first").setEnabled(False)
            return
        name = adb.display_name(selected[0].name)
        if len(self.keys) == 1:
            self.set_menu.addAction(
                f"Use “{name}” as {self.sound_name}…",
                lambda: self.set_default(list(self.keys)),
            )
            return
        self.add_slot_actions(self.set_menu, self.set_default)

    def add_slot_actions(self, menu: QMenu, choose: Callable[[list[str]], None]) -> None:
        """One entry per SIM plus "All SIMs" (dual-SIM ringtones), else a single entry."""
        if len(self.keys) == 1:
            menu.addAction(f"As {self.sound_name}…", lambda: choose(list(self.keys)))
            return
        for key in self.keys:
            menu.addAction(f"{_slot_label(key, self.keys)}…", lambda k=key: choose([k]))
        menu.addSeparator()
        menu.addAction("All SIMs…", lambda: choose(list(self.keys)))

    def change_lines(self, keys: list[str], new_name: str) -> str:
        """Lines like `SIM 1:  old  →  new` for a confirmation dialog."""
        lines = []
        for k in keys:
            old = adb.display_name(self.defaults[k].title) if k in self.defaults else "?"
            new = adb.display_name(new_name)
            lines.append(f"  {_slot_label(k, self.keys)}:  {old}  →  {new}")
        return "\n".join(lines)

    def set_default(self, keys: list[str]) -> None:
        dev = self.main.device()
        selected = self._selected()
        if not dev or not keys or len(selected) != 1:
            return
        target = selected[0]
        question = (
            f"Change your {self.sound_name}?\n\n"
            + self.change_lines(keys, target.name)
            + "\n\nYou can undo this."
        )
        if not _message(self, f"Change {self.sound_name}", question, ask=True):
            return
        self._apply_default(keys, lambda: target.path)

    def send_and_set(self, local: Path, keys: list[str], phone_id: str) -> None:
        """Upload *local* (renamed if the name is taken) and make it the default for *keys*.

        The caller has already asked the user to confirm, for the phone *phone_id*; if a
        different phone is connected by now, nothing is changed.
        """
        dev = self.main.device()
        if not keys:
            return
        if dev is None or dev.phone_id != phone_id:
            _message(
                self,
                f"Set {self.sound_name}",
                "The phone you chose isn't connected any more, so nothing was sent or changed.",
            )
            return
        remote_dir, top = self.target_dir(local), self.remote_dir

        def upload() -> str:
            key = adb.name_key(remote_dir)
            existing = {
                adb.name_key(f.name) for f in dev.list_dir(top) if adb.name_key(f.directory) == key
            }
            name = adb.unique_remote_name(adb.safe_local_name(local.name), existing)
            # Never replace a file: the phone itself double-checks the name is free.
            return dev.push(local, remote_dir, name=name, replace=False)

        self._apply_default(keys, upload)

    def _apply_default(self, keys: list[str], target: Callable[[], str]) -> None:
        """Make the phone file *target()* returns (in the background) the default for *keys*."""
        dev, journal = self.main.device(), self.main.journal
        if not dev:
            return
        snapshot: phone_sounds.Snapshot = {}  # filled as each key succeeds
        chosen: list[str] = []

        def work():
            path = target()
            chosen.append(path)
            for key in keys:
                for k, v in phone_sounds.set_default(dev, key, path, journal).items():
                    snapshot.setdefault(k, v)

        def remember_undo():
            if snapshot:
                self.undo_snapshot, self.undo_phone = dict(snapshot), dev.phone_id
                self.undo_text = f"{self.sound_name} change"

        def done(_):
            remember_undo()
            where = ""
            if len(self.keys) > 1:
                where = " (" + ", ".join(_slot_label(k, self.keys) for k in keys) + ")"
            name = adb.display_name(PurePosixPath(chosen[0]).name)
            self.main.status(f"{self.sound_name.capitalize()}{where} set to {name}.")
            self.refresh()

        def failed(_exc):
            remember_undo()
            if chosen:  # the upload worked even though setting it didn't
                self.refresh()

        self.run(work, done, failed)

    def undo(self) -> None:
        dev = self.main.device()
        if not dev or not self.undo_snapshot:
            return
        if dev.phone_id != self.undo_phone:
            _message(self, "Different phone", "That change was made on a different phone.")
            return
        snapshot, journal = self.undo_snapshot, self.main.journal

        def done(_):
            self.undo_snapshot = None
            self.main.status(f"Undid {self.undo_text}.")
            self.refresh()

        self.run(lambda: phone_sounds.restore(dev, snapshot, journal), done)

    # ------------------------------------------------------------------ files

    def upload(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Upload to phone", str(DEFAULT_LIBRARY), AUDIO_FILTER
        )
        self.upload_paths(paths)

    def upload_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self, "Upload a folder of sounds", str(DEFAULT_LIBRARY)
        )
        if path:
            self.upload_paths([path])

    def upload_paths(self, paths: list[str]) -> None:
        """Upload files, folders and zip files. Loose files go into the folder shown (or their
        PC library folder); a folder or zip becomes a folder of the same name inside the one
        shown, keeping its subfolders."""
        dev = self.main.device()
        if not dev or not paths or self._busy:
            return
        # Looking through big folders or zips takes a while: done in the background.
        self.run(
            lambda: incoming.find(paths, AUDIO_EXTENSIONS),
            lambda found: self._upload_found(dev, found),
            label=None,
        )

    def _upload_found(self, dev: adb.AdbDevice, found: incoming.Found) -> None:
        now = self.main.device()
        if now is None or now.phone_id != dev.phone_id:
            return  # the phone changed while looking through the files: send nothing
        if found.skipped:
            _message(self, "Not audio", "Skipping these:\n\n" + summarize(found.skipped))
        if not found.sources:
            return
        # What the phone has, by folder then name (both compared the way the phone does).
        on_phone: dict[str, dict[str, str]] = {}
        for f in self.all_files:
            on_phone.setdefault(adb.name_key(f.directory), {})[adb.name_key(f.name)] = f.path

        def existing(remote_dir: str) -> dict[str, str]:
            return on_phone.get(adb.name_key(remote_dir), {})

        shown_folder = self.folder_filter.target()
        targets: list[tuple[incoming.Source, str, str]] = []  # (sound, phone folder, name)
        batch: dict[str, set[str]] = {}  # names this upload gives each phone folder
        for source in found.sources:
            if source.loose:
                remote_dir = self.target_dir(source.path)
            else:
                remote_dir = self.subfolder_dir(incoming.join_folder(shown_folder, source.folder))
            used = batch.setdefault(adb.name_key(remote_dir), set())
            name = source.name
            if adb.name_key(name) in used:  # two of them would land on the same name
                name = adb.unique_remote_name(name, used | set(existing(remote_dir)))
            used.add(adb.name_key(name))
            targets.append((source, remote_dir, name))
        clashes = [
            name if d == self.remote_dir else f"{d[len(self.remote_dir) + 1 :]}/{name}"
            for _s, d, name in targets
            if adb.name_key(name) in existing(d)
        ]
        if clashes:
            text = "These already exist on the phone and will be replaced:\n\n" + summarize(clashes)
            if not _message(self, "Replace files?", text, ask=True):
                return

        # The files about to be replaced. A replaced file is a new file to Android, so default
        # sounds and contacts using the old one are moved over to it afterwards.
        replacing = {
            i: existing(d)[adb.name_key(name)]
            for i, (_s, d, name) in enumerate(targets)
            if adb.name_key(name) in existing(d)
        }
        uploaded: list[str] = []
        left_out: list[str] = []  # couldn't be taken out of their zip
        moved: list[str] = []
        lost: list[tuple[str, sound_links.SoundLinks]] = []
        lost_notes: list[str] = []  # journal notes saved for them, dropped once shown
        journal = self.main.journal

        def work():
            with (
                tempfile.TemporaryDirectory(
                    prefix=incoming.TEMP_PREFIX, ignore_cleanup_errors=True
                ) as temp,
                incoming.Extractor(Path(temp)) as extract,
            ):
                upload_all(extract)

        def upload_all(extract: incoming.Extractor):
            links = _links_or_nothing(dev, list(replacing.values()))
            for i, (source, remote_dir, name) in enumerate(targets):
                procs.check_cancelled()  # stop between files when the app closes
                try:
                    p = extract.local_file(source)
                except incoming.Skip as exc:
                    left_out.append(f"{incoming.clean_display(source.shown)}: {exc}")
                    continue
                try:
                    if name == p.name:
                        remote = dev.push(p, remote_dir)
                    else:
                        remote = dev.push(p, remote_dir, name)
                finally:
                    extract.discard(p)
                uploaded.append(name)
                old = links.get(replacing.get(i, ""))
                if not old:
                    continue
                # Saved first: if the app is closed or killed before this is done, the user is
                # told on the next start what may not have been moved.
                note = f"relink-{secrets.token_hex(8)}"
                journal.save_note(note, _lost_links_text([(name, old)]))
                try:
                    result = sound_links.relink(dev, old, remote, journal)
                except adb.AdbError as exc:
                    result = getattr(exc, "relinked", None)
                    if result is not None and result.lost:
                        lost.append((name, result.lost))
                        journal.save_note(note, _lost_links_text([(name, result.lost)]))
                        lost_notes.append(note)  # kept until the user has seen it
                        log.warning(
                            "Not moved to a replaced sound: %s: %s",
                            adb.display_name(name),
                            result.lost.describe(),
                        )
                    else:
                        journal.drop_note(note)
                    if adb.is_disconnect_error(exc):
                        raise
                    continue
                journal.drop_note(note)
                moved.extend(f"{name}: {m}" for m in result.moved)

        def report_links():
            if left_out:
                _message(self, "Upload", "These weren't uploaded:\n\n" + summarize(left_out))
            if lost:
                _message(self, "Upload", _lost_links_text(lost))
                for note in lost_notes:
                    journal.drop_note(note)
            elif moved:
                self.main.status("Moved to the new version: " + "; ".join(moved) + ".", 15000)

        def done(_):
            self.main.status(f"Uploaded {len(uploaded)} file(s).")
            report_links()
            self.refresh()

        def failed(_exc):  # (the error itself is shown by run())
            if uploaded:
                self.main.status(f"Uploaded {len(uploaded)} of {len(targets)} file(s).", 0)
            report_links()

        self.run(work, done, failed)

    def download(self) -> None:
        dev = self.main.device()
        selected = self._selected()
        if not dev or not selected:
            return
        target = QFileDialog.getExistingDirectory(self, "Download to", str(DEFAULT_LIBRARY))
        if not target:
            return
        self.run(
            lambda: [dev.pull(f.path, Path(target)) for f in selected],
            lambda _: self.main.status(f"Downloaded {len(selected)} file(s) to {target}"),
        )

    def delete(self) -> None:
        dev = self.main.device()
        selected = self._selected()
        if not dev or not selected:
            return
        names = "\n".join(
            adb.display_name(f"{f.subfolder}/{f.name}" if f.subfolder else f.name) for f in selected
        )

        def confirm(links: dict[str, sound_links.SoundLinks]) -> None:
            # Deleting retires the file's MediaStore entry: whatever uses it falls back to the
            # phone's default sound. Say so before asking.
            used = [
                f"“{adb.display_name(f.name)}” is {links[f.path].describe()}."
                for f in selected
                if links.get(f.path)
            ]
            text = f"Delete from the phone?\n\n{names}"
            if used:
                text += "\n\n" + "\n".join(used)
                text += "\nThey'll go back to the phone's default sound."
            if not _message(self, "Delete from phone", text, ask=True):
                return
            if self.main.device() is None or self.main.device().phone_id != dev.phone_id:
                return  # a different phone by now
            self.run(lambda: [dev.delete(f.path) for f in selected], lambda _: self.refresh())

        self.run(lambda: _links_or_nothing(dev, [f.path for f in selected]), confirm)


# --------------------------------------------------------------------------- main window


class MainWindow(QMainWindow):
    def __init__(self, journal: Journal | None = None, library_dir: Path | None = None):
        super().__init__()
        self.setWindowTitle("Sound Manager by The Bakery")
        self.resize(1080, 660)
        self.devices: list[adb.Device] = []
        self.names: dict[str, str] = {}  # serial -> friendly name (in memory only, never logged)
        self.journal = journal or Journal()
        self._poll_error_shown = False
        self._devices_known = False  # becomes True after the first device poll
        self._last_disconnect_notice = 0.0

        self.runner = TaskRunner(self.show_error, self, name="phone")
        self.poller = TaskRunner(self._poll_failed, self, name="poll")
        # Downloads and conversions get their own thread so they never hold up phone actions.
        self.media_runner = TaskRunner(self.show_error, self, name="media")
        # Building the phone app takes minutes; it gets a thread of its own so the library and
        # the editor keep working meanwhile. (Installing it is a phone step, on `runner`.)
        self.app_runner = TaskRunner(self.show_error, self, name="app")
        # Unzipped sounds left behind by an import that was killed (errors are ignored).
        self.media_runner.submit(incoming.remove_stale_temp, on_error=lambda _exc: None, label=None)
        self._closing = False
        self._force_close = False

        self.device_combo = QComboBox()
        self.device_combo.setMinimumWidth(360)
        self.device_combo.currentIndexChanged.connect(lambda _: self.refresh_panels())

        # Phone app install/update, and backup/restore of the phone's sounds and settings.
        self._app_version: tuple[str, companion.Version | None] | None = None  # (serial, ver)
        self._app_busy = False
        self._app_source = companion.source_version()  # version this PC would install
        self.app_button = QPushButton("Phone app")
        self.app_button.setToolTip("Install or update Sound Manager on the phone")
        self.app_button.clicked.connect(self.install_phone_app)
        self.app_button.setVisible(companion.available())
        self.backup_button = QPushButton("Back up phone…")
        self.backup_button.setToolTip(
            "Save the phone's custom sounds, default sounds and contact ringtones to one file"
        )
        self.backup_button.clicked.connect(self.backup_phone)
        self.restore_button = QPushButton("Restore…")
        self.restore_button.setToolTip("Put a backup's sounds and settings back on the phone")
        self.restore_button.clicked.connect(self.restore_phone)
        self.restore_undo: backup.RestoreUndo | None = None
        self.undo_restore_button = QPushButton("Undo restore")
        self.undo_restore_button.clicked.connect(self.undo_restore)
        self.wifi_button = QPushButton("Wi-Fi…")
        self.wifi_button.setToolTip("Connect to the phone over Wi-Fi (wireless debugging)")
        self.wifi_button.clicked.connect(self.connect_wifi)

        top = QHBoxLayout()
        top.addWidget(QLabel("Phone:"))
        top.addWidget(self.device_combo)
        top.addWidget(self.wifi_button)
        top.addStretch()
        top.addWidget(self.app_button)
        top.addWidget(self.backup_button)
        top.addWidget(self.restore_button)
        top.addWidget(self.undo_restore_button)

        self.tabs = QTabWidget()
        # The real library remembers sound lengths between runs (not a test's temporary one).
        durations = library.DurationCache(library.DURATION_CACHE_FILE) if not library_dir else None
        self.library_panel = LibraryPanel(self, library_dir or library.DEFAULT_LIBRARY, durations)
        self.tabs.addTab(self.library_panel, "Library (PC)")
        self.panels: list[PhonePanel] = []
        for name, path in adb.SOUND_FOLDERS.items():
            panel = FolderPanel(self, name, path)
            self.panels.append(panel)
            self.tabs.addTab(panel, name)
        self.contacts_panel = ContactsPanel(self)
        self.panels.append(self.contacts_panel)
        self.tabs.addTab(self.contacts_panel, "Contacts")
        self.app_sounds_panel = AppSoundsPanel(self)
        self.panels.append(self.app_sounds_panel)
        self.tabs.addTab(self.app_sounds_panel, "App sounds")

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.addLayout(top)
        layout.addWidget(self.tabs)
        self.setCentralWidget(central)

        self.busy_label = QLabel("Working…")
        self.busy_label.hide()
        self.statusBar().addPermanentWidget(self.busy_label)
        for r in self.runners:
            r.busy_changed.connect(self._update_busy)
        self._update_top_buttons()

        missing = [name for name, path in tool_status().items() if path is None]
        if missing:
            self.status("Missing tools: " + ", ".join(missing), 0)
        self.library_panel.refresh()

        # Watch for phones being plugged in, unplugged, or authorized.
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self._poll_devices)
        self._close_timer = QTimer(self)  # while closing: waits for the current step to end
        self.poll_timer.start(DEVICE_POLL_MS)
        self._poll_devices()

        # Notes from the last run that it ended before showing (see Journal.save_note).
        if saved := self.journal.take_saved_notes():
            log.warning("Notes left from the last run:\n%s", "\n\n".join(saved))
            QTimer.singleShot(
                0, lambda: _message(self, "Not finished last time", "\n\n".join(saved))
            )

    # ------------------------------------------------------------------ helpers

    @property
    def folder_panels(self) -> list[FolderPanel]:
        return [p for p in self.panels if isinstance(p, FolderPanel)]

    def folder_panel(self, folder: str) -> FolderPanel | None:
        return next((p for p in self.folder_panels if p.folder == folder), None)

    @property
    def runners(self) -> tuple[TaskRunner, ...]:
        """The task runners whose work the user started (not the device poller)."""
        return (self.runner, self.media_runner, self.app_runner)

    def _update_busy(self, _=None) -> None:
        self.busy_label.setVisible(any(r.busy for r in self.runners))
        self._update_top_buttons()
        if not self.runner.busy and (notes := self.journal.take_notes()):
            # A repair made in the middle of another change (see phone_sounds): tell the user
            # once the task's own result has been shown.
            QTimer.singleShot(0, lambda: _message(self, "Repaired", "\n\n".join(notes)))

    def _update_top_buttons(self) -> None:
        dev = self.device()
        phone_free = dev is not None and not self.runner.busy
        self.backup_button.setEnabled(phone_free)
        self.restore_button.setEnabled(phone_free)
        undo = self.restore_undo
        self.undo_restore_button.setVisible(undo is not None)
        self.undo_restore_button.setEnabled(
            phone_free and undo is not None and dev is not None and dev.phone_id == undo.phone_id
        )
        self.app_button.setEnabled(dev is not None and not self._app_busy)
        installed = self._installed_app(dev)
        src = self._app_source
        if dev is None or self._app_version is None or self._app_version[0] != dev.serial:
            text = "Phone app"
        elif installed is None:
            text = "Install phone app"
        elif src is not None and installed.code < src.code:
            text = f"Update phone app ({installed.name} → {src.name})"
        else:
            text = f"Phone app {installed.name} ✓"
        self.app_button.setText(text)

    def _installed_app(self, dev: adb.AdbDevice | None) -> companion.Version | None:
        if dev is None or self._app_version is None or self._app_version[0] != dev.serial:
            return None
        return self._app_version[1]

    def status(self, text: str, ms: int = 8000) -> None:
        self.statusBar().showMessage(text, ms)

    def show_error(self, exc: BaseException) -> None:
        if adb.is_disconnect_error(exc):
            # One calm notice instead of a stack of dialogs from every queued task.
            now = time.monotonic()
            if now - self._last_disconnect_notice > 5:
                self._last_disconnect_notice = now
                self.status(
                    "Phone disconnected. No file or setting was left half-written; anything "
                    "interrupted is cleaned up when it reconnects.",
                    0,
                )
            return
        _message(self, "Error", error_text(exc), icon=QMessageBox.Icon.Warning)

    def device(self) -> adb.AdbDevice | None:
        i = self.device_combo.currentIndex() if hasattr(self, "device_combo") else -1
        if 0 <= i < len(self.devices) and self.devices[i].ready:
            d = self.devices[i]
            return adb.AdbDevice(d.serial, d.key)
        return None

    def add_set_on_phone_actions(
        self, menu: QMenu, choose: Callable[[FolderPanel, list[str]], None]
    ) -> None:
        """Fill *menu* with "As ringtone…", "As notification sound…", "As alarm…" (with a SIM
        submenu on dual-SIM phones). Every entry still asks for confirmation when chosen."""
        if self.device() is None:
            menu.addAction("Connect your phone first").setEnabled(False)
            return
        for panel in self.folder_panels:
            if not panel.keys:
                menu.addAction(f"As {panel.sound_name}: still loading…").setEnabled(False)
            elif len(panel.keys) == 1:
                panel.add_slot_actions(menu, lambda keys, p=panel: choose(p, keys))
            else:
                sub = menu.addMenu(f"As {panel.sound_name}")
                panel.add_slot_actions(sub, lambda keys, p=panel: choose(p, keys))

    def confirm_send_and_set(self, panel: FolderPanel, keys: list[str], name: str) -> bool:
        question = (
            f"Send “{name}” to the phone's {panel.folder} folder and make it your "
            f"{panel.sound_name}?\n\n"
            + panel.change_lines(keys, name)
            + f"\n\nYou can undo the change on the {panel.folder} tab."
        )
        return _message(self, f"Set {panel.sound_name}", question, ask=True)

    def refresh_panels(self) -> None:
        for panel in self.panels:
            panel.refresh()

    # ------------------------------------------------------------------ device polling

    def _poll_devices(self) -> None:
        if not self.poller.busy:
            self.poller.submit(adb.list_devices, self._on_devices)

    def _poll_failed(self, exc: BaseException) -> None:
        if not self._poll_error_shown:  # don't nag every few seconds
            self._poll_error_shown = True
            self.status(f"Can't list phones: {error_text(exc)}", 0)

    def _label(self, d: adb.Device) -> str:
        name = self.names.get(d.serial)
        if name and d.ready:
            model = d.model.replace("_", "-")
            label = f"{name} ({model})" if model else name
        else:
            label = d.label
        return label + " · Wi-Fi" if d.wireless else label

    def _on_devices(self, devices: list[adb.Device]) -> None:
        self._poll_error_shown = False
        same = [(d.serial, d.state) for d in devices] == [(d.serial, d.state) for d in self.devices]
        if same and self._devices_known:
            return
        self._devices_known = True
        newly_ready = {d.serial for d in devices if d.ready} - {
            d.serial for d in self.devices if d.ready
        }
        previous = self.device()
        prev_serial = previous.serial if previous else None
        prev_phone = previous.phone_id if previous else None
        self.devices = devices

        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        for d in devices:
            self.device_combo.addItem(self._label(d))
        if not devices:
            self.device_combo.addItem(
                "No phone found - plug it in and allow USB debugging, or connect over Wi-Fi"
            )
        serials = [d.serial for d in devices]
        ready = [d for d in devices if d.ready]
        same_phone = [d for d in ready if d.key == prev_phone]  # e.g. USB unplugged, Wi-Fi on
        if prev_serial in serials:
            self.device_combo.setCurrentIndex(serials.index(prev_serial))
        elif same_phone:
            self.device_combo.setCurrentIndex(serials.index(same_phone[0].serial))
        elif ready:
            self.device_combo.setCurrentIndex(serials.index(ready[0].serial))
        self.device_combo.blockSignals(False)

        if any(d.state == "unauthorized" for d in devices):
            self.status("Unlock the phone and tap 'Allow' on the USB debugging prompt.", 0)
        elif not devices:
            self.status("Phone disconnected.", 0)
        else:
            self.statusBar().clearMessage()

        # Repair anything a previous disconnect interrupted before showing fresh data.
        for d in devices:
            if d.serial in newly_ready:
                self._run_maintenance(d)
        current = self.device()
        if (current.serial if current else None) != prev_serial:
            self.refresh_panels()
            self._check_phone_app()
        for d in ready:
            if d.serial not in self.names:
                self._fetch_name(d.serial)
        self._update_top_buttons()

    def _run_maintenance(self, device: adb.Device) -> None:
        # The journal is keyed on the phone itself (Device.key), not on how it's connected.
        dev, journal = adb.AdbDevice(device.serial, device.key), self.journal

        def work():
            dev.cleanup_partial_uploads()
            phone_sounds.repair_titles(dev)
            return phone_sounds.recover_pending(dev, journal)

        def done(note):
            if note:
                self.status(note, 0)
                for panel in self.folder_panels:
                    panel.refresh()

        self.runner.submit(work, done, lambda _exc: None)

    def _fetch_name(self, serial: str) -> None:
        self.names[serial] = ""  # mark as requested

        def done(name: str) -> None:
            self.names[serial] = name
            for i, d in enumerate(self.devices):
                if d.serial == serial:
                    self.device_combo.setItemText(i, self._label(d))

        self.runner.submit(lambda: adb.AdbDevice(serial).friendly_name(), done, lambda _: None)

    def connect_wifi(self) -> None:
        def connected(serial: str) -> None:
            self.status("Connected over Wi-Fi.")
            self._poll_devices()

        WifiDialog(self, connected).exec()

    # ------------------------------------------------------------------ phone app

    def _check_phone_app(self) -> None:
        dev = self.device()
        if dev is None or not companion.available():
            return

        def done(version):
            self._app_version = (dev.serial, version)
            self._update_top_buttons()

        self.runner.submit(lambda: companion.installed_version(dev), done, lambda _exc: None)

    def install_phone_app(self) -> None:
        dev = self.device()
        if dev is None or self._app_busy:
            return
        self._app_source = companion.source_version()
        src, installed = self._app_source, self._installed_app(dev)
        kind = companion.variant()
        build_first = companion.needs_build(kind=kind)
        apk = companion.apk_path(kind=kind)
        new = src.name if src else "the latest version"
        if installed and src and installed.code >= src.code and not build_first:
            question = (
                f"The phone already has the latest phone app ({installed.name}). "
                "Install it again anyway?"
            )
        elif installed:
            question = (
                f"Update Sound Manager on the phone from {installed.name} to {new}?\n\n"
                "Your sounds, settings and the app's permissions stay as they are."
            )
        else:
            question = (
                f"Install Sound Manager {new} on the phone?\n\nOpen it on the phone afterwards; "
                "it asks for each permission it needs itself."
            )
        if build_first:
            question += (
                "\n\nIt's built from the source on this PC first. That takes a minute or two "
                "and keeps the computer busy meanwhile."
            )
        if not _message(self, "Phone app", question, ask=True):
            return

        def failed(exc):
            if not isinstance(exc, companion.SignatureMismatch):
                self.show_error(exc)
                return
            question = (
                f"{exc}\n\nUninstall the phone's copy and install this one? You'll need to allow "
                "its permissions again (audio files, contacts, modify system settings). Your "
                "sounds, default sounds and contact ringtones are not affected."
            )
            if _message(self, "Phone app", question, ask=True):
                self._phone_app_task(lambda: companion.reinstall(dev, apk), "Reinstalling")

        build_kind = kind if build_first else None
        self._phone_app_task(
            lambda: companion.install(dev, apk), "Installing", failed, build_kind=build_kind
        )

    def _phone_app_task(
        self, install, doing: str, on_error=None, build_kind: str | None = None
    ) -> None:
        """Build the app first (with *build_kind*) on its own thread, then run *install* with
        the other phone steps (so it never overlaps them)."""
        self._app_busy = True
        self._update_top_buttons()

        def finish():
            self._app_busy = False
            self.statusBar().clearMessage()
            self._check_phone_app()
            self._update_top_buttons()

        def done(_):
            finish()
            self.status("The phone app is installed and up to date.")

        def failed(exc):
            finish()
            (on_error or self.show_error)(exc)

        def install_step(_=None):
            installing = f"{doing} the phone app…"
            self.status(self.runner.waiting_text() or installing, 0)
            self.runner.submit(
                install,
                done,
                failed,
                label="the phone app install",
                on_start=lambda: self.status(installing, 0),
            )

        if build_kind is None:
            install_step()
            return
        self.status("Building the phone app…", 0)
        self.app_runner.submit(
            lambda: companion.build(kind=build_kind),
            install_step,
            failed,
            label="the phone app build",
        )

    # ------------------------------------------------------------------ backup and restore

    def backup_phone(self) -> None:
        dev = self.device()
        if dev is None or self.runner.busy:
            return
        start = _documents_dir() / backup.default_backup_name()
        path, _ = QFileDialog.getSaveFileName(
            self, "Back up phone sounds", str(start), "Sound Manager backup (*.zip)"
        )
        if not path:
            return
        dest = Path(path)
        if dest.suffix.lower() != ".zip":
            dest = dest.with_name(dest.name + ".zip")
        self.status("Backing up the phone… (copying every sound)", 0)

        def done(summary: backup.BackupSummary):
            self.statusBar().clearMessage()
            text = (
                f"Saved {summary.files} sound(s) ({human_size(summary.bytes)}), "
                f"{summary.defaults} default sound(s) and {summary.contacts} contact "
                f"ringtone(s) to:\n\n{dest}\n\n"
                "The file includes the names of contacts that have their own ringtone (never "
                "phone numbers), so keep it somewhere private."
            )
            if skipped := summary.skipped_files:
                shown = [f"  {name}: {why}" for name, why in skipped[:15]]
                if len(skipped) > 15:
                    shown.append(f"  …and {len(skipped) - 15} more")
                text += f"\n\n{len(skipped)} sound(s) couldn't be backed up:\n" + "\n".join(shown)
            if summary.skipped_defaults or summary.skipped_contacts:
                text += (
                    "\n\nSettings that use the phone's built-in sounds or files outside the "
                    "Ringtones, Notifications and Alarms folders aren't included."
                )
            _message(self, "Backup saved", text)

        self.runner.submit(
            lambda: backup.create_backup(dev, dest), done, self._task_failed, label="the backup"
        )

    def restore_phone(self) -> None:
        dev = self.device()
        if dev is None or self.runner.busy:
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Restore a backup", str(_documents_dir()), "Sound Manager backup (*.zip)"
        )
        if not path:
            return
        source = Path(path)
        self.status("Reading the backup…", 0)

        def plan_work():
            with backup.open_backup(source) as zf:
                manifest = backup.read_manifest(zf)
            return backup.plan_restore(dev, manifest)

        def planned(plan: backup.RestorePlan):
            self.statusBar().clearMessage()
            if plan.is_empty():
                _message(self, "Restore", "The phone already has everything in this backup.")
                return
            question = "Restore this backup to the phone?\n\n" + backup.describe_plan(plan)
            question += "\n\nNo sound already on the phone is replaced, and you can undo it."
            if not _message(self, "Restore", question, ask=True):
                return
            self.status("Restoring…", 0)
            undo = backup.RestoreUndo(dev.phone_id)  # filled as each change succeeds

            def remember_undo():
                if not undo.is_empty():
                    self.restore_undo = undo
                self._update_top_buttons()

            def done(_):
                remember_undo()
                self.statusBar().clearMessage()
                self.status("Backup restored. Use “Undo restore” to put the old settings back.")
                self.refresh_panels()

            def failed(exc):
                remember_undo()
                self._task_failed(exc)

            self.runner.submit(
                lambda: backup.restore(dev, source, plan, self.journal, undo),
                done,
                failed,
                label="the restore",
            )

        self.runner.submit(plan_work, planned, self._task_failed)

    def undo_restore(self) -> None:
        dev, undo = self.device(), self.restore_undo
        if dev is None or undo is None or self.runner.busy:
            return
        if dev.phone_id != undo.phone_id:
            _message(self, "Different phone", "That restore was made on a different phone.")
            return
        question = (
            "Put back the default sounds and contact ringtones from before the restore?\n\n"
            "The sounds it added stay on the phone."
        )
        if not _message(self, "Undo restore", question, ask=True):
            return

        def done(_):
            self.restore_undo = None
            self._update_top_buttons()
            self.status("Restore undone.")
            self.refresh_panels()

        self.runner.submit(
            lambda: backup.undo_restore(dev, undo, self.journal),
            done,
            self._task_failed,
            label="undoing the restore",
        )

    def _task_failed(self, exc: BaseException) -> None:
        self.statusBar().clearMessage()
        self.show_error(exc)
        if adb.is_disconnect_error(exc):
            self.status(
                "Phone disconnected. Nothing was left half-written; run it again once the phone "
                "is back to finish.",
                0,
            )

    # ------------------------------------------------------------------ closing

    def closeEvent(self, event) -> None:
        """Closing stops all background work, so nothing keeps running without a window.

        If something the user started is still running, ask first. Work stops between steps:
        a running phone step (an upload, a setting) is allowed to finish, so the phone is never
        left half-changed; ffmpeg and Gradle are stopped at once.
        """
        if not self._closing:
            label = next((t for r in self.runners if (t := r.first_label())), None)
            if label is not None:
                question = (
                    f"{label[0].upper()}{label[1:]} is still running. Stop it and close?\n\n"
                    "It stops after the step it's on, so nothing is left half-done."
                )
                if not _message(self, "Still working", question, ask=True):
                    event.ignore()
                    return
            self._begin_closing()
        if not self._force_close and any(r.running_label() for r in self.runners):
            event.ignore()  # closes once the current step is done (see _begin_closing)
            return
        self._close_timer.stop()
        for r in (*self.runners, self.poller):
            r.shutdown()
        procs.kill_all()  # any ffmpeg / Gradle still running
        super().closeEvent(event)

    def _begin_closing(self) -> None:
        self._closing = True
        self.poll_timer.stop()
        self.library_panel.shutdown()  # cancels a running download
        for r in (*self.runners, self.poller):
            r.cancel()
        if not any(r.running_label() for r in self.runners):
            return
        self.centralWidget().setEnabled(False)
        self.status("Stopping after the current step…", 0)
        self._close_timer.timeout.connect(
            lambda: None if any(r.running_label() for r in self.runners) else self.close()
        )
        self._close_timer.start(100)

        def give_up_waiting():
            self._force_close = True
            self.close()

        QTimer.singleShot(STOP_WAIT_MS, self, give_up_waiting)
