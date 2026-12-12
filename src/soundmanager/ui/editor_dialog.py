"""Sound editor: pick a region on the waveform, add fades / volume / normalize, save a copy.

The original file is never modified. Edits are saved as a new file in the library.
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QVBoxLayout,
)

from .. import audio
from ..adb import safe_local_name, unique_path
from .waveform import WaveformView

if TYPE_CHECKING:
    from .main_window import FolderPanel, MainWindow

OUTPUT_FORMATS = (".m4a", ".mp3", ".ogg")
# The preview plays at most this much of the selection (a few MB of WAV, however long it is).
PREVIEW_MAX_S = 180.0
TIP = (
    "Drag on the waveform to select, drag the edges to adjust, Shift+drag to slide the "
    "selection. Space plays the preview. Ringtones usually work best at 20–40 s (they "
    "loop), notification sounds at 1–3 s, alarms at 30–60 s."
)


@dataclass(frozen=True)
class EditState:
    start: float = 0.0
    end: float = 0.0
    fade_in: float = 0.0
    fade_out: float = 0.0
    gain_db: float = 0.0
    normalize: bool = False

    def spec(self) -> audio.EditSpec:
        return audio.EditSpec(**asdict(self))


class History:
    """Simple undo/redo stack of EditStates."""

    def __init__(self, initial: EditState):
        self.states = [initial]
        self.index = 0

    @property
    def current(self) -> EditState:
        return self.states[self.index]

    def push(self, state: EditState) -> None:
        if state == self.current:
            return
        del self.states[self.index + 1 :]
        self.states.append(state)
        self.index += 1

    def can_undo(self) -> bool:
        return self.index > 0

    def can_redo(self) -> bool:
        return self.index < len(self.states) - 1

    def undo(self) -> EditState:
        if self.can_undo():
            self.index -= 1
        return self.current

    def redo(self) -> EditState:
        if self.can_redo():
            self.index += 1
        return self.current


def _seconds_box(maximum: float, step: float = 0.1, decimals: int = 2) -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setRange(0.0, max(0.0, maximum))
    box.setDecimals(decimals)
    box.setSingleStep(step)
    box.setSuffix(" s")
    box.setKeyboardTracking(False)
    return box


class EditorDialog(QDialog):
    def __init__(self, main: MainWindow, source: Path, library_dir: Path, parent=None):
        super().__init__(parent)
        # Freed when closed (a library session can open many editors). Results that arrive
        # after that are ignored, see `_closed`.
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._closed = False
        self.main = main
        self.source = source
        self.library_dir = library_dir
        self.duration = 0.0
        self.saved_path: Path | None = None
        self.history = History(EditState())
        self._loading = True
        self._preview_dir = Path(tempfile.mkdtemp(prefix="asm-preview-"))
        self._preview_file = self._preview_dir / "preview.wav"  # one file, reused
        self._rendering = False
        self._preview_offset = 0.0
        self._player = None
        self._audio_out = None

        self.setWindowTitle(f"Edit – {source.name}")
        self.resize(980, 520)

        self.wave = WaveformView()
        self.wave.selection_changed.connect(self._wave_moved)
        self.wave.edit_finished.connect(self._commit)

        # --- region
        self.start_box = _seconds_box(0)
        self.end_box = _seconds_box(0)
        self.length_label = QLabel()
        for box in (self.start_box, self.end_box):
            box.valueChanged.connect(self._boxes_changed)
        self.preview_button = QPushButton("▶ Preview edit")
        self.preview_button.clicked.connect(self.preview)
        self.stop_button = QPushButton("■ Stop")
        self.stop_button.clicked.connect(self.stop)
        region = QHBoxLayout()
        region.addWidget(QLabel("Start"))
        region.addWidget(self.start_box)
        region.addWidget(QLabel("End"))
        region.addWidget(self.end_box)
        region.addWidget(self.length_label)
        region.addStretch()
        region.addWidget(self.preview_button)
        region.addWidget(self.stop_button)

        # --- effects
        self.fade_in_box = _seconds_box(10)
        self.fade_out_box = _seconds_box(10)
        self.gain_box = QDoubleSpinBox()
        self.gain_box.setRange(-20.0, 20.0)
        self.gain_box.setSingleStep(0.5)
        self.gain_box.setSuffix(" dB")
        self.gain_box.setKeyboardTracking(False)
        self.normalize_box = QCheckBox("Normalize loudness (even volume, like streaming apps)")
        for box in (self.fade_in_box, self.fade_out_box, self.gain_box):
            box.valueChanged.connect(self._commit)
        self.normalize_box.toggled.connect(self._commit)
        effects = QFormLayout()
        fades = QHBoxLayout()
        fades.addWidget(QLabel("Fade in"))
        fades.addWidget(self.fade_in_box)
        fades.addWidget(QLabel("Fade out"))
        fades.addWidget(self.fade_out_box)
        fades.addWidget(QLabel("Volume"))
        fades.addWidget(self.gain_box)
        fades.addStretch()
        effects.addRow(fades)
        effects.addRow(self.normalize_box)

        # --- save row
        self.name_edit = QLineEdit(f"{source.stem} (edit)")
        self.format_combo = QComboBox()
        for ext in OUTPUT_FORMATS:
            self.format_combo.addItem(ext, ext)
        if (i := self.format_combo.findData(source.suffix.lower())) >= 0:
            self.format_combo.setCurrentIndex(i)
        self.undo_button = QPushButton("Undo")
        self.undo_button.clicked.connect(self.undo)
        self.redo_button = QPushButton("Redo")
        self.redo_button.clicked.connect(self.redo)
        cancel = QPushButton("Close")
        cancel.clicked.connect(self.reject)
        self.save_button = QPushButton("Save to library")
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(lambda: self.save())
        # Saves to the library, sends it to the phone, and sets it: menu, then confirmation.
        self.save_set_button = QPushButton("Save and set on phone")
        self.save_set_menu = QMenu(self)
        self.save_set_menu.aboutToShow.connect(self._build_save_set_menu)
        self.save_set_button.setMenu(self.save_set_menu)
        save_row = QHBoxLayout()
        save_row.addWidget(QLabel("Save as"))
        save_row.addWidget(self.name_edit, 1)
        save_row.addWidget(self.format_combo)
        save_row.addSpacing(16)
        save_row.addWidget(self.undo_button)
        save_row.addWidget(self.redo_button)
        save_row.addSpacing(16)
        save_row.addWidget(cancel)
        save_row.addWidget(self.save_set_button)
        save_row.addWidget(self.save_button)

        tip = QLabel(TIP + "  The original file is never changed.")
        tip.setStyleSheet("color: gray;")
        tip.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addWidget(self.wave, 1)
        layout.addLayout(region)
        layout.addLayout(effects)
        layout.addLayout(save_row)
        layout.addWidget(tip)

        QShortcut(QKeySequence.StandardKey.Undo, self, self.undo)
        QShortcut(QKeySequence.StandardKey.Redo, self, self.redo)
        QShortcut(QKeySequence(Qt.Key.Key_Space), self, self.toggle_preview)

        self._set_enabled(False)
        self._load()

    # ------------------------------------------------------------------ loading

    def _set_enabled(self, enabled: bool) -> None:
        for w in (
            self.start_box,
            self.end_box,
            self.fade_in_box,
            self.fade_out_box,
            self.gain_box,
            self.normalize_box,
            self.preview_button,
            self.save_button,
            self.save_set_button,
        ):
            w.setEnabled(enabled)
        self._update_undo_buttons()

    def _load(self) -> None:
        src = self.source

        def done(result):
            if self._closed:
                return
            peaks, duration = result
            self.duration = duration
            self.wave.set_peaks(peaks, duration)
            for box in (self.start_box, self.end_box):
                box.blockSignals(True)
                box.setMaximum(duration)
                box.blockSignals(False)
            # Default selection: whole file, capped at 30 s (a typical ringtone length).
            state = EditState(start=0.0, end=min(duration, 30.0))
            self.history = History(state)
            self._loading = False
            self._show(state)
            self._set_enabled(True)

        def failed(exc):
            if self._closed:
                return
            self.main.show_error(exc)
            self.reject()

        runner = self.main.media_runner
        if waiting := runner.waiting_text():  # e.g. behind a download
            self.wave.set_placeholder(waiting)
        runner.submit(
            lambda: audio.waveform_peaks(src),
            done,
            failed,
            on_start=lambda: (
                None if self._closed else self.wave.set_placeholder("Loading waveform…")
            ),
        )

    # ------------------------------------------------------------------ state <-> widgets

    def _read(self) -> EditState:
        return EditState(
            start=self.start_box.value(),
            end=self.end_box.value(),
            fade_in=self.fade_in_box.value(),
            fade_out=self.fade_out_box.value(),
            gain_db=self.gain_box.value(),
            normalize=self.normalize_box.isChecked(),
        )

    def _show(self, s: EditState) -> None:
        widgets = (
            self.start_box,
            self.end_box,
            self.fade_in_box,
            self.fade_out_box,
            self.gain_box,
            self.normalize_box,
        )
        for w in widgets:
            w.blockSignals(True)
        self.start_box.setValue(s.start)
        self.end_box.setValue(s.end)
        self.fade_in_box.setValue(s.fade_in)
        self.fade_out_box.setValue(s.fade_out)
        self.gain_box.setValue(s.gain_db)
        self.normalize_box.setChecked(s.normalize)
        for w in widgets:
            w.blockSignals(False)
        self.wave.set_selection(s.start, s.end)
        self.length_label.setText(f"Length {max(0.0, s.end - s.start):.2f} s")
        self._update_undo_buttons()

    def _update_undo_buttons(self) -> None:
        self.undo_button.setEnabled(not self._loading and self.history.can_undo())
        self.redo_button.setEnabled(not self._loading and self.history.can_redo())

    def _wave_moved(self, start: float, end: float) -> None:
        for box, value in ((self.start_box, start), (self.end_box, end)):
            box.blockSignals(True)
            box.setValue(value)
            box.blockSignals(False)
        self.length_label.setText(f"Length {end - start:.2f} s")

    def _boxes_changed(self) -> None:
        start, end = self.start_box.value(), self.end_box.value()
        if end - start < 0.1:  # keep a valid region whichever box was edited
            end = min(self.duration, start + 0.1)
            start = max(0.0, end - 0.1)
        self._show(replace(self._read(), start=start, end=end))
        self._commit()

    def _commit(self, *_args) -> None:
        if self._loading:
            return
        self.history.push(self._read())
        self.length_label.setText(f"Length {self.end_box.value() - self.start_box.value():.2f} s")
        self._update_undo_buttons()

    def undo(self) -> None:
        if not self._loading:
            self._show(self.history.undo())

    def redo(self) -> None:
        if not self._loading:
            self._show(self.history.redo())

    # ------------------------------------------------------------------ preview

    def toggle_preview(self) -> None:
        from PySide6.QtMultimedia import QMediaPlayer

        playing = self._player is not None and (
            self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        )
        if playing:
            self.stop()
        else:
            self.preview()

    def preview(self) -> None:
        """Render the edit (with fades/volume) to a temp file and play it.

        Only the first PREVIEW_MAX_S seconds of the selection are rendered, always into the
        same file, so a long selection can't fill the disk."""
        if self._loading or self._rendering:
            return
        state, src, out = self._read(), self.source, self._preview_file
        self.stop()  # release the preview file so it can be rewritten
        self._rendering = True
        self.preview_button.setEnabled(False)
        runner = self.main.media_runner
        waiting = self._say_if_waiting(runner)

        def finish() -> bool:
            self._rendering = False
            if self._closed:  # closed while rendering: don't leave the file behind
                shutil.rmtree(self._preview_dir, ignore_errors=True)
                return False
            self.preview_button.setEnabled(True)
            return True

        def done(path: Path):
            if finish():
                self._play(path, offset=state.start)

        def failed(exc):
            if finish():
                self.main.show_error(exc)

        runner.submit(
            lambda: audio.export(src, out, state.spec(), max_length=PREVIEW_MAX_S),
            done,
            failed,
            on_start=waiting,
        )

    def _play(self, path: Path, offset: float) -> None:
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

        if self._player is None:
            self._player = QMediaPlayer(self)
            self._audio_out = QAudioOutput(self)
            self._player.setAudioOutput(self._audio_out)
            self._player.positionChanged.connect(
                lambda ms: self.wave.set_playhead(self._preview_offset + ms / 1000)
            )
            self._player.playbackStateChanged.connect(
                lambda st: (
                    self.wave.set_playhead(None)
                    if st == QMediaPlayer.PlaybackState.StoppedState
                    else None
                )
            )
        self._preview_offset = offset
        self._player.setSource(QUrl.fromLocalFile(str(path)))
        self._player.play()

    def stop(self) -> None:
        if self._player is not None:
            self._player.stop()
            self._player.setSource(QUrl())
        self.wave.set_playhead(None)

    # ------------------------------------------------------------------ save

    def output_path(self) -> Path:
        name = safe_local_name(self.name_edit.text().strip()) or safe_local_name(self.source.stem)
        return unique_path(self.library_dir / f"{name}{self.format_combo.currentData()}")

    def _build_save_set_menu(self) -> None:
        self.save_set_menu.clear()
        self.main.add_set_on_phone_actions(self.save_set_menu, self._save_and_set)

    def _save_and_set(self, panel: FolderPanel, keys: list[str]) -> None:
        name = self.output_path().name
        dev = self.main.device()
        if self._loading or dev is None or not self.main.confirm_send_and_set(panel, keys, name):
            return
        phone_id = dev.phone_id  # the phone the user confirmed for
        self.save(after=lambda path: panel.send_and_set(path, keys, phone_id))

    def save(self, after: Callable[[Path], None] | None = None) -> None:
        if self._loading:
            return
        state, src = self._read(), self.source
        dest = self.output_path()
        self._set_enabled(False)

        def work() -> Path:
            # Render into a temp folder first; only a finished file is moved into the library.
            with tempfile.TemporaryDirectory(prefix="asm-edit-") as tmp:
                rendered = audio.export(src, Path(tmp) / f"out{dest.suffix}", state.spec())
                self.library_dir.mkdir(parents=True, exist_ok=True)
                final = unique_path(dest)
                shutil.move(str(rendered), final)
                return final

        def done(path: Path):
            self.saved_path = path
            if self._closed:
                # Closed while saving: the copy is in the library, but don't change anything
                # on the phone after the window was closed.
                self.main.status(f"Saved {path.name} to the library.")
                self.main.library_panel.refresh(select=path)
                return
            self.accept()
            if after is not None:
                after(path)

        def failed(exc):
            if not self._closed:
                self._set_enabled(True)
            self.main.show_error(exc)

        runner = self.main.media_runner
        runner.submit(work, done, failed, label="the save", on_start=self._say_if_waiting(runner))

    def _say_if_waiting(self, runner) -> Callable[[], None] | None:
        """If *runner* is busy, show what a new task waits for; returns what clears it."""
        waiting = runner.waiting_text()
        if not waiting:
            return None
        self.main.status(waiting, 0)
        return self.main.statusBar().clearMessage

    def done(self, result: int) -> None:  # called by accept()/reject()
        self._closed = True
        self.stop()
        shutil.rmtree(self._preview_dir, ignore_errors=True)
        super().done(result)
