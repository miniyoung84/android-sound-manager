"""Per-contact ringtone tests against the fake phone. All names are made up."""

import pytest
from fakes import OTHER, TONE, FakePhone

from soundmanager import phone_contacts as pc
from soundmanager import phone_sounds as ps
from soundmanager.adb import AdbError

BELL = ps.MediaItem(7, "Bell", "/system/media/audio/ringtones/Bell.ogg")


def make_phone():
    return FakePhone(
        media=[TONE, OTHER],
        internal=[BELL],
        contacts=[
            {"id": 1, "name": "Avery Example", "ringtone": f"{ps.MEDIA_URI}/42"},
            {"id": 2, "name": "Smith, Jordan (work)", "ringtone": None},
            {"id": 3, "name": "No Number Org", "phone": False},
            {"id": 4, "name": "Casey Sample", "ringtone": "content://media/internal/audio/media/7"},
            {"id": 5, "name": "Gone File", "ringtone": f"{ps.MEDIA_URI}/999"},
        ],
    )


def test_list_contacts_parses_names_with_commas_and_nulls():
    contacts = pc.list_contacts(make_phone())
    by_id = {c.id: c for c in contacts}
    assert by_id[2].name == "Smith, Jordan (work)" and by_id[2].ringtone is None
    assert by_id[3].has_phone is False
    assert [c.name for c in contacts] == sorted((c.name for c in contacts), key=str.casefold)


def test_describe_ringtones_handles_shared_builtin_and_missing():
    phone = make_phone()
    uris = {c.ringtone for c in pc.list_contacts(phone) if c.ringtone}
    labels = pc.describe_ringtones(phone, uris)
    assert labels[f"{ps.MEDIA_URI}/42"] == "My Tone, v2.mp3"
    assert labels["content://media/internal/audio/media/7"] == "Bell"
    assert labels[f"{ps.MEDIA_URI}/999"] == "(missing sound file)"


def test_set_and_restore_contact_ringtone():
    phone = make_phone()
    old = pc.set_contact_ringtone(phone, 2, "/sdcard/Ringtones/second.ogg")
    assert old is None
    assert phone.contacts[2]["ringtone"] == f"{ps.MEDIA_URI}/43"

    pc.restore_contact_ringtone(phone, 2, old)
    assert phone.contacts[2]["ringtone"] is None


def test_clear_to_phone_default():
    phone = make_phone()
    old = pc.set_contact_ringtone(phone, 1, None)
    assert old == f"{ps.MEDIA_URI}/42" and phone.contacts[1]["ringtone"] is None


def test_rejects_files_outside_sound_folders_and_bad_restore_values():
    phone = make_phone()
    with pytest.raises(AdbError):
        pc.set_contact_ringtone(phone, 2, "/sdcard/Download/x.mp3")
    with pytest.raises(AdbError):
        pc.restore_contact_ringtone(phone, 2, "x'; reboot")
    assert phone.contacts[2]["ringtone"] is None


def test_missing_contact_and_rejected_write_raise():
    phone = make_phone()
    with pytest.raises(AdbError, match="no longer exists"):
        pc.set_contact_ringtone(phone, 99, "/sdcard/Ringtones/second.ogg")
    phone.reject_writes = True
    with pytest.raises(AdbError, match="did not accept"):
        pc.set_contact_ringtone(phone, 2, "/sdcard/Ringtones/second.ogg")


def test_disconnect_during_update_never_half_applies():
    phone = make_phone()
    phone.disconnect_after_writes = 1  # the single update lands, then the cable goes
    with pytest.raises(AdbError):
        pc.set_contact_ringtone(phone, 2, "/sdcard/Ringtones/second.ogg")
    phone.reconnect()
    # A contact update is one atomic write: it's either the old value or the new one.
    assert phone.contacts[2]["ringtone"] in (None, f"{ps.MEDIA_URI}/43")


def test_a_line_break_in_a_name_cant_add_or_change_contacts():
    fake_row = (
        f"Row: 9 _id=%d, has_phone_number=1, custom_ringtone={ps.MEDIA_URI}/42, display_name=X"
    )
    phone = FakePhone(
        media=[TONE, OTHER],
        contacts=[
            {"id": 1, "name": "Avery Example\n" + fake_row % 77},  # a made-up contact 77
            {"id": 2, "name": "Blake Sample\n" + fake_row % 3},  # a fake copy of contact 3
            {"id": 3, "name": "Casey Sample", "ringtone": f"{ps.MEDIA_URI}/43"},
        ],
    )
    contacts = {c.id: c for c in pc.list_contacts(phone)}
    assert set(contacts) == {1, 2, 3}
    assert contacts[1].name == "Avery Example"  # cut at the line break
    assert contacts[3].ringtone == f"{ps.MEDIA_URI}/43"  # the real one, read on its own
    assert pc.get_contact_ringtone(phone, 2) is None
    assert pc.get_contact_ringtone(phone, 3) == f"{ps.MEDIA_URI}/43"


def test_parse_contacts_drops_rows_it_cant_trust():
    out = (
        "Row: 0 _id=1, has_phone_number=1, custom_ringtone=NULL, display_name=A\n"
        "Row: 1 _id=5, has_phone_number=1, custom_ringtone=NULL, display_name=Injected\n"
        "Row: 1 _id=2, has_phone_number=1, custom_ringtone=NULL, display_name=B\n"
    )
    assert [c.id for c in pc.parse_contacts(out, [1, 2])] == [1]  # row 1 is ambiguous
    assert [c.id for c in pc.parse_contacts(out)] == [1, 2, 5]  # (no IDs to check against)


def test_ringtones_on_the_primary_volume_are_understood():
    phone = make_phone()
    uri = "content://media/external_primary/audio/media/42"
    assert pc.describe_ringtones(phone, {uri}) == {uri: "My Tone, v2.mp3"}
    assert pc.ringtone_paths(phone, {uri}) == {uri: TONE.path}


def test_repoint_ringtone_only_moves_contacts_still_on_the_old_file():
    phone = make_phone()
    phone.contacts[2]["ringtone"] = "content://0@media/external_primary/audio/media/42?x=1"
    assert pc.contacts_using(phone, 42) == [1, 2]
    assert pc.repoint_ringtone(phone, 1, 42, 77)
    assert phone.contacts[1]["ringtone"] == f"{ps.MEDIA_URI}/77"
    assert not pc.repoint_ringtone(phone, 4, 42, 77)  # a built-in sound: untouched
    assert phone.contacts[4]["ringtone"] == "content://media/internal/audio/media/7"
