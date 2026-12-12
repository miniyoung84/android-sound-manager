"""Finding and keeping the settings and contacts that use a sound file (fake phone only)."""

import pytest
from fakes import OTHER, TONE, FakePhone

from soundmanager import phone_sounds as ps
from soundmanager import sound_links
from soundmanager.adb import AdbError
from soundmanager.journal import Journal

TONE_REMOTE = "/sdcard/Ringtones/My Tone, v2.mp3"


def make_phone():
    phone = FakePhone(
        media=[TONE, OTHER],
        contacts=[
            {"id": 1, "name": "Avery Example", "ringtone": f"{ps.MEDIA_URI}/42"},
            {
                "id": 2,
                "name": "Blake Sample",
                "ringtone": "content://0@media/external/audio/media/42",
            },
            {"id": 3, "name": "Casey Sample", "ringtone": f"{ps.MEDIA_URI}/43"},
            {"id": 4, "name": "Drew Nobody", "ringtone": None},
        ],
    )
    ps.set_default(phone, "ringtone", TONE_REMOTE)
    ps.set_default(phone, "notification_sound", TONE_REMOTE)
    ps.set_default(phone, "alarm_alert", "/sdcard/Ringtones/second.ogg")
    return phone


def replace_file(phone, item=TONE, new_id=77):
    """What replacing a file does on Android: same path, new MediaStore entry."""
    phone.media = [m for m in phone.media if m.id != item.id]
    phone.media.append(ps.MediaItem(new_id, item.title, item.path))


def test_find_links_names_defaults_and_contacts():
    phone = make_phone()
    links = sound_links.find_links(phone, [TONE_REMOTE, "/sdcard/Ringtones/second.ogg"])
    tone = links[TONE_REMOTE]
    assert tone.media_id == 42
    assert tone.defaults == ("ringtone", "notification_sound")
    assert tone.contacts == (1, 2)
    assert tone.describe() == (
        "the ringtone for 2 contacts and your default ringtone and notification sound"
    )
    other = links["/sdcard/Ringtones/second.ogg"]
    assert other.defaults == ("alarm_alert",) and other.contacts == (3,)
    assert other.describe() == "the ringtone for 1 contact and your default alarm"


def test_unused_file_has_no_links():
    phone = FakePhone(media=[TONE])
    links = sound_links.find_links(phone, [TONE_REMOTE])[TONE_REMOTE]
    assert not links and links.describe() == ""


def test_relink_after_replace_moves_everything_to_the_new_file(tmp_path):
    phone = make_phone()
    journal = Journal(tmp_path / "j")
    links = sound_links.find_links(phone, [TONE_REMOTE])[TONE_REMOTE]
    replace_file(phone)
    phone.contacts[2]["ringtone"] = f"{ps.MEDIA_URI}/43"  # changed meanwhile: left alone

    result = sound_links.relink(phone, links, TONE_REMOTE, journal)

    assert phone.settings["ringtone"].startswith("content://0@media/external/audio/media/77?")
    assert phone.settings["notification_sound"].startswith(
        "content://0@media/external/audio/media/77?"
    )
    assert phone.settings["alarm_alert"].startswith("content://0@media/external/audio/media/43?")
    assert phone.contacts[1]["ringtone"] == f"{ps.MEDIA_URI}/77"
    assert phone.contacts[2]["ringtone"] == f"{ps.MEDIA_URI}/43"
    assert result.moved == [
        "your default ringtone",
        "your default notification sound",
        "the ringtone for 1 contact",
    ]
    assert result.lost is None and journal.load(phone.serial) is None


def test_relink_does_nothing_if_the_phone_kept_the_same_entry():
    phone = make_phone()
    links = sound_links.find_links(phone, [TONE_REMOTE])[TONE_REMOTE]
    before = (dict(phone.settings), {k: dict(v) for k, v in phone.contacts.items()})
    result = sound_links.relink(phone, links, TONE_REMOTE)
    assert result.moved == [] and result.lost is None
    assert (phone.settings, phone.contacts) == before


def test_disconnect_while_relinking_says_what_was_lost(tmp_path):
    phone = make_phone()
    journal = Journal(tmp_path / "j")
    links = sound_links.find_links(phone, [TONE_REMOTE])[TONE_REMOTE]
    replace_file(phone)
    phone.disconnect_after_writes = 4  # the ringtone's 3 keys land, then the cable goes

    with pytest.raises(AdbError) as info:
        sound_links.relink(phone, links, TONE_REMOTE, journal)
    result = info.value.relinked
    assert result.moved == ["your default ringtone"]
    assert result.lost.defaults == ("notification_sound",) and result.lost.contacts == (1, 2)
    assert result.lost.describe() == (
        "the ringtone for 2 contacts and your default notification sound"
    )

    # Nothing is left half-written: the interrupted setting is rolled back on reconnect, and
    # each contact is either untouched or moved.
    phone.reconnect()
    ps.recover_pending(phone, journal)
    assert journal.load(phone.serial) is None
    assert ps.external_media_id(phone.settings["notification_sound"]) in (42, 77)
    assert phone.settings["notification_sound_CONSTANT_PATH"] == ps.build_constant_path(TONE.path)
    assert phone.contacts[1]["ringtone"] == f"{ps.MEDIA_URI}/42"  # never reached: old file


def test_relink_reports_if_the_new_file_never_shows_up(monkeypatch):
    phone = make_phone()
    links = sound_links.find_links(phone, [TONE_REMOTE])[TONE_REMOTE]
    phone.media = [m for m in phone.media if m.id != 42]  # replaced, not catalogued yet
    monkeypatch.setattr(ps.time, "sleep", lambda s: None)
    monkeypatch.setattr(
        ps,
        "find_media",
        lambda dev, path, wait=5.0: (_ for _ in ()).throw(
            AdbError("The phone hasn't indexed it yet.")
        ),
    )
    with pytest.raises(AdbError) as info:
        sound_links.relink(phone, links, TONE_REMOTE)
    assert info.value.relinked.lost == links
