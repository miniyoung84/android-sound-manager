"""The local sound library: a folder on the PC holding sounds ready to send to the phone."""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import audio
from .adb import MAX_SUBFOLDER_DEPTH, safe_local_name, unique_path, valid_phone_file_name

DEFAULT_LIBRARY = Path.home() / "Music" / "Android Sound Manager"
AUDIO_EXTENSIONS = (".mp3", ".ogg", ".m4a", ".wav", ".opus", ".flac", ".aac")
VIDEO_EXTENSIONS = (".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".wmv", ".flv", ".3gp", ".ts")
# Formats every Android phone plays as a ringtone; anything else is converted on import.
PHONE_READY = (".mp3", ".ogg", ".m4a")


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


# --------------------------------------------------------------------------- sounds


def list_library(directory: Path, with_duration: bool = True) -> list[LibraryItem]:
    """Sounds in the library and its subfolders: top level first, then each folder by name."""
    if not Path(directory).is_dir():
        return []
    items = []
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
            with contextlib.suppress(audio.AudioError):
                duration = audio.probe_duration(p)
        items.append(LibraryItem(p, st.st_size, st.st_mtime, duration, folder))
    return sorted(items, key=lambda i: (i.folder.casefold(), i.name.casefold()))


def import_file(src: Path, library: Path, folder: str = "") -> Path:
    """Bring *src* into the library (into *folder*, "" = top level) and return the new file.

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

    stem = safe_local_name(src.stem) or "sound"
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
