"""Tests for phone_sounds using an in-memory fake phone (never touches a real device)."""

import pytest
from fakes import OTHER, TONE, FakePhone

from soundmanager import phone_sounds as ps
from soundmanager.adb import AdbError, is_in_sound_folder
from soundmanager.journal import Journal

# --------------------------------------------------------------------------- pure helpers


def test_is_in_sound_folder_blocks_traversal():
    assert is_in_sound_folder("/sdcard/Ringtones/a.mp3")
    assert not is_in_sound_folder("/sdcard/Ringtones/../DCIM/a.jpg")
    assert not is_in_sound_folder("/sdcard/Ringtones/sub/../../DCIM/a.jpg")
    assert not is_in_sound_folder("/sdcard/DCIM/a.jpg")
    assert not is_in_sound_folder("/sdcard/Ringtones/a\n.mp3")
    assert not is_in_sound_folder("/sdcard/Ringtones")
    assert not is_in_sound_folder("/sdcard/Ringtones/")
    assert not is_in_sound_folder("/sdcard/RingtonesX/a.mp3")


def test_is_in_sound_folder_allows_plain_subfolders_only():
    assert is_in_sound_folder("/sdcard/Ringtones/sub/a.mp3")
    assert is_in_sound_folder("/sdcard/Notifications/A/B/C/a.mp3")  # 3 levels: the limit
    assert not is_in_sound_folder("/sdcard/Notifications/A/B/C/D/a.mp3")
    assert not is_in_sound_folder("/sdcard/Ringtones/.hidden/a.mp3")
    assert not is_in_sound_folder("/sdcard/Ringtones/./a.mp3")
    assert not is_in_sound_folder("/sdcard/Ringtones//a.mp3")
    assert not is_in_sound_folder("/sdcard/Ringtones/sub /a.mp3")
    assert not is_in_sound_folder("/sdcard/Ringtones/a‮bc/a.mp3")  # disguised name
    assert not is_in_sound_folder("/sdcard/Ringtones/a\\b/a.mp3")


def test_parse_media_rows_keeps_commas_in_titles():
    out = f"Row: 0 _id=42, _data={TONE.path}, title={TONE.title}\n"
    assert ps.parse_media_rows(out) == [TONE]
    assert ps.parse_media_rows("No result found.") == []


def test_build_sound_uri_encodes_title():
    uri = ps.build_sound_uri(0, 42, "Rock & Roll?")
    assert (
        uri
        == "content://0@media/external/audio/media/42?highlight_offset=0&title=Rock%20%26%20Roll%3F"
    )


def test_parse_default_reads_title_and_samsung_path():
    d = ps.parse_default(
        "ringtone",
        "content://0@media/external/audio/media/7?highlight_offset=0&title=sample-tone",
        "?path=%2Fstorage%2Femulated%2F0%2FRingtones%2Fsample-tone.mp3",
    )
    assert d.title == "sample-tone"
    assert d.path == "/storage/emulated/0/Ringtones/sample-tone.mp3"
    assert ps.parse_default("alarm_alert", None, None).title == "(silent)"


def test_sql_quote_escapes_single_quotes():
    assert ps.sql_quote("it's") == "'it''s'"


# --------------------------------------------------------------------------- phone access


def test_set_default_writes_samsung_keys_and_can_undo():
    phone = FakePhone(settings={"ringtone": "content://old"}, media=[TONE])
    before = dict(phone.settings)

    snapshot = ps.set_default(phone, "ringtone", "/sdcard/Ringtones/My Tone, v2.mp3")

    assert phone.settings["ringtone"].startswith("content://0@media/external/audio/media/42?")
    assert phone.settings["ringtone_CONSTANT_PATH"] == ps.build_constant_path(TONE.path)
    assert phone.settings["ringtone_set"] == "1"
    assert snapshot["ringtone"] == "content://old"

    ps.restore(phone, snapshot)
    assert phone.settings == before


def test_set_default_skips_companion_keys_on_non_samsung():
    phone = FakePhone(media=[TONE], samsung=False)
    ps.set_default(phone, "ringtone", "/sdcard/Ringtones/My Tone, v2.mp3")
    assert set(phone.settings) == {"ringtone"}


def test_get_default_resolves_path_by_id_on_non_samsung():
    phone = FakePhone(
        settings={"ringtone": "content://media/external/audio/media/42"},
        media=[TONE],
        samsung=False,
    )
    d = ps.get_default(phone, "ringtone")
    assert d.path == TONE.path
    assert d.title == TONE.title


def test_hostile_file_name_is_passed_as_one_argument():
    evil = ps.MediaItem(9, "x", "/storage/emulated/0/Ringtones/a'; rm -rf ~ #$(reboot).mp3")
    phone = FakePhone(media=[evil])
    ps.set_default(phone, "ringtone", "/sdcard/Ringtones/a'; rm -rf ~ #$(reboot).mp3")
    # Every command parsed back into the expected argv: nothing leaked into extra args.
    for argv in phone.commands:
        assert argv[0] in ("settings", "content", "am")
        assert "rm" not in argv and "reboot" not in argv


def test_rejects_unknown_keys_and_outside_files():
    phone = FakePhone(media=[TONE])
    with pytest.raises(AdbError):
        ps.set_default(phone, "adb_enabled", "/sdcard/Ringtones/My Tone, v2.mp3")
    with pytest.raises(AdbError):
        ps.set_default(phone, "ringtone", "/sdcard/Download/other.mp3")
    with pytest.raises(AdbError):
        ps.restore(phone, {"adb_enabled": "0"})
    assert phone.commands == []


def test_rolls_back_if_phone_rejects_the_write():
    phone = FakePhone(settings={"ringtone": "content://old"}, media=[TONE])
    phone.reject_writes = True
    with pytest.raises(AdbError, match="nothing was changed"):
        ps.set_default(phone, "ringtone", "/sdcard/Ringtones/My Tone, v2.mp3")
    assert phone.settings["ringtone"] == "content://old"


def test_available_keys_includes_sim2_only_when_present():
    assert ps.available_keys(FakePhone(), "ringtone") == ["ringtone"]
    dual = FakePhone(settings={"ringtone_2": "content://x"})
    assert ps.available_keys(dual, "ringtone") == ["ringtone", "ringtone_2"]


# --------------------------------------------------------------------------- disconnects


@pytest.fixture
def journal(tmp_path):
    return Journal(tmp_path / "journal")


def samsung_keys(phone):
    return {
        k: phone.settings.get(k) for k in ("ringtone", "ringtone_CONSTANT_PATH", "ringtone_set")
    }


def test_disconnect_mid_write_is_rolled_back_on_reconnect(journal):
    phone = FakePhone(settings={"ringtone": "content://old"}, media=[TONE])
    before = samsung_keys(phone)
    phone.disconnect_after_writes = 1  # cable pulled after the first of three writes

    with pytest.raises(AdbError):
        ps.set_default(phone, "ringtone", "/sdcard/Ringtones/My Tone, v2.mp3", journal)
    assert samsung_keys(phone) != before  # genuinely half-applied on the "phone"
    assert journal.load(phone.serial) is not None  # ...and remembered on the PC

    phone.reconnect()
    note = ps.recover_pending(phone, journal)
    assert note and "rolled back" in note
    assert samsung_keys(phone) == before
    assert journal.load(phone.serial) is None


def test_disconnect_after_all_writes_keeps_the_completed_change(journal):
    phone = FakePhone(settings={"ringtone": "content://old"}, media=[TONE])
    phone.disconnect_after_writes = 3  # every write landed, then the cable went
    with pytest.raises(AdbError):
        ps.set_default(phone, "ringtone", "/sdcard/Ringtones/My Tone, v2.mp3", journal)
    phone.reconnect()
    done = samsung_keys(phone)
    assert ps.recover_pending(phone, journal) is None  # complete: nothing to repair
    assert samsung_keys(phone) == done
    assert done["ringtone"].startswith("content://0@media/external/audio/media/42")


def test_disconnect_before_any_write_changes_nothing(journal):
    phone = FakePhone(settings={"ringtone": "content://old"}, media=[TONE])
    before = samsung_keys(phone)
    phone.connected = False
    with pytest.raises(AdbError):
        ps.set_default(phone, "ringtone", "/sdcard/Ringtones/My Tone, v2.mp3", journal)
    phone.reconnect()
    assert ps.recover_pending(phone, journal) is None
    assert samsung_keys(phone) == before


def test_successful_change_leaves_no_journal(journal):
    phone = FakePhone(settings={"ringtone": "content://old"}, media=[TONE])
    snapshot = ps.set_default(phone, "ringtone", "/sdcard/Ringtones/My Tone, v2.mp3", journal)
    assert journal.load(phone.serial) is None
    ps.restore(phone, snapshot, journal)
    assert phone.settings["ringtone"] == "content://old"
    assert journal.load(phone.serial) is None


def test_writes_go_out_as_one_command():
    phone = FakePhone(settings={"ringtone": "content://old"}, media=[TONE])
    sent = []
    real_shell = phone.shell
    phone.shell = lambda cmd, timeout=60: sent.append(cmd) or real_shell(cmd)
    ps.set_default(phone, "ringtone", "/sdcard/Ringtones/My Tone, v2.mp3")
    writes = [c for c in sent if "settings put" in c]
    assert len(writes) == 1 and writes[0].count("settings put") == 3


def test_tampered_journal_is_ignored(journal):
    phone = FakePhone(settings={"ringtone": "content://old"})
    journal.save(phone.serial, {"kind": "settings", "old": {"adb_enabled": "0"}, "new": {}})
    assert ps.recover_pending(phone, journal) is None
    assert "adb_enabled" not in phone.settings
    assert journal.load(phone.serial) is None


def test_repair_titles_rescans_only_stale_visible_sounds():
    stale = ps.MediaItem(50, ".3e6484e6cbef", "/storage/emulated/0/Notifications/chime.m4a")
    hidden = ps.MediaItem(51, ".x", "/storage/emulated/0/Notifications/.x.asm-part")
    fine = ps.MediaItem(52, "ok", "/storage/emulated/0/Notifications/ok.m4a")
    phone = FakePhone(media=[stale, hidden, fine, TONE])
    assert ps.repair_titles(phone) == 1
    assert phone.rescanned == ["file:///storage/emulated/0/Notifications/chime.m4a"]


def test_user_changing_the_sound_after_an_interrupted_change_is_kept(journal):
    phone = FakePhone(settings={"ringtone": "content://old"}, media=[TONE, OTHER])
    phone.disconnect_after_writes = 1  # half-applied: only the main key landed
    with pytest.raises(AdbError):
        ps.set_default(phone, "ringtone", "/sdcard/Ringtones/My Tone, v2.mp3", journal)
    assert journal.load(phone.serial)["time"] > 0  # entries are timestamped

    # Before reconnecting to the PC, the user picks another ringtone on the phone itself.
    phone.reconnect()
    picked = "content://0@media/external/audio/media/43?title=Second"
    phone.settings["ringtone"] = picked
    phone.settings["ringtone_CONSTANT_PATH"] = ps.build_constant_path(OTHER.path)

    assert ps.recover_pending(phone, journal) is None
    assert phone.settings["ringtone"] == picked  # their choice is kept
    assert phone.settings["ringtone_CONSTANT_PATH"] == ps.build_constant_path(OTHER.path)
    assert journal.load(phone.serial) is None


def test_stale_journal_entry_is_dropped_without_touching_the_phone(journal):
    phone = FakePhone(settings={"ringtone": "content://old"}, media=[TONE])
    phone.disconnect_after_writes = 1
    with pytest.raises(AdbError):
        ps.set_default(phone, "ringtone", "/sdcard/Ringtones/My Tone, v2.mp3", journal)
    phone.reconnect()
    half = samsung_keys(phone)
    entry = journal.load(phone.serial)
    entry["time"] -= 2 * ps.JOURNAL_MAX_AGE  # two days ago
    journal.save(phone.serial, entry)

    assert ps.recover_pending(phone, journal) is None
    assert samsung_keys(phone) == half
    assert journal.load(phone.serial) is None


def test_journal_entry_without_a_timestamp_is_still_repaired_safely(journal):
    phone = FakePhone(settings={"ringtone": "content://old"}, media=[TONE])
    before = samsung_keys(phone)
    phone.disconnect_after_writes = 1
    with pytest.raises(AdbError):
        ps.set_default(phone, "ringtone", "/sdcard/Ringtones/My Tone, v2.mp3", journal)
    phone.reconnect()
    entry = journal.load(phone.serial)
    del entry["time"]  # written by an older version
    journal.save(phone.serial, entry)
    assert "rolled back" in ps.recover_pending(phone, journal)
    assert samsung_keys(phone) == before


def test_repair_before_a_new_change_is_reported(journal):
    phone = FakePhone(settings={"ringtone": "content://old"}, media=[TONE, OTHER])
    phone.disconnect_after_writes = 1
    with pytest.raises(AdbError):
        ps.set_default(phone, "ringtone", "/sdcard/Ringtones/My Tone, v2.mp3", journal)
    phone.reconnect()
    assert journal.take_notes() == []
    ps.set_default(phone, "ringtone", "/sdcard/Ringtones/second.ogg", journal)
    assert ["rolled back" in n for n in journal.take_notes()] == [True]
    assert journal.take_notes() == []  # each note is shown once
    assert phone.settings["ringtone"].startswith("content://0@media/external/audio/media/43?")


def test_get_default_trusts_the_media_id_over_a_stale_samsung_path():
    # An app changed the main key only; *_CONSTANT_PATH still names the previous file.
    phone = FakePhone(
        settings={
            "notification_sound": "content://0@media/external/audio/media/43",
            "notification_sound_CONSTANT_PATH": ps.build_constant_path(TONE.path),
        },
        media=[TONE, OTHER],
    )
    d = ps.get_default(phone, "notification_sound")
    assert (d.path, d.title) == (OTHER.path, OTHER.title)

    # The same with the primary-volume form of the URI and a title in it.
    phone.settings["notification_sound"] = (
        "content://media/external_primary/audio/media/43?title=Shown%20title"
    )
    d = ps.get_default(phone, "notification_sound")
    assert (d.path, d.title) == (OTHER.path, "Shown title")


def test_get_default_falls_back_to_the_samsung_path_if_the_id_is_gone():
    phone = FakePhone(
        settings={
            "ringtone": "content://0@media/external/audio/media/999",
            "ringtone_CONSTANT_PATH": ps.build_constant_path(TONE.path),
        },
        media=[TONE],
    )
    d = ps.get_default(phone, "ringtone")
    assert d.path == TONE.path and d.title == "My Tone, v2.mp3"


def test_get_default_built_in_sound_ignores_a_leftover_path():
    bell = ps.MediaItem(7, "Bell", "/system/media/audio/ringtones/Bell.ogg")
    phone = FakePhone(
        settings={
            "ringtone": "content://media/internal/audio/media/7",
            "ringtone_CONSTANT_PATH": ps.build_constant_path(TONE.path),
        },
        media=[TONE],
        internal=[bell],
    )
    d = ps.get_default(phone, "ringtone")
    assert d.path is None and d.title == "Bell"


# --------------------------------------------------------------------------- forged rows


def test_title_is_read_last_so_it_cannot_fake_the_path():
    out = "Row: 0 _id=42, _data=/storage/emulated/0/Ringtones/a.mp3, title=x, _data=/evil\n"
    assert ps.parse_media_rows(out) == [
        ps.MediaItem(42, "x, _data=/evil", "/storage/emulated/0/Ringtones/a.mp3")
    ]
    # A path with ", title=" in it is read in full when it is the path asked for.
    path = "/storage/emulated/0/Ringtones/a, title=b.mp3"
    out = f"Row: 0 _id=42, _data={path}, title=t\n"
    assert ps.parse_media_rows(out, known_path=path) == [ps.MediaItem(42, "t", path)]


@pytest.mark.parametrize("brk", ["\u2028", "\r", "\x85", "\x0b", "\x1e"])
def test_line_separators_in_a_title_do_not_add_rows(brk):
    target = "/storage/emulated/0/Ringtones/second.ogg"
    out = f"Row: 0 _id=42, _data={TONE.path}, title=x{brk}Row: 1 _id=99, _data={target}, title=y\n"
    rows = ps.parse_media_rows(out)
    assert [r.id for r in rows] == [42] and rows[0].path == TONE.path


def test_a_forged_row_in_a_title_makes_the_lookup_fail_not_lie():
    # The file's tags can say anything, a newline included. Its own row comes first; a made-up
    # second row for the same path (or ID) makes the answer ambiguous, so it isn't trusted.
    forged = ps.MediaItem(42, f"x\nRow: 1 _id=99, _data={TONE.path}, title=y", TONE.path)
    phone = FakePhone(media=[forged])
    assert ps.media_for_path(phone, "/sdcard/Ringtones/My Tone, v2.mp3") is None
    forged = ps.MediaItem(42, f"x\nRow: 1 _id=42, _data={OTHER.path}, title=y", TONE.path)
    phone = FakePhone(media=[forged])
    assert ps.media_by_id(phone, 42) is None

    # Without the forgery the same file is found.
    phone = FakePhone(media=[TONE])
    assert ps.media_for_path(phone, "/sdcard/Ringtones/My Tone, v2.mp3") == TONE
    assert ps.media_by_id(phone, 42) == TONE


# --------------------------------------------------------------------------- users


def test_media_uris_of_another_user_are_not_ours():
    assert ps.external_media_id("content://media/external/audio/media/42", 0) == 42
    assert ps.external_media_id("content://0@media/external/audio/media/42?title=x", 0) == 42
    assert ps.external_media_id("content://10@media/external/audio/media/42", 10) == 42
    assert ps.external_media_id("content://10@media/external/audio/media/42", 0) is None
    assert ps.external_media_id("content://0@media/external/audio/media/42", 10) is None
    assert ps.external_media_id("content://media/internal/audio/media/7", 0) is None
    assert ps.external_media_id("content://\u0661@media/external/audio/media/42", 1) is None
    assert ps.external_media_id("content://media/external/audio/media/\u0664\u0662", 0) is None
    assert ps.media_ref("content://0@media/internal/audio/media/7", 0) == ("internal", 7)
    assert ps.media_ref("content://5@media/internal/audio/media/7", 0) is None


def test_the_phone_is_asked_for_its_user_only_when_a_uri_names_one():
    phone = FakePhone()
    assert ps.uri_user(phone, ["content://media/external/audio/media/1", None]) == 0
    assert phone.commands == []
    assert ps.uri_user(phone, ["content://0@media/external/audio/media/1"]) == 0
    assert phone.commands == [["am", "get-current-user"]]


def test_get_default_of_another_user_names_no_file_of_ours():
    phone = FakePhone(
        settings={
            "ringtone": "content://10@media/external/audio/media/42",
            "ringtone_CONSTANT_PATH": ps.build_constant_path(TONE.path),
        },
        media=[TONE],
    )
    assert ps.get_default(phone, "ringtone").path is None


def test_silent_default_names_no_file_whatever_samsung_kept():
    phone = FakePhone(settings={"ringtone_CONSTANT_PATH": ps.build_constant_path(TONE.path)})
    phone.settings.pop("ringtone", None)
    d = ps.get_default(phone, "ringtone")
    assert (d.title, d.path) == ("(silent)", None)


def test_saved_notes_survive_until_dropped_or_shown(journal):
    journal.save_note("a", "first")
    journal.save_note("b", "second")
    journal.save_note("a", "first, updated")
    journal.drop_note("b")
    assert Journal(journal.directory).take_saved_notes() == ["first, updated"]  # a new run
    assert journal.take_saved_notes() == []
    (journal.directory / "notes.json").write_text("[1, 2]", encoding="utf-8")  # corrupt
    assert journal.take_saved_notes() == []
    assert not (journal.directory / "notes.json").exists()
