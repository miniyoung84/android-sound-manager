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
    assert ps.external_media_id(phone.settings["notification_sound"], 0) in (42, 77)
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


@pytest.mark.parametrize(
    "setting",
    [
        None,  # silent
        "content://com.example.sounds/tone/42",  # another app's sound
        "file:///storage/emulated/0/Ringtones/My%20Tone,%20v2.mp3",
        "content://media/internal/audio/media/7",  # a built-in sound
        "content://10@media/external/audio/media/42",  # another user's (profile's) entry 42
    ],
)
def test_a_stale_samsung_path_alone_never_counts_as_using_the_file(setting, tmp_path):
    # Samsung's *_CONSTANT_PATH still names the file, but the setting itself doesn't use it.
    phone = make_phone()
    if setting is None:
        phone.settings.pop("ringtone")
    else:
        phone.settings["ringtone"] = setting
    phone.settings["ringtone_CONSTANT_PATH"] = ps.build_constant_path(TONE.path)
    links = sound_links.find_links(phone, [TONE_REMOTE])[TONE_REMOTE]
    assert links.defaults == ("notification_sound",)

    replace_file(phone)
    sound_links.relink(phone, links, TONE_REMOTE, Journal(tmp_path / "j"))
    assert phone.settings.get("ringtone") == setting  # left alone


def test_a_setting_whose_entry_is_gone_goes_by_the_samsung_path():
    # The setting's ID no longer exists (the file was replaced on the phone itself): the phone
    # then plays the file *_CONSTANT_PATH names, so that file is in use.
    phone = make_phone()
    phone.settings["alarm_alert"] = "content://0@media/external/audio/media/999"
    phone.settings["alarm_alert_CONSTANT_PATH"] = ps.build_constant_path(TONE.path)
    links = sound_links.find_links(phone, [TONE_REMOTE])[TONE_REMOTE]
    assert links.defaults == ("ringtone", "notification_sound", "alarm_alert")

    replace_file(phone)
    result = sound_links.relink(phone, links, TONE_REMOTE)
    assert "your default alarm" in result.moved
    assert ps.external_media_id(phone.settings["alarm_alert"], 0) == 77


def test_relink_leaves_a_default_changed_since_alone(tmp_path):
    # Links are found once before a (multi-file) upload; meanwhile the user picks another
    # notification sound. Only what still uses the old file is moved.
    phone = make_phone()
    links = sound_links.find_links(phone, [TONE_REMOTE])[TONE_REMOTE]
    assert links.defaults == ("ringtone", "notification_sound")
    replace_file(phone)
    ps.set_default(phone, "notification_sound", "/sdcard/Ringtones/second.ogg")
    picked = phone.settings["notification_sound"]

    result = sound_links.relink(phone, links, TONE_REMOTE, Journal(tmp_path / "j"))

    assert phone.settings["notification_sound"] == picked
    assert ps.external_media_id(phone.settings["ringtone"], 0) == 77
    assert result.moved == ["your default ringtone", "the ringtone for 2 contacts"]
    assert result.lost is None


def test_contacts_of_another_user_are_not_counted():
    phone = make_phone()
    phone.contacts[2]["ringtone"] = "content://10@media/external/audio/media/42"
    links = sound_links.find_links(phone, [TONE_REMOTE])[TONE_REMOTE]
    assert links.contacts == (1,)
