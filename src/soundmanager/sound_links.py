"""Which default sounds and contact ringtones use a sound file, and keeping them when it changes.

Settings and contacts name a sound by its MediaStore ID. Deleting the file, or replacing it (a
new file renamed over the old name), retires that ID, and Android quietly falls back to the
phone's default sound for everything that used it. So before a delete the user is told what
uses the file, and after a replace those settings and contacts are moved to the new file.

A default sound or contact uses a file when its sound URI names the file's MediaStore ID. Only
if that ID no longer exists (the file was replaced on the phone) does Samsung's
*_CONSTANT_PATH decide, as the phone itself then does; a leftover *_CONSTANT_PATH next to a
silent, built-in or other app's sound means nothing.

Moving them is disconnect-safe: each default sound is read again right before it is moved and
only moved if it still uses the old file, then goes through phone_sounds.set_default
(journaled), and each contact is one atomic write that only happens if the contact still
points at the old file. If the phone drops midway, whatever wasn't moved yet simply uses the
phone's default sound, and the caller is told which.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import phone_contacts, phone_sounds
from .adb import AdbDevice, AdbError, to_storage_path
from .journal import Journal

# How each setting reads in a sentence ("your default ringtone").
_KEY_NAMES = {
    "ringtone": "ringtone",
    "ringtone_2": "SIM 2 ringtone",
    "notification_sound": "notification sound",
    "notification_sound_2": "SIM 2 notification sound",
    "alarm_alert": "alarm",
}


@dataclass(frozen=True)
class SoundLinks:
    path: str  # the file on the phone (/sdcard/...)
    media_id: int | None  # its MediaStore ID (None if the phone hasn't catalogued it)
    defaults: tuple[str, ...] = ()  # setting keys that use it (phone_sounds.SOUND_KEYS)
    contacts: tuple[int, ...] = ()  # contact IDs whose ringtone it is

    def __bool__(self) -> bool:
        return bool(self.defaults or self.contacts)

    def describe(self) -> str:
        """E.g. "the ringtone for 2 contacts and your default notification sound"."""
        parts = []
        if self.contacts:
            n = len(self.contacts)
            parts.append(f"the ringtone for {n} contact{'s' if n != 1 else ''}")
        if self.defaults:
            names = [_KEY_NAMES.get(k, k) for k in self.defaults]
            joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
            parts.append(f"your default {joined}")
        return " and ".join(parts)


class _DefaultCheck:
    """Whether a default sound uses a file (see the module docstring)."""

    def __init__(self, dev: AdbDevice):
        self.dev = dev
        self._user: int | None = None  # the phone's current user, asked once if needed
        self._resolves: dict[int, bool] = {}  # MediaStore ID -> still exists

    def _setting_id(self, uri: str | None) -> int | None:
        if self._user is None and phone_sounds.names_user(uri):
            self._user = phone_sounds.current_user(self.dev)
        return phone_sounds.external_media_id(uri, self._user or 0)

    def uses(self, d: phone_sounds.DefaultSound, path: str, media_id: int | None) -> bool:
        setting_id = self._setting_id(d.uri)
        if setting_id is None:
            return False  # silent, a built-in sound, or anything else: no file of ours
        if setting_id == media_id:
            return True
        # The ID it names is gone: the phone goes by Samsung's *_CONSTANT_PATH (which
        # get_default put in d.path only in this case).
        if d.path is None or d.path != to_storage_path(path):
            return False
        if setting_id not in self._resolves:
            self._resolves[setting_id] = phone_sounds.media_by_id(self.dev, setting_id) is not None
        return not self._resolves[setting_id]


def find_links(dev: AdbDevice, paths: list[str]) -> dict[str, SoundLinks]:
    """What uses each of the files at *paths*: default sounds and contact ringtones."""
    media = {p: phone_sounds.media_for_path(dev, p) for p in paths}
    defaults: list[phone_sounds.DefaultSound] = [
        phone_sounds.get_default(dev, key)
        for sound in phone_sounds.SOUND_KEYS
        for key in phone_sounds.available_keys(dev, sound)
    ]
    contacts = phone_contacts.list_contacts(dev) if any(media.values()) else []
    user = phone_sounds.uri_user(dev, [c.ringtone for c in contacts])
    check = _DefaultCheck(dev)
    links = {}
    for path in paths:
        item = media[path]
        media_id = item.id if item else None
        keys = tuple(d.key for d in defaults if check.uses(d, path, media_id))
        ids = tuple(
            sorted(
                c.id
                for c in contacts
                if media_id is not None
                and phone_sounds.external_media_id(c.ringtone, user) == media_id
            )
        )
        links[path] = SoundLinks(path, media_id, keys, ids)
    return links


@dataclass
class Relinked:
    """What happened to a file's links after it was replaced."""

    moved: list[str] = field(default_factory=list)  # e.g. "your default ringtone"
    lost: SoundLinks | None = None  # links that now use the phone's default sound


def relink(
    dev: AdbDevice, links: SoundLinks, new_path: str, journal: Journal | None = None
) -> Relinked:
    """Point the default sounds and contacts in *links* at the file now at *new_path* (the
    replacement of links.path), once the phone has catalogued it. Each one is moved only if it
    still uses the old file: one changed since *links* was found (on the phone, or by another
    upload) is left alone.

    Raises AdbError if the phone disconnects; the exception's `relinked` attribute then says
    what was moved and what wasn't.
    """
    result = Relinked()
    defaults, contacts = list(links.defaults), list(links.contacts)
    try:
        new = None
        for candidate in dict.fromkeys([new_path, links.path]):  # its name may keep the old case
            new = phone_sounds.media_for_path(dev, candidate)
            if new is not None:
                new_path = candidate
                break
        if new is None:
            new = phone_sounds.find_media(dev, new_path)  # wait briefly for the phone to index it
        if new.id == links.media_id:
            return result  # the phone kept the same entry: nothing broke
        check = _DefaultCheck(dev)
        while defaults:
            key = defaults[0]
            # Read it again right before moving it (compare-and-set, like the contacts below).
            if check.uses(phone_sounds.get_default(dev, key), links.path, links.media_id):
                phone_sounds.set_default(dev, key, new_path, journal)
                result.moved.append(f"your default {_KEY_NAMES.get(key, key)}")
            defaults.pop(0)
        moved_contacts = 0
        while contacts:
            if links.media_id is not None and phone_contacts.repoint_ringtone(
                dev, contacts[0], links.media_id, new.id
            ):
                moved_contacts += 1
            contacts.pop(0)
        if moved_contacts:
            s = "s" if moved_contacts != 1 else ""
            result.moved.append(f"the ringtone for {moved_contacts} contact{s}")
    except AdbError as exc:
        result.lost = SoundLinks(links.path, links.media_id, tuple(defaults), tuple(contacts))
        exc.relinked = result  # type: ignore[attr-defined]
        raise
    return result
