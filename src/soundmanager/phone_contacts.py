"""Per-contact ringtones over ADB (the adb shell user is granted contacts access on Android).

Privacy: only each contact's ID, display name, "has a phone number" flag, and custom ringtone are
read; phone numbers are never fetched. Names are kept in memory for display and must never be
logged, written to files, or included in error messages.
"""

from __future__ import annotations

import re
import shlex
from collections import Counter
from dataclasses import dataclass

from .adb import AdbDevice, AdbError, is_in_sound_folder, output_lines
from .phone_sounds import (
    INTERNAL_MEDIA_URI,
    MEDIA_PROJECTION,
    MEDIA_URI,
    external_media_id,
    find_media,
    media_ref,
    parse_media_rows,
    unique_rows,
    uri_user,
)

CONTACTS_URI = "content://com.android.contacts/contacts"

# display_name is projected last so commas inside names can't confuse the parser.
_PROJECTION = "_id:has_phone_number:custom_ringtone:display_name"
_ROW = re.compile(
    r"^Row: (\d+) _id=(\d+), has_phone_number=(\w*), custom_ringtone=(.*?), display_name=(.*)$"
)
_ID_ROW = re.compile(r"^Row: \d+ _id=(\d+)$")


@dataclass(frozen=True)
class Contact:
    id: int
    name: str
    has_phone: bool
    ringtone: str | None  # content URI, or None for "use the phone's default ringtone"


def _null(value: str) -> str | None:
    return None if value in ("", "NULL") else value


def _rows(output: str) -> list[tuple[int, Contact]]:
    """(row number, contact) for each line that looks like a row, in output order."""
    rows = []
    for line in output_lines(output):  # "\n" only: a name may hold other line breaks
        m = _ROW.match(line.strip())
        if m:
            contact = Contact(
                id=int(m.group(2)),
                name=_null(m.group(5)) or "(no name)",
                has_phone=m.group(3) == "1",
                ringtone=_null(m.group(4)),
            )
            rows.append((int(m.group(1)), contact))
    return rows


def parse_contacts(output: str, ids: list[int] | None = None) -> list[Contact]:
    """Contacts from a `content query`, sorted by name.

    The output is one line per row, so a name with a line break in it could add a made-up
    "row". With *ids* (the contact IDs from a separate query that returns nothing else, so
    nothing in it can be faked), only rows for those IDs are kept, and an ID or row number
    that shows up twice is dropped as ambiguous (list_contacts reads those one by one).
    """
    rows = _rows(output)
    if ids is not None:
        known = set(ids)
        id_count = Counter(c.id for _n, c in rows)
        row_count = Counter(n for n, _c in rows)
        rows = [
            (n, c)
            for n, c in rows
            if c.id in known and id_count[c.id] == 1 and row_count[n] == 1 and n < len(ids)
        ]
    return sorted((c for _n, c in rows), key=lambda c: c.name.casefold())


def _contact_ids(dev: AdbDevice) -> list[int]:
    out = dev.shell(f"content query --uri {CONTACTS_URI} --projection _id")
    return [int(m.group(1)) for line in output_lines(out) if (m := _ID_ROW.match(line.strip()))]


def _read_contact(dev: AdbDevice, contact_id: int) -> Contact | None:
    """One contact, or None if it doesn't exist. Only the first line of the output is used:
    the contact's own row always starts there, so nothing in its name can replace it."""
    out = dev.shell(
        f"content query --uri {CONTACTS_URI}/{int(contact_id)} --projection {_PROJECTION}"
    )
    rows = _rows(output_lines(out.strip())[0])
    return rows[0][1] if rows and rows[0][1].id == int(contact_id) else None


def list_contacts(dev: AdbDevice) -> list[Contact]:
    ids = _contact_ids(dev)
    out = dev.shell(f"content query --uri {CONTACTS_URI} --projection {_PROJECTION}")
    contacts = parse_contacts(out, ids)
    # Contacts dropped as ambiguous (their row was imitated in another contact's name).
    missing = set(ids) - {c.id for c in contacts}
    for contact_id in sorted(missing & {c.id for _n, c in _rows(out)}):
        if (c := _read_contact(dev, contact_id)) is not None:
            contacts.append(c)
    return sorted(contacts, key=lambda c: c.name.casefold())


def get_contact_ringtone(dev: AdbDevice, contact_id: int) -> str | None:
    contact = _read_contact(dev, contact_id)
    if contact is None:
        raise AdbError("That contact no longer exists on the phone.")
    return contact.ringtone


def contacts_using(dev: AdbDevice, media_id: int) -> list[int]:
    """IDs of the contacts whose ringtone is the shared-storage sound with this MediaStore ID."""
    contacts = list_contacts(dev)
    user = uri_user(dev, [c.ringtone for c in contacts])
    return sorted(c.id for c in contacts if external_media_id(c.ringtone, user) == int(media_id))


def repoint_ringtone(dev: AdbDevice, contact_id: int, old_id: int, new_id: int) -> bool:
    """Move a contact's ringtone from the sound with MediaStore ID *old_id* to *new_id* (the
    same file after it was replaced). Only if it still points at *old_id*, so a change made
    meanwhile is never overwritten. One atomic write. Returns True if it was changed."""
    current = get_contact_ringtone(dev, contact_id)
    if external_media_id(current, uri_user(dev, [current])) != int(old_id):
        return False
    _write_ringtone(dev, contact_id, ringtone_uri(new_id))
    return True


def ringtone_uri(media_id: int) -> str:
    """Same form the phone's Contacts app stores."""
    return f"{MEDIA_URI}/{int(media_id)}"


def describe_ringtones(dev: AdbDevice, uris: set[str]) -> dict[str, str]:
    """Map ringtone URIs to file names (shared storage) or titles (built-in sounds)."""
    user = uri_user(dev, uris)
    refs = {uri: media_ref(uri, user) for uri in uris}
    ids: dict[str, set[int]] = {"external": set(), "internal": set()}
    for ref in refs.values():
        if ref is not None:
            ids[ref[0]].add(ref[1])

    found: dict[tuple[str, int], str] = {}
    for volume, base in (("external", MEDIA_URI), ("internal", INTERNAL_MEDIA_URI)):
        if not ids[volume]:
            continue
        where = "_id IN (" + ",".join(str(i) for i in sorted(ids[volume])) + ")"
        out = dev.shell(
            f"content query --uri {base} --projection {MEDIA_PROJECTION} "
            f"--where {shlex.quote(where)}"
        )
        for row in unique_rows(parse_media_rows(out)).values():
            label = row.path.rsplit("/", 1)[-1] if volume == "external" else row.title
            found[(volume, row.id)] = label

    return {
        uri: found.get(ref, "(missing sound file)") if ref else "(unknown sound)"
        for uri, ref in refs.items()
    }


def ringtone_paths(dev: AdbDevice, uris: set[str]) -> dict[str, str]:
    """Map ringtone URIs of files in shared storage to their paths on the phone.

    Built-in sounds and missing files are left out.
    """
    user = uri_user(dev, uris)
    ids: dict[int, list[str]] = {}
    for uri in uris:
        if (media_id := external_media_id(uri, user)) is not None:
            ids.setdefault(media_id, []).append(uri)
    if not ids:
        return {}
    where = "_id IN (" + ",".join(str(i) for i in sorted(ids)) + ")"
    out = dev.shell(
        f"content query --uri {MEDIA_URI} --projection {MEDIA_PROJECTION} "
        f"--where {shlex.quote(where)}"
    )
    rows = unique_rows(parse_media_rows(out))
    return {uri: row.path for row in rows.values() for uri in ids.get(row.id, [])}


def _write_ringtone(dev: AdbDevice, contact_id: int, uri: str | None) -> None:
    binding = "custom_ringtone:n:" if uri is None else f"custom_ringtone:s:{uri}"
    dev.shell(
        f"content update --uri {CONTACTS_URI}/{int(contact_id)} --bind {shlex.quote(binding)}"
    )
    if get_contact_ringtone(dev, contact_id) != uri:
        raise AdbError("The phone did not accept the contact ringtone change.")


def set_contact_ringtone(dev: AdbDevice, contact_id: int, remote_path: str | None) -> str | None:
    """Give a contact the sound at *remote_path* (None = phone's default). Returns the old URI.

    A single `content update` is atomic on the phone, so a disconnect can't half-apply it.
    """
    uri = None
    if remote_path is not None:
        if not is_in_sound_folder(remote_path):
            raise AdbError("Only files in the phone's sound folders can be used.")
        uri = ringtone_uri(find_media(dev, remote_path).id)
    old = get_contact_ringtone(dev, contact_id)
    if old != uri:
        _write_ringtone(dev, contact_id, uri)
    return old


def restore_contact_ringtone(dev: AdbDevice, contact_id: int, old_uri: str | None) -> None:
    """Undo: put back a previous custom_ringtone value (validated before writing)."""
    if old_uri is not None and (
        not old_uri.startswith(("content://", "file://")) or "\n" in old_uri
    ):
        raise AdbError("Refusing to restore an unexpected ringtone value.")
    if get_contact_ringtone(dev, contact_id) != old_uri:
        _write_ringtone(dev, contact_id, old_uri)
