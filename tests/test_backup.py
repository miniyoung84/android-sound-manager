"""Backup and restore, against in-memory fake phones (all names and data are made up)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path, PurePosixPath

import pytest
from fakes import FakePhone

from soundmanager import adb, backup, phone_contacts
from soundmanager import phone_sounds as ps
from soundmanager.journal import Journal


class PhoneWithFiles(FakePhone):
    """FakePhone plus sound files that can be listed, pulled and pushed."""

    def __init__(self, files: dict[str, bytes] | None = None, **kw):
        super().__init__(**kw)
        self.files: dict[str, bytes] = {}
        self.next_id = 100
        for path, data in (files or {}).items():
            self._store(path, data)

    def _store(self, remote: str, data: bytes) -> None:
        self.files[remote] = data
        storage = adb.to_storage_path(remote)
        if not any(m.path == storage for m in self.media):
            self.next_id += 1
            self.media.append(ps.MediaItem(self.next_id, PurePosixPath(remote).stem, storage))

    def list_dir(self, remote_dir):
        if not self.connected:
            raise self._gone()
        files = [  # like the real phone: subfolders included
            adb.RemoteFile(p, len(b), 0)
            for p, b in self.files.items()
            if p.startswith(remote_dir + "/") and adb.is_in_sound_folder(p)
        ]
        return sorted(files, key=lambda f: (f.subfolder.lower(), f.name.lower()))

    def list_all(self, remote_dir):
        if not self.connected:
            raise self._gone()
        return [  # like the real phone: everything visible, however deep
            adb.RemoteFile(p, len(b), 0)
            for p, b in self.files.items()
            if p.startswith(remote_dir + "/")
            and not any(part.startswith(".") for part in p[len(remote_dir) + 1 :].split("/"))
        ]

    def pull(self, remote, local_dir: Path) -> Path:
        if not self.connected:
            raise self._gone()
        self._wrote()  # counts as a step for disconnect simulation
        dest = local_dir / adb.safe_local_name(PurePosixPath(remote).name)
        dest.write_bytes(self.files[remote])
        return dest

    def push(
        self, local: Path, remote_dir: str, name: str | None = None, replace: bool = True
    ) -> str:
        if not self.connected:
            raise self._gone()
        name = name or local.name
        if not replace:  # like the real phone: a taken name (any spelling) gets "(2)" etc.
            taken = {adb.name_key(p) for p in self.files}
            stem, _, ext = name.rpartition(".")
            n = 2
            while adb.name_key(f"{remote_dir}/{name}") in taken:
                name = f"{stem} ({n}).{ext}"
                n += 1
        remote = f"{remote_dir}/{name}"
        assert adb.is_in_sound_folder(remote)
        self._wrote()
        self._store(remote, local.read_bytes())
        return remote

    def ringtone_file(self, key: str) -> str | None:
        """File name the setting points at (via the Samsung path key the fake keeps)."""
        d = ps.get_default(self, key)
        return PurePosixPath(d.path).name if d.path else None

    def contact_file(self, contact_id: int) -> str | None:
        uri = self.contacts[contact_id].get("ringtone")
        return PurePosixPath(phone_contacts.ringtone_paths(self, {uri})[uri]).name if uri else None


ALPHA = b"alpha tone " * 50
BRAVO = b"bravo ping " * 20


def source_phone() -> PhoneWithFiles:
    phone = PhoneWithFiles(
        {
            "/sdcard/Ringtones/Alpha: theme.mp3": ALPHA,
            "/sdcard/Notifications/bravo.ogg": BRAVO,
        },
        contacts=[
            {"id": 7, "name": "Avery Example"},
            {"id": 8, "name": "Blake Sample"},
            {"id": 9, "name": "Casey Nobody"},
        ],
    )
    ps.set_default(phone, "ringtone", "/sdcard/Ringtones/Alpha: theme.mp3")
    ps.set_default(phone, "notification_sound", "/sdcard/Notifications/bravo.ogg")
    phone_contacts.set_contact_ringtone(phone, 7, "/sdcard/Notifications/bravo.ogg")
    phone_contacts.set_contact_ringtone(phone, 8, "/sdcard/Ringtones/Alpha: theme.mp3")
    return phone


@pytest.fixture
def saved(tmp_path) -> Path:
    dest = tmp_path / "backup.zip"
    summary = backup.create_backup(source_phone(), dest)
    assert (summary.files, summary.defaults, summary.contacts) == (2, 2, 2)
    assert summary.skipped_defaults == ["alarm_alert"]  # the fake's alarm is a built-in sound
    return dest


def test_backup_holds_sounds_and_settings_but_no_numbers(saved):
    with zipfile.ZipFile(saved) as zf:
        assert zf.read("Ringtones/Alpha: theme.mp3") == ALPHA
        manifest = json.loads(zf.read("manifest.json"))
    assert manifest["defaults"]["ringtone"] == {"folder": "Ringtones", "file": "Alpha: theme.mp3"}
    assert {c["name"] for c in manifest["contacts"]} == {"Avery Example", "Blake Sample"}
    assert all(set(c) == {"id", "name", "sound"} for c in manifest["contacts"])


def test_restore_to_a_new_phone(saved, tmp_path):
    # A new phone: different contact IDs, and a different file that happens to share a name.
    phone = PhoneWithFiles(
        {"/sdcard/Ringtones/Alpha: theme.mp3": b"someone else's tone"},
        contacts=[{"id": 70, "name": "avery example"}, {"id": 80, "name": "Blake Sample"}],
    )
    with backup.open_backup(saved) as zf:
        plan = backup.plan_restore(phone, backup.read_manifest(zf))
    text = backup.describe_plan(plan)
    assert "Copy 2 sound(s)" in text and "Give 2 contact(s)" in text

    backup.restore(phone, saved, plan, Journal(tmp_path / "j"))
    assert phone.files["/sdcard/Ringtones/Alpha: theme.mp3"] == b"someone else's tone"  # kept
    assert phone.files["/sdcard/Ringtones/Alpha: theme (2).mp3"] == ALPHA
    assert phone.files["/sdcard/Notifications/bravo.ogg"] == BRAVO
    assert phone.ringtone_file("ringtone") == "Alpha: theme (2).mp3"
    assert phone.ringtone_file("notification_sound") == "bravo.ogg"
    assert phone.contact_file(70) == "bravo.ogg"  # matched by name, ignoring case
    assert phone.contact_file(80) == "Alpha: theme (2).mp3"

    # Running it again finds nothing left to do.
    with backup.open_backup(saved) as zf:
        assert backup.plan_restore(phone, backup.read_manifest(zf)).is_empty()


def test_undo_restore_puts_settings_back(saved, tmp_path):
    phone = PhoneWithFiles(
        {"/sdcard/Ringtones/mine.mp3": b"my own tone"},
        contacts=[{"id": 7, "name": "Avery Example"}, {"id": 8, "name": "Blake Sample"}],
    )
    ps.set_default(phone, "ringtone", "/sdcard/Ringtones/mine.mp3")
    phone_contacts.set_contact_ringtone(phone, 8, "/sdcard/Ringtones/mine.mp3")
    journal = Journal(tmp_path / "j")
    with backup.open_backup(saved) as zf:
        plan = backup.plan_restore(phone, backup.read_manifest(zf))
    undo = backup.restore(phone, saved, plan, journal)
    assert phone.ringtone_file("ringtone") == "Alpha: theme.mp3"
    assert phone.contact_file(7) == "bravo.ogg"

    backup.undo_restore(phone, undo, journal)
    assert phone.ringtone_file("ringtone") == "mine.mp3"
    assert phone.contact_file(7) is None  # had no ringtone of its own before
    assert phone.contact_file(8) == "mine.mp3"
    assert "/sdcard/Ringtones/Alpha: theme.mp3" in phone.files  # added sounds stay

    other = PhoneWithFiles()
    other.serial = "FAKE2"
    with pytest.raises(backup.BackupError):
        backup.undo_restore(other, undo, journal)


def test_undo_after_a_restore_cut_short(saved, tmp_path):
    phone = PhoneWithFiles({"/sdcard/Ringtones/mine.mp3": b"my own tone"})
    ps.set_default(phone, "ringtone", "/sdcard/Ringtones/mine.mp3")
    journal = Journal(tmp_path / "j")
    with backup.open_backup(saved) as zf:
        plan = backup.plan_restore(phone, backup.read_manifest(zf))
    undo = backup.RestoreUndo(phone.serial)
    # 2 uploads + 3 writes for the ringtone (Samsung keeps 3 keys), then the cable goes
    # while setting the notification sound.
    phone.disconnect_after_writes = 6
    with pytest.raises(adb.AdbError):
        backup.restore(phone, saved, plan, journal, undo)
    assert "ringtone" in undo.settings  # the change that did happen is recorded

    phone.reconnect()
    ps.recover_pending(phone, journal)
    backup.undo_restore(phone, undo, journal)
    assert phone.ringtone_file("ringtone") == "mine.mp3"


def test_restore_skips_contacts_it_cant_match_for_sure(saved):
    phone = PhoneWithFiles(
        contacts=[
            {"id": 1, "name": "Avery Example"},
            {"id": 2, "name": "Avery Example"},  # two with the same name: don't guess
        ],
    )
    with backup.open_backup(saved) as zf:
        plan = backup.plan_restore(phone, backup.read_manifest(zf))
    assert plan.contacts == [] and plan.unmatched_contacts == 2


def test_restore_interrupted_by_disconnect_can_be_finished(saved, tmp_path):
    phone = PhoneWithFiles(contacts=[{"id": 7, "name": "Avery Example"}])
    journal = Journal(tmp_path / "j")
    with backup.open_backup(saved) as zf:
        plan = backup.plan_restore(phone, backup.read_manifest(zf))
    phone.disconnect_after_writes = 2  # cable pulled after the first upload
    with pytest.raises(adb.AdbError):
        backup.restore(phone, saved, plan, journal)
    assert not any(".asm-part" in p for p in phone.files)

    phone.reconnect()
    ps.recover_pending(phone, journal)
    with backup.open_backup(saved) as zf:
        plan = backup.plan_restore(phone, backup.read_manifest(zf))
    backup.restore(phone, saved, plan, journal)
    assert phone.ringtone_file("ringtone") == "Alpha: theme.mp3"
    assert phone.contact_file(7) == "bravo.ogg"
    assert len(phone.files) == 2  # nothing uploaded twice


def test_backup_interrupted_leaves_no_file(tmp_path):
    phone = source_phone()
    phone.disconnect_after_writes = 2
    dest = tmp_path / "backup.zip"
    with pytest.raises(adb.AdbError):
        backup.create_backup(phone, dest)
    assert list(tmp_path.iterdir()) == []


# --------------------------------------------------------------------------- hostile files


def manifest(**over):
    data = {
        "format": backup.FORMAT,
        "version": backup.VERSION,
        "created": "2026-01-01T00:00:00",
        "files": [{"folder": "Ringtones", "file": "a.mp3", "size": 3}],
        "defaults": {"ringtone": {"folder": "Ringtones", "file": "a.mp3"}},
        "contacts": [],
    }
    data.update(over)
    return data


def test_valid_manifest_parses():
    m = backup.parse_manifest(manifest())
    assert m.defaults["ringtone"] == backup.SoundRef("Ringtones", "a.mp3")
    nested = {"folder": "Ringtones", "file": "Games/Zelda/a.mp3"}
    m = backup.parse_manifest(
        manifest(files=[{**nested, "size": 3}], defaults={"ringtone": nested})
    )
    ref = m.defaults["ringtone"]
    assert ref.directory == "/sdcard/Ringtones/Games/Zelda" and ref.name == "a.mp3"


def test_backup_and_restore_keep_subfolders(tmp_path):
    source = PhoneWithFiles(
        {
            "/sdcard/Notifications/Cartoons/bravo.ogg": BRAVO,
            "/sdcard/Notifications/bravo.ogg": ALPHA,  # same name, other folder: a different sound
            "/sdcard/Notifications/.private/secret.ogg": b"hidden",
        }
    )
    ps.set_default(source, "notification_sound", "/sdcard/Notifications/Cartoons/bravo.ogg")
    dest = tmp_path / "backup.zip"
    summary = backup.create_backup(source, dest)
    assert summary.files == 2 and summary.defaults == 1
    with zipfile.ZipFile(dest) as zf:
        assert zf.read("Notifications/Cartoons/bravo.ogg") == BRAVO
        assert not any(".private" in n for n in zf.namelist())

    # The new phone already has a different "bravo.ogg" in that folder: it is kept.
    phone = PhoneWithFiles({"/sdcard/Notifications/Cartoons/bravo.ogg": b"someone else's"})
    with backup.open_backup(dest) as zf:
        plan = backup.plan_restore(phone, backup.read_manifest(zf))
    backup.restore(phone, dest, plan, Journal(tmp_path / "j"))
    assert phone.files["/sdcard/Notifications/Cartoons/bravo.ogg"] == b"someone else's"
    assert phone.files["/sdcard/Notifications/Cartoons/bravo (2).ogg"] == BRAVO
    assert phone.files["/sdcard/Notifications/bravo.ogg"] == ALPHA
    assert ps.get_default(phone, "notification_sound").path == (
        "/storage/emulated/0/Notifications/Cartoons/bravo (2).ogg"
    )
    with backup.open_backup(dest) as zf:  # running it again finds nothing left to do
        assert backup.plan_restore(phone, backup.read_manifest(zf)).is_empty()


def test_restore_never_replaces_a_file_the_plan_missed(saved, tmp_path, monkeypatch):
    # The phone has a file the plan didn't know about (e.g. spelled in a way only the phone
    # treats as the same name). The phone refuses to replace it; the restore uses a free name.
    phone = PhoneWithFiles({"/sdcard/Ringtones/ALPHA: THEME.mp3": b"someone else's"})
    real_list = phone.list_dir
    monkeypatch.setattr(phone, "list_dir", lambda d: [])
    with backup.open_backup(saved) as zf:
        plan = backup.plan_restore(phone, backup.read_manifest(zf))
    monkeypatch.setattr(phone, "list_dir", real_list)
    backup.restore(phone, saved, plan, Journal(tmp_path / "j"))
    assert phone.files["/sdcard/Ringtones/ALPHA: THEME.mp3"] == b"someone else's"
    assert phone.files["/sdcard/Ringtones/Alpha: theme (2).mp3"] == ALPHA
    assert phone.ringtone_file("ringtone") == "Alpha: theme (2).mp3"


@pytest.mark.parametrize(
    "bad",
    [
        {"format": "something-else"},
        {"version": 99},
        {"files": [{"folder": "Ringtones", "file": "../../evil.mp3", "size": 3}]},
        {"files": [{"folder": "Ringtones", "file": "..\\evil.mp3", "size": 3}]},
        {"files": [{"folder": "Ringtones", "file": "sub/../../evil.mp3", "size": 3}]},
        {"files": [{"folder": "Ringtones", "file": "sub/./a.mp3", "size": 3}]},
        {"files": [{"folder": "Ringtones", "file": "sub//a.mp3", "size": 3}]},
        {"files": [{"folder": "Ringtones", "file": "/a.mp3", "size": 3}]},
        {"files": [{"folder": "Ringtones", "file": ".hidden/a.mp3", "size": 3}]},
        {"files": [{"folder": "Ringtones", "file": "A/B/C/D/a.mp3", "size": 3}]},  # too deep
        {"files": [{"folder": "Ringtones", "file": "sub/", "size": 3}]},
        {"files": [{"folder": "Download", "file": "a.mp3", "size": 3}]},
        {"files": [{"folder": "Ringtones", "file": ".hidden", "size": 3}]},
        {"files": [{"folder": "Ringtones", "file": "a.mp3", "size": 10**12}]},
        {"files": [{"folder": "Ringtones", "file": "a.mp3", "size": -1}]},
        {"files": [{"folder": "Ringtones", "file": "a.mp3", "size": 3}] * 2},
        {"defaults": {"adb_enabled": {"folder": "Ringtones", "file": "a.mp3"}}},
        {"defaults": {"ringtone": {"folder": "Ringtones", "file": "missing.mp3"}}},
        {"contacts": [{"id": "7", "name": "x", "sound": {"folder": "Ringtones", "file": "a.mp3"}}]},
        {"contacts": [{"id": 7, "name": "x", "sound": "/sdcard/Ringtones/a.mp3"}]},
        {"files": "nope"},
    ],
)
def test_hostile_manifests_are_refused(bad):
    with pytest.raises(backup.BackupError):
        backup.parse_manifest(manifest(**bad))


def test_sound_bigger_than_its_manifest_entry_is_refused(tmp_path):
    zpath = tmp_path / "b.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest()))
        zf.writestr("Ringtones/a.mp3", b"much more than three bytes")
    with backup.open_backup(zpath) as zf, pytest.raises(backup.BackupError):
        backup.read_manifest(zf)  # checked before anything is shown or changed


def test_compressed_sounds_are_refused_so_zip_bombs_cant_work(tmp_path):
    big = 50 * 1024 * 1024  # 50 MB of zeros squeezes into a few dozen KB
    zpath = tmp_path / "bomb.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr(
            "manifest.json",
            json.dumps(manifest(files=[{"folder": "Ringtones", "file": "a.mp3", "size": big}])),
        )
        zf.writestr("Ringtones/a.mp3", b"\0" * big, compress_type=zipfile.ZIP_DEFLATED)
    assert zpath.stat().st_size < 1024 * 1024
    with backup.open_backup(zpath) as zf, pytest.raises(backup.BackupError):
        backup.read_manifest(zf)


def test_restore_checks_free_space_and_shows_size(saved):
    phone = PhoneWithFiles()
    phone.free_kb = 1000  # 1 MB free
    with backup.open_backup(saved) as zf:
        m = backup.read_manifest(zf)
    with pytest.raises(backup.BackupError, match="free space"):
        backup.plan_restore(phone, m)
    phone.free_kb = 50_000_000
    assert "KB) to the phone" in backup.describe_plan(backup.plan_restore(phone, m))


def test_odd_manifest_values_are_refused(tmp_path):
    with pytest.raises(backup.BackupError):  # a boolean isn't a size
        backup.parse_manifest(
            manifest(files=[{"folder": "Ringtones", "file": "a.mp3", "size": True}])
        )
    zpath = tmp_path / "deep.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("manifest.json", "[" * 100_000 + "]" * 100_000)
    with backup.open_backup(zpath) as zf, pytest.raises(backup.BackupError):
        backup.read_manifest(zf)


def test_not_a_backup(tmp_path):
    junk = tmp_path / "junk.zip"
    junk.write_bytes(b"not a zip")
    with pytest.raises(backup.BackupError):
        backup.open_backup(junk)
    empty = tmp_path / "empty.zip"
    with zipfile.ZipFile(empty, "w") as zf:
        zf.writestr("other.txt", "hi")
    with backup.open_backup(empty) as zf, pytest.raises(backup.BackupError):
        backup.read_manifest(zf)


def test_backup_reports_every_sound_it_leaves_out(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "MAX_FILE_BYTES", 100)
    family = "family 👨\u200d👩\u200d👧 soft\u00adhyphen.mp3"  # invisible joiners are fine
    phone = PhoneWithFiles(
        {
            "/sdcard/Ringtones/fine.mp3": b"f" * 10,
            f"/sdcard/Ringtones/{family}": b"g" * 10,
            "/sdcard/Ringtones/ends with dot.": b"x",
            "/sdcard/Ringtones/tone\u202e3pm.mp3": b"x",  # disguised by a direction control
            "/sdcard/Notifications/huge.ogg": b"h" * 101,
            "/sdcard/Alarms/A/B/C/D/deep.ogg": b"x",
            "/sdcard/Alarms/bad. /x.ogg": b"x",
            "/sdcard/Alarms/.thumbnails/x.ogg": b"x",  # hidden: not a sound, not reported
        }
    )
    dest = tmp_path / "b.zip"
    summary = backup.create_backup(phone, dest)
    assert summary.files == 2
    assert dict(summary.skipped_files) == {
        "Ringtones/ends with dot.": "its name ends with a dot or space",
        "Ringtones/tone\ufffd3pm.mp3": "its name has hidden control characters in it",
        "Notifications/huge.ogg": "it's larger than 0 MB",
        "Alarms/A/B/C/D/deep.ogg": "it's more than 3 folders deep",
        "Alarms/bad. /x.ogg": "a folder name ends with a dot or space",
    }
    with zipfile.ZipFile(dest) as zf:
        names = set(zf.namelist())
    assert names == {"manifest.json", "Ringtones/fine.mp3", f"Ringtones/{family}"}

    # The joiner name survives a restore to another phone.
    other = PhoneWithFiles()
    with backup.open_backup(dest) as zf:
        plan = backup.plan_restore(other, backup.read_manifest(zf))
    backup.restore(other, dest, plan)
    assert other.files[f"/sdcard/Ringtones/{family}"] == b"g" * 10
