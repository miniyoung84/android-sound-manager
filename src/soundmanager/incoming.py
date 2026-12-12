"""Sounds brought in by dropping or picking files, folders and zip files.

Everything here is untrusted input: a folder may hold thousands of files, links or oddly named
files, and a zip may claim any size, hold `../` paths, links, encrypted entries or a "zip bomb".
So:

- a picked folder becomes a subfolder of the same name, keeping its inner structure; a zip
  behaves like a folder named after it, unless all of it is inside one top folder, which is
  then used instead (so "Pack.zip" holding "Pack/..." doesn't give "Pack/Pack/...");
- folders are at most MAX_SUBFOLDER_DEPTH deep counting the destination; deeper levels are
  merged into the deepest one allowed;
- every folder and file name taken from a folder or zip is cleaned (no control, invisible or
  text-direction characters, nothing Windows or the phone can't use) and never used as a path:
  zip entries are only ever written to a fresh temporary folder under a cleaned name;
- hidden files and folders, `__MACOSX`, links and junctions are skipped; zips inside zips or
  folders aren't opened;
- sizes are counted while extracting (a zip's own figures are never trusted), with limits per
  file and in total, and the number of sounds, folder entries and zip entries is capped.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import stat
import tempfile
import time
import unicodedata
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from . import procs
from .adb import MAX_SUBFOLDER_DEPTH, safe_local_name, valid_phone_file_name

MAX_SOUNDS = 2000  # sounds brought in at once
MAX_FILE_BYTES = 200 * 1024 * 1024  # one sound taken out of a zip
MAX_TOTAL_BYTES = 4 * 1024 * 1024 * 1024  # everything taken out of zips in one go
MAX_ZIP_ENTRIES = 20000  # entries looked at in one zip
MAX_ENTRY_NAME_CHARS = 1024  # longer zip entry names (paths) are skipped
MAX_ENTRY_LEVELS = 32  # as are entries more folders deep than this
MAX_WALK_DEPTH = 10  # folder levels looked into
MAX_WALK_ENTRIES = 20000  # files and folders looked at in one picked folder
FREE_SPACE_MARGIN = 500 * 1024 * 1024  # always leave this much free on the PC's disk
MAX_NAME_CHARS = 150

ZIP_EXTENSIONS = (".zip",)
_JUNK_FOLDERS = frozenset(("__macosx",))
_JOINERS = frozenset(("\u200c", "\u200d"))  # used inside emoji; harmless
_CHUNK = 1024 * 1024
TEMP_PREFIX = "asm-incoming-"


class IncomingError(RuntimeError):
    """Stops the whole import (nothing more is brought in)."""


class Skip(Exception):  # noqa: N818 - not an error: one file is left out, the rest go on
    """One file is left out; the reason is shown to the user."""


@dataclass(frozen=True)
class Source:
    """One sound to bring in."""

    path: Path  # the file itself, or the zip holding it
    name: str  # file name to save it as
    folder: str = ""  # "/"-separated folder below the destination ("" = straight in)
    loose: bool = False  # dropped or picked on its own (not from a folder or zip)
    member: int | None = None  # index of the entry in the zip; None for a file on disk
    member_name: str = ""  # the entry's name in the zip, to check it is still the same entry

    @property
    def shown(self) -> str:
        """How the user knows this sound: its folder and name."""
        return f"{self.folder}/{self.name}" if self.folder else self.name


@dataclass
class Found:
    sources: list[Source] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # "name: reason", shown to the user

    def skip(self, name: str, reason: str) -> None:
        self.skipped.append(f"{clean_display(name)}: {reason}")

    @property
    def full(self) -> bool:
        return len(self.sources) >= MAX_SOUNDS


# --------------------------------------------------------------------------- names


def clean_display(text: str) -> str:
    """*text* without control, invisible or text-direction characters, for messages."""
    return "".join(c for c in text if _visible(c))[:300]


def _visible(c: str) -> bool:
    return c in _JOINERS or unicodedata.category(c) not in ("Cc", "Cf", "Zl", "Zp", "Cs", "Co")


def clean_name(name: str, keep_suffix: bool = False) -> str:
    """*name* (of a file or folder in a dropped folder or zip) made safe on Windows and on the
    phone, or "" if nothing usable is left. With *keep_suffix* the extension survives
    shortening."""
    text = unicodedata.normalize("NFC", "".join(c for c in name if _visible(c)))
    if not text.strip(" ."):
        return ""
    suffix = "." + text.rpartition(".")[2] if keep_suffix and "." in text else ""
    if len(text) > MAX_NAME_CHARS:
        suffix = Path(text).suffix if keep_suffix and len(Path(text).suffix) <= 10 else ""
        text = text[: MAX_NAME_CHARS - len(suffix)].rstrip(" .") + suffix
    text = safe_local_name(text)
    if not valid_phone_file_name(text) or safe_local_name(text) != text:
        return ""
    if suffix and (len(text) <= len(suffix) or not text.lower().endswith(suffix.lower())):
        return ""  # nothing left before the extension (" .mp3")
    return text


def depth(folder: str) -> int:
    return len(folder.split("/")) if folder else 0


def join_folder(destination: str, folder: str) -> str:
    """*folder* placed under *destination*, merging levels beyond MAX_SUBFOLDER_DEPTH into the
    deepest allowed one."""
    parts = destination.split("/") if destination else []
    parts += folder.split("/") if folder else []
    return "/".join(parts[:MAX_SUBFOLDER_DEPTH])


def _folder_from(parts: list[str]) -> str:
    """The first MAX_SUBFOLDER_DEPTH usable (cleaned) levels of *parts*."""
    cleaned: list[str] = []
    for part in parts:
        if len(cleaned) == MAX_SUBFOLDER_DEPTH:
            break
        if c := clean_name(part):
            cleaned.append(c)
    return "/".join(cleaned)


def _hidden(name: str) -> bool:
    return name.startswith(".") or name.casefold() in _JUNK_FOLDERS


def _reason(suffix: str, video: tuple[str, ...], nested: bool = True) -> str:
    if suffix in ZIP_EXTENSIONS and nested:
        return "a zip inside a folder or zip (add it on its own)"
    if suffix in video:
        return "a video (add it on its own to take the audio out)"
    return "not a sound"


# --------------------------------------------------------------------------- finding sounds


def find(
    paths: list[str | Path],
    extensions: tuple[str, ...],
    video_extensions: tuple[str, ...] = (),
) -> Found:
    """The sounds in *paths* (files, folders and zip files), in order.

    *extensions* are the file types wanted (lower case, with the dot). *video_extensions* only
    give a clearer reason when such files are skipped.
    """
    found = Found()
    for raw in paths:
        p = Path(raw)
        if found.full:
            found.skip(p.name, f"not added: only {MAX_SOUNDS} sounds at a time")
            continue
        try:
            if _is_link(p) and p.is_dir():
                found.skip(p.name, "a link (not followed)")
            elif p.is_dir():
                _find_in_folder(p, extensions, video_extensions, found)
            elif p.suffix.lower() in ZIP_EXTENSIONS and p.is_file():
                _find_in_zip(p, extensions, video_extensions, found)
            elif p.suffix.lower() in extensions:
                found.sources.append(Source(p, p.name, loose=True))
            else:
                found.skip(p.name, _reason(p.suffix.lower(), video_extensions, nested=False))
        except OSError as exc:
            found.skip(p.name, f"couldn't be read ({exc.strerror or exc})")
    return found


def _is_link(p: Path) -> bool:
    return p.is_symlink() or (hasattr(os.path, "isjunction") and os.path.isjunction(p))


def _find_in_folder(
    top: Path, extensions: tuple[str, ...], video: tuple[str, ...], found: Found
) -> None:
    # A whole drive ("D:\") has no name: its contents go straight into the destination.
    base = [top.name] if top.name else []
    pending: list[tuple[list[str], Path, int]] = [(base, top, 0)]
    seen = 0
    while pending:
        parts, path, level = pending.pop(0)
        try:
            entries = sorted(os.scandir(path), key=lambda e: e.name.casefold())
        except OSError:
            found.skip("/".join(parts) or str(path), "couldn't be opened")
            continue
        for entry in entries:
            seen += 1
            if seen > MAX_WALK_ENTRIES:
                found.skip(top.name or str(top), f"only the first {MAX_WALK_ENTRIES} entries")
                return
            if _hidden(entry.name):
                continue
            is_link = entry.is_symlink() or (
                hasattr(os.path, "isjunction") and os.path.isjunction(entry.path)
            )
            if is_link:
                found.skip(entry.name, "a link (not followed)")
            elif entry.is_dir(follow_symlinks=False):
                if level + 1 >= MAX_WALK_DEPTH:
                    found.skip(entry.name, f"more than {MAX_WALK_DEPTH} folders deep")
                else:
                    pending.append(([*parts, entry.name], Path(entry.path), level + 1))
            elif entry.is_file(follow_symlinks=False):
                suffix = Path(entry.name).suffix.lower()
                if suffix not in extensions:
                    found.skip(entry.name, _reason(suffix, video))
                elif found.full:
                    found.skip(entry.name, f"not added: only {MAX_SOUNDS} sounds at a time")
                elif not (name := clean_name(entry.name, keep_suffix=True)):
                    found.skip(entry.name, "its name can't be used")
                else:
                    found.sources.append(Source(Path(entry.path), name, _folder_from(parts)))


def _entry_count(path: Path) -> int | None:
    """How many entries the zip says it has, read from its end record before the whole list
    is loaded (so a zip claiming millions of entries is refused quickly). None if unknown."""
    try:
        with open(path, "rb") as f:
            end = zipfile._EndRecData(f)  # noqa: SLF001 - stdlib helper, present since 2.x
    except (AttributeError, OSError, zipfile.BadZipFile):
        return None
    if not end:
        return None
    try:
        return int(end[zipfile._ECD_ENTRIES_TOTAL])  # noqa: SLF001
    except (AttributeError, IndexError, TypeError, ValueError):
        return None


def _find_in_zip(
    path: Path, extensions: tuple[str, ...], video: tuple[str, ...], found: Found
) -> None:
    count = _entry_count(path)
    if count is not None and count > MAX_ZIP_ENTRIES:
        found.skip(path.name, f"has more than {MAX_ZIP_ENTRIES} files in it")
        return
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, EOFError, RuntimeError):
        found.skip(path.name, "not a zip file that can be read")
        return
    if len(infos) > MAX_ZIP_ENTRIES:
        found.skip(path.name, f"has more than {MAX_ZIP_ENTRIES} files in it")
        return

    wanted: list[tuple[int, str, list[str], str]] = []  # (index, entry name, folders, name)
    for i, info in enumerate(infos):
        name = info.filename.replace("\\", "/")
        if info.is_dir() or "\x00" in name:
            continue
        if len(name) > MAX_ENTRY_NAME_CHARS or name.count("/") > MAX_ENTRY_LEVELS:
            found.skip(name.rpartition("/")[2][:100], "a path that's too long")
            continue
        parts = [p for p in name.split("/") if p not in ("", ".")]
        if not parts:
            continue
        if ".." in parts:
            found.skip(name, "an unsafe path in the zip")
            continue
        if any(_hidden(p) for p in parts):
            continue
        if stat.S_ISLNK(info.external_attr >> 16):
            found.skip(parts[-1], "a link (not followed)")
            continue
        suffix = Path(parts[-1]).suffix.lower()
        if suffix not in extensions:
            found.skip(parts[-1], _reason(suffix, video))
        elif info.flag_bits & 0x1:
            found.skip(parts[-1], "password-protected")
        elif info.file_size > MAX_FILE_BYTES:
            found.skip(parts[-1], f"bigger than {MAX_FILE_BYTES // (1024 * 1024)} MB")
        elif not (clean := clean_name(parts[-1], keep_suffix=True)):
            found.skip(parts[-1], "its name can't be used")
        else:
            wanted.append((i, info.filename, parts[:-1], clean))

    # One top folder holding every sound (whatever its case) is used as the folder, spelled as
    # it is first seen; otherwise, or if its name is unusable, the zip's own name.
    tops = {folders[0].casefold() if folders else None for _, _, folders, _ in wanted}
    top = wanted[0][2][0] if len(tops) == 1 and None not in tops else None
    use_top = top is not None and clean_name(top) != ""
    for index, entry_name, folders, clean in wanted:
        if found.full:
            found.skip(clean, f"not added: only {MAX_SOUNDS} sounds at a time")
            continue
        levels = [top, *folders[1:]] if use_top else [path.stem, *folders]
        folder = _folder_from(levels)
        found.sources.append(Source(path, clean, folder, member=index, member_name=entry_name))


# --------------------------------------------------------------------------- extracting


def remove_stale_temp(max_age_s: float = 24 * 3600) -> None:
    """Delete temp folders left by an import that was killed (older than *max_age_s*)."""
    root = Path(tempfile.gettempdir())
    with contextlib.suppress(OSError):
        for entry in os.scandir(root):
            if not entry.name.startswith(TEMP_PREFIX) or not _plain_dir(entry):
                continue
            with contextlib.suppress(OSError):
                if time.time() - entry.stat(follow_symlinks=False).st_mtime > max_age_s:
                    shutil.rmtree(entry.path, ignore_errors=True)


def _plain_dir(entry: os.DirEntry) -> bool:
    if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
        return False
    return not (hasattr(os.path, "isjunction") and os.path.isjunction(entry.path))


class Extractor:
    """Gives each Source as a file on disk, taking zip entries out into *temp* one at a time.

    Use as a context manager; call discard() on each file once it has been used, so at most
    one extracted sound is on disk at a time.
    """

    def __init__(self, temp: Path):
        self.temp = Path(temp)
        self.total = 0
        self._zips: dict[Path, zipfile.ZipFile] = {}
        self._count = 0

    def __enter__(self) -> Extractor:
        return self

    def __exit__(self, *exc) -> None:
        for zf in self._zips.values():
            with contextlib.suppress(Exception):
                zf.close()
        self._zips.clear()

    def local_file(self, source: Source) -> Path:
        """A file holding *source*. Raises Skip if just this one can't be had, IncomingError
        if nothing more should be tried."""
        if source.member is None:
            if not source.path.is_file():
                raise Skip("no longer there")
            return source.path
        zf = self._open(source.path)
        infos = zf.infolist()
        if source.member >= len(infos) or infos[source.member].filename != source.member_name:
            raise Skip("the zip changed since it was opened")
        info = infos[source.member]
        if info.file_size > MAX_FILE_BYTES:
            raise Skip(f"bigger than {MAX_FILE_BYTES // (1024 * 1024)} MB")
        if shutil.disk_usage(self.temp).free < info.file_size + FREE_SPACE_MARGIN:
            raise IncomingError("There isn't enough free space on this PC to unzip the sounds.")

        self._count += 1
        folder = self.temp / str(self._count)
        folder.mkdir()
        out = folder / source.name  # a cleaned name in a fresh folder: never a path from the zip
        written = 0
        try:
            with zf.open(info) as src, open(out, "xb") as dst:
                while chunk := src.read(_CHUNK):
                    written += len(chunk)
                    if written > MAX_FILE_BYTES:
                        raise Skip(f"bigger than {MAX_FILE_BYTES // (1024 * 1024)} MB")
                    if self.total + written > MAX_TOTAL_BYTES:
                        limit = MAX_TOTAL_BYTES // (1024**3)
                        raise IncomingError(f"The zip files hold more than {limit} GB of sounds.")
                    dst.write(chunk)
                    procs.check_cancelled()
        except (Skip, IncomingError, procs.Cancelled):
            self._remove(out)
            raise
        except (zipfile.BadZipFile, EOFError, zlib.error) as exc:
            self._remove(out)
            raise Skip("damaged in the zip") from exc
        except NotImplementedError as exc:
            self._remove(out)
            raise Skip("packed in a way that can't be unzipped") from exc
        except RuntimeError as exc:  # encrypted (zipfile says so with a RuntimeError)
            self._remove(out)
            raise Skip("password-protected") from exc
        except BaseException:
            self._remove(out)
            raise
        self.total += written
        return out

    def discard(self, local: Path) -> None:
        """Delete *local* if this extractor made it (files on disk are left alone)."""
        if Path(local).is_relative_to(self.temp):
            self._remove(Path(local))

    def _open(self, path: Path) -> zipfile.ZipFile:
        zf = self._zips.get(path)
        if zf is None:
            try:
                zf = zipfile.ZipFile(path)
            except (zipfile.BadZipFile, OSError, ValueError, EOFError) as exc:
                raise Skip("the zip can't be read any more") from exc
            self._zips[path] = zf
        return zf

    @staticmethod
    def _remove(path: Path) -> None:
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            path.parent.rmdir()
