"""Write-ahead journal for multi-step changes on the phone.

Before a change that touches several settings, the old and new values are saved here. If the
phone disconnects midway, the entry survives (even an app restart), and when that phone comes
back the change is either confirmed complete or rolled back - never left half-applied.

Notes for the user can be kept here too (save_note) so they survive the app being closed or
killed in the middle of the work they are about: they are shown on the next start.

Stored locally in %LOCALAPPDATA%\\AndroidSoundManager\\journal (never in the repo).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Any


def default_dir() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
    return base / "AndroidSoundManager" / "journal"


class Journal:
    def __init__(self, directory: Path | None = None):
        self.directory = directory or default_dir()
        # Messages for the user about repairs made in the middle of another task (in memory
        # only). Background tasks add them; the window shows them.
        self._notes: list[str] = []
        self._lock = threading.Lock()

    def add_note(self, text: str) -> None:
        with self._lock:
            self._notes.append(text)

    def take_notes(self) -> list[str]:
        with self._lock:
            notes, self._notes = self._notes, []
        return notes

    # Saved notes: for the user, kept on disk until dropped. Work that could be cut off (the app
    # closed or killed) saves one first saying what may be left undone, and drops it once the
    # user has been told how it went; whatever is still saved is shown on the next start.

    @property
    def _notes_file(self) -> Path:
        return self.directory / "notes.json"

    def _read_saved(self) -> dict[str, str]:
        try:
            data = json.loads(self._notes_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            data = None
        if not isinstance(data, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in data.items()
        ):
            self._notes_file.unlink(missing_ok=True)  # unreadable: nothing to show
            return {}
        return data

    def _write_saved(self, notes: dict[str, str]) -> None:
        if not notes:
            self._notes_file.unlink(missing_ok=True)
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        tmp = self._notes_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(notes), encoding="utf-8")
        os.replace(tmp, self._notes_file)

    def save_note(self, key: str, text: str) -> None:
        """Keep *text* (replacing any note saved under *key*) until drop_note(key). Best effort:
        a note that can't be written never stops the work it is about."""
        with self._lock, contextlib.suppress(OSError):
            notes = self._read_saved()
            notes[key] = text
            self._write_saved(notes)

    def drop_note(self, key: str) -> None:
        with self._lock, contextlib.suppress(OSError):
            notes = self._read_saved()
            if notes.pop(key, None) is not None:
                self._write_saved(notes)

    def take_saved_notes(self) -> list[str]:
        """The saved notes still there (from a run that ended before dropping them), removed."""
        with self._lock:
            notes = {}
            with contextlib.suppress(OSError):
                notes = self._read_saved()
                self._write_saved({})
        return [text[:5000] for text in notes.values()]

    def _path(self, serial: str) -> Path:
        # Hash the serial so the file name doesn't reveal it.
        digest = hashlib.sha256(serial.encode()).hexdigest()[:16]
        return self.directory / f"{digest}.json"

    def save(self, serial: str, entry: dict[str, Any]) -> None:
        """Atomically write the pending entry for *serial* (write temp file, then rename)."""
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self._path(serial)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(entry), encoding="utf-8")
        os.replace(tmp, path)

    def load(self, serial: str) -> dict[str, Any] | None:
        path = self._path(serial)
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            path.unlink(missing_ok=True)  # unreadable entry: nothing safe to do with it
            return None

    def clear(self, serial: str) -> None:
        self._path(serial).unlink(missing_ok=True)
