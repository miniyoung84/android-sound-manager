"""The local sound library: a folder on the PC holding sounds ready to send to the phone."""

from __future__ import annotations

import contextlib
import json
import math
import os
import shutil
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from . import audio
from .adb import MAX_SUBFOLDER_DEPTH, safe_local_name, unique_path, valid_phone_file_name

DEFAULT_LIBRARY = Path.home() / "Music" / "Android Sound Manager"
AUDIO_EXTENSIONS = (".mp3", ".ogg", ".m4a", ".wav", ".opus", ".flac", ".aac")
VIDEO_EXTENSIONS = (".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".wmv", ".flv", ".3gp", ".ts")
# Formats every Android phone plays as a ringtone; anything else is converted on import.
PHONE_READY = (".mp3", ".ogg", ".m4a")
# Remembers each sound's length between runs, so the list shows up without re-reading files.
DURATION_CACHE_FILE = (
    Path(os.environ.get("LOCALAPPDATA", Path.home())) / "AndroidSoundManager" / "durations.json"
)


@dataclass(frozen=True)
class LibraryItem:
    path: Path
    size: int
    mtime: float
    duration: float | None  # seconds; None if it couldn't be read
    folder: str = ""  # subfolder inside the library, "/"-separated ("" = top level)

    @property
    def name(self) -> str:
        return self.path.name


class LibraryError(RuntimeError):
    pass


# --------------------------------------------------------------------------- folders
#
# The library may be organized in subfolders, at most MAX_SUBFOLDER_DEPTH deep (the same limit
# as on the phone, so a sound can be sent to the matching folder there). Folders are named
# "A" or "A/B" relative to the library. Hidden folders, links and junctions are never entered.


def valid_folder_name(name: str) -> bool:
    """A name usable for a folder both on Windows and on the phone."""
    return valid_phone_file_name(name) and safe_local_name(name) == name


def _folder_parts(folder: str) -> list[str]:
    parts = folder.split("/") if folder else []
    if len(parts) > MAX_SUBFOLDER_DEPTH or not all(valid_folder_name(p) for p in parts):
        raise LibraryError(f"Not a usable folder: {folder!r}")
    return parts


def folder_path(directory: Path, folder: str) -> Path:
    """The PC path of library *folder* ("" = the library itself). Raises LibraryError for a
    name that could leave the library or isn't allowed."""
    return Path(directory, *_folder_parts(folder))


def library_folder(path: Path, directory: Path) -> str | None:
    """The library folder holding the file *path*: "" for the top level (or a folder that can't
    be used on the phone), None if *path* isn't in the library at all."""
    try:
        rel = Path(path).resolve().parent.relative_to(Path(directory).resolve())
    except (ValueError, OSError):
        return None
    folder = rel.as_posix()
    if folder == ".":
        return ""
    try:
        _folder_parts(folder)
    except LibraryError:
        return ""
    return folder


def _is_plain_dir(entry: os.DirEntry) -> bool:
    if entry.name.startswith(".") or entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
        return False
    return not (hasattr(os.path, "isjunction") and os.path.isjunction(entry.path))


def _walk(directory: Path):
    """Yield (folder, DirEntry) for every entry, top level first, up to the depth limit."""
    pending = [("", Path(directory))]
    while pending:
        folder, path = pending.pop(0)
        try:
            entries = sorted(os.scandir(path), key=lambda e: e.name.casefold())
        except OSError:
            continue
        for entry in entries:
            yield folder, entry
            depth = folder.count("/") + 1 if folder else 0
            if (
                depth < MAX_SUBFOLDER_DEPTH
                and _is_plain_dir(entry)
                and valid_folder_name(entry.name)
            ):
                pending.append((f"{folder}/{entry.name}" if folder else entry.name, entry.path))


def list_folders(directory: Path) -> list[str]:
    """Every subfolder of the library (including empty ones), sorted by name."""
    if not Path(directory).is_dir():
        return []
    folders = []
    for folder, entry in _walk(directory):
        depth = folder.count("/") + 1 if folder else 0
        if depth < MAX_SUBFOLDER_DEPTH and _is_plain_dir(entry) and valid_folder_name(entry.name):
            folders.append(f"{folder}/{entry.name}" if folder else entry.name)
    return sorted(folders, key=str.casefold)


def make_folder(directory: Path, folder: str) -> Path:
    """Create library *folder* (and any missing parents). Returns its path."""
    path = folder_path(directory, folder)
    path.mkdir(parents=True, exist_ok=True)
    return path


def move_to_folder(path: Path, directory: Path, folder: str) -> Path:
    """Move a library sound into *folder*, never overwriting (renamed "x (2)" if taken)."""
    path = Path(path)
    target = make_folder(directory, folder)
    if path.parent.resolve() == target.resolve():
        return path
    for _ in range(100):
        dest = unique_path(target / path.name)
        try:
            # Both refuse to replace a file that appeared meanwhile (e.g. synced by OneDrive).
            if os.name == "nt":
                os.rename(path, dest)
            else:
                os.link(path, dest)
                os.unlink(path)
            return dest
        except FileExistsError:
            continue
    raise LibraryError(f"Couldn't find a free name for {path.name} in that folder.")


# --------------------------------------------------------------------------- durations


class DurationCache:
    """Sound lengths keyed by (path, size, modification time), so a refresh only runs ffprobe
    on new or changed files.

    Kept in memory, and in *file* (if given) between runs. The file is treated as untrusted:
    anything unexpected in it is ignored, and a damaged file just means re-reading lengths.
    """

    VERSION = 1
    MAX_FILE_BYTES = 4 * 1024 * 1024
    MAX_ENTRIES = 20000

    def __init__(self, file: Path | None = None):
        self.file = file
        self._entries: dict[str, tuple[int, int, float]] = {}
        self._loaded = file is None
        self._dirty = False
        self._lock = threading.Lock()

    @staticmethod
    def _valid(value) -> tuple[int, int, float] | None:
        if not isinstance(value, list) or len(value) != 3:
            return None
        size, mtime_ns, duration = value
        if not all(isinstance(v, int) and not isinstance(v, bool) for v in (size, mtime_ns)):
            return None
        if isinstance(duration, bool) or not isinstance(duration, (int, float)):
            return None
        if not (math.isfinite(duration) and 0 <= duration < 10**7) or size < 0:
            return None
        return size, mtime_ns, float(duration)

    def _load(self) -> None:
        self._loaded = True
        try:
            if self.file.stat().st_size > self.MAX_FILE_BYTES:
                return
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            return
        if not isinstance(data, dict) or data.get("version") != self.VERSION:
            return
        entries = data.get("entries")
        if not isinstance(entries, dict):
            return
        for path, value in list(entries.items())[: self.MAX_ENTRIES]:
            if isinstance(path, str) and len(path) < 4096 and (v := self._valid(value)):
                self._entries[path] = v

    def get(self, path: str, size: int, mtime_ns: int) -> float | None:
        with self._lock:
            if not self._loaded:
                self._load()
            hit = self._entries.get(path)
        if hit is not None and hit[0] == size and hit[1] == mtime_ns:
            return hit[2]
        return None

    def put(self, path: str, size: int, mtime_ns: int, duration: float) -> None:
        with self._lock:
            self._entries[path] = (size, mtime_ns, duration)
            self._dirty = True

    def keep_only(self, paths: set[str]) -> None:
        """Forget files that are gone (after a full listing of the library)."""
        with self._lock:
            gone = [p for p in self._entries if p not in paths]
            for p in gone:
                del self._entries[p]
            self._dirty = self._dirty or bool(gone)

    def save(self) -> None:
        """Write the cache file (atomically) if anything changed. Errors are ignored."""
        with self._lock:
            if self.file is None or not self._dirty:
                return
            entries = dict(list(self._entries.items())[-self.MAX_ENTRIES :])
            self._dirty = False
        data = {"version": self.VERSION, "entries": {p: list(v) for p, v in entries.items()}}
        part = self.file.with_name(self.file.name + ".part")
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            part.write_text(json.dumps(data), encoding="utf-8")
            os.replace(part, self.file)
        except OSError:
            with contextlib.suppress(OSError):
                part.unlink()


_session_cache = DurationCache()  # used when no cache is given: this session only


# --------------------------------------------------------------------------- sounds


def list_library(
    directory: Path, with_duration: bool = True, cache: DurationCache | None = None
) -> list[LibraryItem]:
    """Sounds in the library and its subfolders: top level first, then each folder by name.

    Lengths come from *cache* when the file hasn't changed since it was last read.
    """
    if not Path(directory).is_dir():
        return []
    cache = cache if cache is not None else _session_cache
    items = []
    seen: set[str] = set()
    for folder, entry in _walk(directory):
        p = Path(entry.path)
        if (
            p.name.startswith(".")
            or p.suffix.lower() not in AUDIO_EXTENSIONS
            or not entry.is_file(follow_symlinks=False)
        ):
            continue
        st = entry.stat(follow_symlinks=False)
        duration = None
        if with_duration:
            key = os.path.abspath(p)
            seen.add(key)
            duration = cache.get(key, st.st_size, st.st_mtime_ns)
            if duration is None:
                with contextlib.suppress(audio.AudioError):
                    duration = audio.probe_duration(p)
                    cache.put(key, st.st_size, st.st_mtime_ns, duration)
        items.append(LibraryItem(p, st.st_size, st.st_mtime, duration, folder))
    if with_duration:
        if cache is not _session_cache:
            cache.keep_only(seen)
        cache.save()
    return sorted(items, key=lambda i: (i.folder.casefold(), i.name.casefold()))


def import_file(src: Path, library: Path, folder: str = "", name: str | None = None) -> Path:
    """Bring *src* into the library (into *folder*, "" = top level) and return the new file.
    It is named after *name* (default: *src*'s own name), with the extension it ends up with.

    Phone-ready audio is copied as-is. Anything else (videos, FLAC, WAV, Opus...) has its audio
    extracted, untouched if the codec allows, else converted to AAC. The original is never
    modified, and nothing in the library is overwritten.
    """
    src = Path(src).resolve()
    library = Path(library).resolve()
    if not src.is_file():
        raise audio.AudioError(f"{src.name} isn't a file.")
    target = make_folder(library, folder)
    if src.is_relative_to(library) and src.suffix.lower() in AUDIO_EXTENSIONS:
        return src  # already in the library

    stem = safe_local_name(Path(name).stem if name else src.stem) or "sound"
    if src.suffix.lower() in PHONE_READY and audio.audio_codec(src) is not None:
        dest = unique_path(target / f"{stem}{src.suffix.lower()}")
        _atomic_copy(src, dest)
        return dest

    # Extract into a temp folder first so a failure never leaves a broken file in the library.
    with tempfile.TemporaryDirectory(prefix="asm-import-") as tmp:
        out = audio.extract_best(src, Path(tmp) / "audio")
        dest = unique_path(target / f"{stem}{out.suffix}")
        shutil.move(str(out), dest)
    return dest


def _atomic_copy(src: Path, dest: Path) -> None:
    part = dest.with_name(dest.name + ".part")
    try:
        shutil.copy2(src, part)
        os.replace(part, dest)
    finally:
        part.unlink(missing_ok=True)


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return ""
    s = int(round(seconds))
    if s >= 3600:
        return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"
    return f"{s // 60}:{s % 60:02d}"
