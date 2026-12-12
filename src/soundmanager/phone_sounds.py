"""Read and change the phone's default ringtone, notification, and alarm sounds over ADB.

Android stores each default as a MediaStore content URI in `Settings.System` (e.g. `ringtone`).
Samsung (One UI) also keeps companion keys next to it, which its own Settings app writes:

    ringtone                  content://0@media/external/audio/media/<id>?highlight_offset=0&title=<t>
    ringtone_CONSTANT_PATH    ?path=<url-encoded file path>   (survives MediaStore ID changes)
    ringtone_set              1
    ringtone_2 ...            the same for SIM 2 on dual-SIM phones

We write the companion keys only when the phone already has them, so other phones just get the
standard key. Every command sent to the phone is built from validated values and shell-quoted.
"""

from __future__ import annotations

import contextlib
import re
import shlex
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, quote, urlsplit

from .adb import (
    SOUND_FOLDERS,
    STORAGE_ROOT,
    AdbDevice,
    AdbError,
    is_in_sound_folder,
    to_storage_path,
)
from .journal import Journal

# Standard Settings.System keys per sound type (index 0 = SIM 1 / only SIM).
SOUND_KEYS: dict[str, tuple[str, ...]] = {
    "ringtone": ("ringtone", "ringtone_2"),
    "notification": ("notification_sound", "notification_sound_2"),
    "alarm": ("alarm_alert",),
}
ALLOWED_KEYS = frozenset(k for keys in SOUND_KEYS.values() for k in keys)
COMPANION_SUFFIXES = ("_CONSTANT_PATH", "_set")

MEDIA_URI = "content://media/external/audio/media"
INTERNAL_MEDIA_URI = "content://media/internal/audio/media"
_ROW = re.compile(r"^Row: \d+ _id=(\d+), title=(.*), _data=(.*)$")


@dataclass(frozen=True)
class MediaItem:
    id: int
    title: str
    path: str  # absolute path on the phone, e.g. /storage/emulated/0/Ringtones/x.mp3


@dataclass(frozen=True)
class DefaultSound:
    key: str
    uri: str | None
    title: str
    path: str | None  # the file in shared storage; None for built-in sounds or if unknown


# ---------------------------------------------------------------------------- pure helpers


def sql_quote(value: str) -> str:
    """Quote a string literal for a SQLite WHERE clause."""
    return "'" + value.replace("'", "''") + "'"


def parse_media_rows(output: str) -> list[MediaItem]:
    items = []
    for line in output.splitlines():
        m = _ROW.match(line.strip())
        if m:
            items.append(MediaItem(int(m.group(1)), m.group(2), m.group(3)))
    return items


def build_sound_uri(user_id: int, media_id: int, title: str) -> str:
    """Same shape Samsung's sound picker writes for a file in shared storage."""
    return (
        f"content://{user_id}@media/external/audio/media/{media_id}"
        f"?highlight_offset=0&title={quote(title, safe='')}"
    )


def build_constant_path(storage_path: str) -> str:
    return "?path=" + quote(storage_path, safe="")


def parse_default(key: str, uri: str | None, constant_path: str | None) -> DefaultSound:
    title, path = "", None
    if uri:
        title = parse_qs(urlsplit(uri).query).get("title", [""])[0]
    if constant_path:
        path = parse_qs(urlsplit(constant_path).query).get("path", [None])[0]
    if not title and path:
        title = path.rsplit("/", 1)[-1]
    if uri is None:
        title = "(silent)"
    return DefaultSound(key, uri, title, path)  # title may be "" until resolved


def _check_key(key: str) -> None:
    if key not in ALLOWED_KEYS:
        raise AdbError(f"Not a sound setting: {key!r}")


# ---------------------------------------------------------------------------- phone access


def _settings_get(dev: AdbDevice, key: str) -> str | None:
    value = dev.shell(f"settings get system {shlex.quote(key)}").strip()
    return None if value in ("", "null") else value


def _settings_put(dev: AdbDevice, key: str, value: str | None) -> None:
    if value is None:
        dev.shell(f"settings delete system {shlex.quote(key)}")
    else:
        dev.shell(f"settings put system {shlex.quote(key)} {shlex.quote(value)}")


def current_user(dev: AdbDevice) -> int:
    out = dev.shell("am get-current-user").strip()
    if not out.isdigit():
        raise AdbError(f"Unexpected user id from phone: {out!r}")
    return int(out)


def media_for_path(dev: AdbDevice, remote_path: str) -> MediaItem | None:
    """The MediaStore entry for a file, or None if the phone hasn't catalogued it."""
    storage_path = to_storage_path(remote_path)
    where = f"_data={sql_quote(storage_path)}"
    cmd = (
        f"content query --uri {MEDIA_URI} --projection _id:title:_data --where {shlex.quote(where)}"
    )
    rows = [r for r in parse_media_rows(dev.shell(cmd)) if r.path == storage_path]
    return rows[0] if rows else None


def media_by_id(dev: AdbDevice, media_id: int) -> MediaItem | None:
    """The shared-storage MediaStore entry with this ID, or None if there is none."""
    out = dev.shell(f"content query --uri {MEDIA_URI}/{int(media_id)} --projection _id:title:_data")
    rows = [r for r in parse_media_rows(out) if r.id == int(media_id)]
    return rows[0] if rows else None


def find_media(dev: AdbDevice, remote_path: str, wait: float = 5.0) -> MediaItem:
    """Look up a file in MediaStore, waiting briefly for a fresh upload to be indexed."""
    deadline = time.monotonic() + wait
    while True:
        if (item := media_for_path(dev, remote_path)) is not None:
            return item
        if time.monotonic() >= deadline:
            raise AdbError(f"The phone hasn't indexed {remote_path} yet. Try again in a moment.")
        time.sleep(0.5)


def available_keys(dev: AdbDevice, sound: str) -> list[str]:
    """Keys for this sound type that exist on the phone (e.g. SIM 2 only on dual-SIM phones)."""
    keys = SOUND_KEYS[sound]
    return [keys[0], *(k for k in keys[1:] if _settings_get(dev, k) is not None)]


# A sound in shared storage, as stored in settings and contacts: content://media/external/...,
# optionally for a user (content://0@media/...) or naming the primary volume (external_primary).
_EXTERNAL_ID = re.compile(
    r"^content://(?:\d+@)?media/external(?:_primary)?/audio/media/(\d+)(?:[?#]|$)"
)
_INTERNAL_ID = re.compile(r"^content://(?:\d+@)?media/internal/audio/media/(\d+)(?:[?#]|$)")


def external_media_id(uri: str | None) -> int | None:
    """The MediaStore ID of a shared-storage sound URI, else None (built-in sound, other)."""
    m = _EXTERNAL_ID.match(uri or "")
    return int(m.group(1)) if m else None


def get_default(dev: AdbDevice, key: str) -> DefaultSound:
    _check_key(key)
    uri = _settings_get(dev, key)
    sound = parse_default(key, uri, _settings_get(dev, key + "_CONSTANT_PATH"))
    if (media_id := external_media_id(uri)) is not None:
        # The setting itself names the file by its MediaStore ID, and that is what the phone
        # plays. Samsung's *_CONSTANT_PATH can be stale (apps that set a default usually write
        # only the main key), so it is used only when the ID no longer resolves.
        item = media_by_id(dev, media_id)
        if item is not None:
            title = parse_default(key, uri, None).title or item.title
            sound = DefaultSound(key, uri, title, item.path)
    elif uri and (m := _INTERNAL_ID.match(uri)):
        # A built-in sound, whatever a leftover *_CONSTANT_PATH says.
        title = parse_default(key, uri, None).title
        if not title:
            out = dev.shell(
                f"content query --uri {INTERNAL_MEDIA_URI}/{int(m.group(1))} "
                "--projection _id:title:_data"
            )
            title = next((r.title for r in parse_media_rows(out)), "")
        sound = DefaultSound(key, uri, title, None)
    if not sound.title:
        sound = DefaultSound(key, uri, uri or "(silent)", sound.path)
    return sound


Snapshot = dict[str, str | None]


def _check_snapshot_keys(snapshot: Snapshot) -> None:
    for k in snapshot:
        _check_key(k.removesuffix("_CONSTANT_PATH").removesuffix("_set"))


def _put_command(key: str, value: str | None) -> str:
    if value is None:
        return f"settings delete system {shlex.quote(key)}"
    return f"settings put system {shlex.quote(key)} {shlex.quote(value)}"


def _read(dev: AdbDevice, keys) -> Snapshot:
    return {k: _settings_get(dev, k) for k in keys}


def _apply(dev: AdbDevice, values: Snapshot) -> None:
    """Write all *values* in ONE shell command so they land together (milliseconds apart)."""
    _check_snapshot_keys(values)
    dev.shell(" && ".join(_put_command(k, v) for k, v in values.items()))


def _apply_journaled(dev: AdbDevice, new: Snapshot, journal: Journal | None) -> Snapshot:
    """Apply *new* settings all-or-nothing. Returns the previous values.

    The old and new values are journaled on the PC first. If the phone disconnects midway and
    can't be restored right away, recover_pending() finishes the rollback when it reconnects.
    """
    # Never stack a new change on an unresolved one. If that repaired something, the user is
    # told (the window shows the journal's notes once this task is done).
    if journal is not None and (note := recover_pending(dev, journal)):
        journal.add_note(note)
    old = _read(dev, new)
    if journal is not None:
        journal.save(
            dev.phone_id, {"kind": "settings", "old": old, "new": new, "time": time.time()}
        )
    try:
        _apply(dev, new)
        if _read(dev, new) != new:
            raise AdbError("The phone did not accept the new setting; nothing was changed.")
    except AdbError:
        with contextlib.suppress(AdbError):  # roll back now if the phone is still there
            _apply(dev, old)
            if _read(dev, old) == old and journal is not None:
                journal.clear(dev.phone_id)
        raise
    if journal is not None:
        journal.clear(dev.phone_id)
    return old


def repair_titles(dev: AdbDevice) -> int:
    """Rescan sounds whose catalogue title is still a hidden temp-file name. Returns the count.

    Uploads are renamed from a hidden temp file; normally they are rescanned right away, but a
    disconnect at exactly that moment could leave a title like ".3e6484e6cbef" in sound pickers.
    """
    fixed = 0
    for folder in SOUND_FOLDERS.values():
        prefix = to_storage_path(folder) + "/"
        where = f"_data LIKE {sql_quote(prefix + '%')} AND title LIKE '.%'"
        out = dev.shell(
            f"content query --uri {MEDIA_URI} --projection _id:title:_data "
            f"--where {shlex.quote(where)}"
        )
        for row in parse_media_rows(out):
            name = row.path.rsplit("/", 1)[-1]
            remote = row.path.replace(STORAGE_ROOT, "/sdcard", 1)
            if not name.startswith(".") and is_in_sound_folder(remote):
                dev.rescan(remote)
                fixed += 1
    return fixed


# An interrupted change older than this is forgotten rather than repaired: by then the phone's
# settings have most likely been changed on purpose since.
JOURNAL_MAX_AGE = 24 * 60 * 60


def recover_pending(dev: AdbDevice, journal: Journal) -> str | None:
    """Resolve a change that a disconnect interrupted. Returns a message if anything was fixed.

    It is rolled back only if it is genuinely half-applied: every setting still holds either
    its value from before the change or the new one, and they're a mix. If any setting holds
    something else, someone changed it since (e.g. picked another ringtone on the phone), so
    the phone is left alone. Entries more than a day old are dropped without touching anything.
    """
    entry = journal.load(dev.phone_id)
    if not entry or entry.get("kind") != "settings":
        return None
    old, new = entry.get("old"), entry.get("new")
    try:
        if not (isinstance(old, dict) and isinstance(new, dict)) or set(old) != set(new):
            raise AdbError("bad entry")
        _check_snapshot_keys(new)
        if not all(v is None or isinstance(v, str) for v in [*old.values(), *new.values()]):
            raise AdbError("bad entry")
    except AdbError:
        journal.clear(dev.phone_id)  # tampered or corrupt entry: refuse to act on it
        return None
    # Entries written before timestamps were added have none. Acting on them is still safe:
    # the check below only ever undoes a mix of exactly the journaled values.
    saved = entry.get("time")
    if isinstance(saved, (int, float)) and abs(time.time() - saved) > JOURNAL_MAX_AGE:
        journal.clear(dev.phone_id)
        return None
    current = _read(dev, new)
    half_applied = (
        all(current[k] in (old[k], new[k]) for k in new) and current != new and current != old
    )
    if half_applied:
        _apply(dev, old)
    journal.clear(dev.phone_id)
    return "A sound change interrupted by a disconnect was rolled back." if half_applied else None


def set_default(
    dev: AdbDevice, key: str, remote_path: str, journal: Journal | None = None
) -> Snapshot:
    """Make the file at *remote_path* the default for *key*. Returns the old values for undo."""
    _check_key(key)
    if not is_in_sound_folder(remote_path):
        raise AdbError(f"Only files in the phone's sound folders can be used: {remote_path}")

    media = find_media(dev, remote_path)
    uri = build_sound_uri(current_user(dev), media.id, media.title)
    values: Snapshot = {key: uri}

    # Samsung companion keys, only if the phone already uses them.
    for suffix in COMPANION_SUFFIXES:
        if _settings_get(dev, key + suffix) is not None:
            values[key + suffix] = (
                build_constant_path(media.path) if suffix == "_CONSTANT_PATH" else "1"
            )
    return _apply_journaled(dev, values, journal)


def restore(dev: AdbDevice, snapshot: Snapshot, journal: Journal | None = None) -> None:
    """Undo a set_default() using the snapshot it returned."""
    _check_snapshot_keys(snapshot)
    _apply_journaled(dev, snapshot, journal)
