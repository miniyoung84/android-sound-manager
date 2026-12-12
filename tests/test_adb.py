from pathlib import Path

import pytest

from soundmanager.adb import parse_devices, parse_stat_listing


def test_parse_devices_handles_ready_and_unauthorized():
    out = (
        "List of devices attached\n"
        "R5XX00TEST1            device usb:1-1 product:testprod model:SM_F966U device:q7q "
        "transport_id:2\n"
        "emulator-5554          unauthorized transport_id:1\n"
    )
    devices = parse_devices(out)
    assert [d.serial for d in devices] == ["R5XX00TEST1", "emulator-5554"]
    assert devices[0].ready and devices[0].label == "SM F966U"
    assert not devices[1].ready and devices[1].label == "Phone (unauthorized)"


def test_device_label_never_shows_the_serial():
    from soundmanager.adb import Device

    # Over USB the adb serial is the phone's serial number; adb's own Wi-Fi names contain it.
    for serial in ("R5XX00TEST1", "adb-R5XX00TEST1-AbCdEf._adb-tls-connect._tcp"):
        for state in ("unauthorized", "offline", "device"):
            assert "R5XX00TEST1" not in Device(serial, state).label
    assert Device("adb-R5XX00TEST1-AbCdEf._adb-tls-connect._tcp", "offline").label == (
        "Phone (offline)"
    )
    assert Device("192.168.1.20:41234", "offline").label == "Phone at 192.168.1.20 (offline)"
    assert Device("[fe80::1]:41234", "unauthorized").label == "Phone at fe80::1 (unauthorized)"
    assert Device("192.168.1.20:41234", "offline", "SM_X1").label == "SM X1 (offline)"


def test_parse_devices_ignores_daemon_noise():
    out = "* daemon not running; starting now at tcp:5037\n* daemon started successfully\n"
    assert parse_devices(out) == []


def test_parse_stat_listing_sorts_and_keeps_pipes_in_names():
    out = (
        "2048|1700000000|/sdcard/Ringtones/b tone.ogg\n"
        "1024|1700000001|/sdcard/Ringtones/A|weird.mp3\n"
        "find: bad\n"
    )
    files = parse_stat_listing(out)
    assert [f.name for f in files] == ["A|weird.mp3", "b tone.ogg"]
    assert files[1].size == 2048


def test_unique_remote_name_ignores_case_like_the_phone():
    from soundmanager.adb import unique_remote_name

    assert unique_remote_name("tone.mp3", set()) == "tone.mp3"
    assert unique_remote_name("Tone.mp3", {"tone.mp3"}) == "Tone (2).mp3"
    assert unique_remote_name("tone.mp3", {"tone.mp3", "tone (2).mp3"}) == "tone (3).mp3"
    assert unique_remote_name("noext", {"noext"}) == "noext (2)"


def test_valid_phone_file_name_rejects_paths_and_hidden_files():
    from soundmanager.adb import valid_phone_file_name

    assert valid_phone_file_name("My tone: v2?.mp3")  # fine on Android
    assert valid_phone_file_name("Café señal 😀.mp3")
    bad_names = (
        "",
        ".hidden.mp3",
        "../x.mp3",
        "a/b.mp3",
        "a\\b.mp3",
        "a\nb.mp3",
        "a\x00.mp3",
        "a\tb.mp3",
        "a\x1bb.mp3",
        "tone‮3pm.exe",  # right-to-left override: would display as "toneexe.mp3"
        "tone.mp3 ",
        "tone.",
    )
    for bad in bad_names:
        assert not valid_phone_file_name(bad), repr(bad)
    assert not valid_phone_file_name("x" * 201)


def test_shell_output_never_goes_into_errors(monkeypatch):
    """A failing shell command's output can be private (notification text, contact names)."""
    import subprocess

    import pytest

    from soundmanager import adb

    monkeypatch.setattr(adb, "find_tool", lambda name: "adb")
    secret = "Row: 0 display_name=Private Person"
    result = subprocess.CompletedProcess([], 1, stdout=secret, stderr="")
    monkeypatch.setattr(adb.subprocess, "run", lambda *a, **k: result)
    with pytest.raises(adb.AdbError) as err:
        adb.AdbDevice("FAKE1").shell("content query --uri x")
    assert "Private Person" not in str(err.value)


def test_install_and_uninstall_are_checked():
    import pytest

    from soundmanager.adb import AdbDevice, AdbError

    class Dev(AdbDevice):
        def __init__(self, out):
            super().__init__("FAKE1")
            self.out, self.calls = out, []

        def _adb(self, *args, timeout=60):
            self.calls.append(args)
            return self.out

    ok = Dev("Performing Streamed Install\nSuccess\n")
    ok.install(Path("app.apk"))
    assert ok.calls == [("install", "-r", "app.apk")]  # no -g (grant all) and no -d (downgrade)
    with pytest.raises(AdbError):
        Dev("Failure [INSTALL_FAILED_INSUFFICIENT_STORAGE]").install(Path("app.apk"))
    with pytest.raises(AdbError):
        ok.uninstall("com.example; rm -rf /")


class _ShellRecorder:
    """Stands in for AdbDevice.shell: records commands and returns canned output."""

    def __init__(self, output: str = ""):
        self.output = output
        self.commands: list[str] = []

    def __call__(self, command: str, timeout: float = 60) -> str:
        self.commands.append(command)
        return self.output


def _device(output: str = ""):
    from soundmanager.adb import AdbDevice

    dev = AdbDevice("FAKE1")
    dev.shell = _ShellRecorder(output)
    return dev


def test_list_dir_includes_subfolders_but_nothing_hidden_or_too_deep():
    dev = _device(
        "10|1700000000|/sdcard/Ringtones/z top.mp3\n"
        "11|1700000000|/sdcard/Ringtones/Games/b.ogg\n"
        "12|1700000000|/sdcard/Ringtones/Games/Zelda/a.ogg\n"
        "13|1700000000|/sdcard/Ringtones/A/B/C/deepest allowed.ogg\n"
        "14|1700000000|/sdcard/Ringtones/A/B/C/D/too deep.ogg\n"
        "15|1700000000|/sdcard/Ringtones/.thumbnails/x.ogg\n"
        "16|1700000000|/sdcard/Ringtones/Games/.abc.asm-part\n"
    )
    files = dev.list_dir("/sdcard/Ringtones")
    assert [(f.subfolder, f.name) for f in files] == [
        ("", "z top.mp3"),  # top level first, then each folder by name
        ("A/B/C", "deepest allowed.ogg"),
        ("Games", "b.ogg"),
        ("Games/Zelda", "a.ogg"),
    ]
    assert "-maxdepth 4" in dev.shell.commands[0]


def test_delete_removes_emptied_subfolders_but_never_the_sound_folder():
    import pytest

    from soundmanager.adb import AdbError

    dev = _device()
    dev.delete("/sdcard/Notifications/Cartoons/Old/x.ogg")
    assert dev.shell.commands[0] == "rm -f /sdcard/Notifications/Cartoons/Old/x.ogg"
    tidy = dev.shell.commands[1]
    assert tidy.index("Cartoons/Old") < tidy.index("rmdir /sdcard/Notifications/Cartoons ")
    assert "rmdir /sdcard/Notifications " not in tidy and "rmdir -p" not in tidy

    dev = _device()
    dev.delete("/sdcard/Notifications/x.ogg")
    assert dev.shell.commands == ["rm -f /sdcard/Notifications/x.ogg"]
    with pytest.raises(AdbError):
        dev.delete("/sdcard/Notifications/../DCIM/x.jpg")
    with pytest.raises(AdbError):
        dev.delete("/sdcard/Notifications/.hidden/x.ogg")


def test_list_dir_leaves_out_names_with_line_breaks():
    # The phone's `find` drops any path with a newline in it, so "x.mp3<newline>foo" can never be
    # read back as the different file "x.mp3"; anything else that doesn't check out is dropped.
    dev = _device(
        "10|1700000000|/sdcard/Ringtones/ok.mp3\n"
        "11|1700000000|/sdcard/DCIM/elsewhere.jpg\n"
        "12|1700000000|/sdcard/Ringtones/../DCIM/x.jpg\n"
        "foo\n"
    )
    assert [f.name for f in dev.list_dir("/sdcard/Ringtones")] == ["ok.mp3"]
    command = dev.shell.commands[0]
    assert """! -path "$(printf '*\\n*')\"""" in command
    assert """! -path "$(printf '*\\r*')\"""" in command
    assert command.index("! -path") < command.index("-exec")


def test_list_all_sees_deep_files_but_nothing_hidden():
    dev = _device(
        "10|1700000000|/sdcard/Ringtones/A/B/C/D/deep.ogg\n"
        "11|1700000000|/sdcard/Ringtones/bad. /x.ogg\n"
        "12|1700000000|/sdcard/Ringtones/.thumbnails/x.ogg\n"
        "13|1700000000|/sdcard/Alarms/other.ogg\n"
    )
    files = dev.list_all("/sdcard/Ringtones")
    assert sorted(f.path for f in files) == [
        "/sdcard/Ringtones/A/B/C/D/deep.ogg",
        "/sdcard/Ringtones/bad. /x.ogg",
    ]
    assert "! -path" in dev.shell.commands[0]


def test_invisible_formatting_is_allowed_but_not_direction_controls():
    from soundmanager.adb import display_name, valid_phone_file_name, valid_subfolder

    assert valid_phone_file_name("family 👨\u200d👩\u200d👧.mp3")  # zero-width joiners
    assert valid_phone_file_name("sound\u00adtrack.mp3")  # soft hyphen
    assert valid_subfolder("Fun\u200dStuff")
    for bidi in ("\u200e", "\u200f", "\u061c", "\u202a", "\u202e", "\u2066", "\u2069"):
        assert not valid_phone_file_name(f"tone{bidi}.mp3"), repr(bidi)
    assert display_name("tone\u202e3pm.exe\nx") == "tone\ufffd3pm.exe\ufffdx"


def test_disconnect_errors_are_only_adbs_own():
    from soundmanager.adb import AdbError, is_disconnect_error

    gone = [
        "adb: device 'R5XX00TEST1' not found",
        "error: device '192.168.1.20:41234' not found",
        "error: no devices/emulators found",
        "adb: device offline",
        "error: device unauthorized.\nThis adb server's $ADB_VENDOR_KEYS is not set",
        "error: closed",
        "adb: error: failed to read copy response: connection reset by peer",
        "adb: error: failed to get feature set: device 'x' not found",
        "error: protocol fault (couldn't read status): Connection reset by peer",
        "adb timed out (shell).",
        "The connection to the phone was interrupted.",
    ]
    for text in gone:
        assert is_disconnect_error(AdbError(text)), text
    not_gone = [
        "sh: cmd: inaccessible or not found",
        "rm: /sdcard/Ringtones/x: No such file or directory",
        "Error while accessing provider:media",
        "/system/bin/sh: settings: not found",
        "Refusing to upload outside the sound folders",
        "A command on the phone failed (exit code 1).",
        "sh: error: closed",
    ]
    for text in not_gone:
        assert not is_disconnect_error(AdbError(text)), text
    assert not is_disconnect_error(RuntimeError("error: closed"))


@pytest.mark.parametrize("brk", ["\u2028", "\u2029", "\r", "\x0b", "\x0c", "\x1c", "\x85"])
def test_stat_listing_is_split_at_newlines_only(brk):
    # str.splitlines() would also split here, reading "a.mp3<brk>b.mp3" as a file "a.mp3".
    out = f"5|2|/sdcard/Ringtones/a.mp3{brk}b.mp3\n6|2|/sdcard/Ringtones/ok.mp3\r\n"
    assert [f.path for f in parse_stat_listing(out)] == ["/sdcard/Ringtones/ok.mp3"]


def test_stat_listing_drops_paths_with_control_characters():
    out = "5|2|/sdcard/Ringtones/a\tb.mp3\n6|-3|/sdcard/Ringtones/old.mp3\n7|x|/sdcard/y.mp3\n"
    assert [(f.name, f.mtime) for f in parse_stat_listing(out)] == [("old.mp3", -3)]


def test_output_lines_splits_only_at_newlines():
    from soundmanager.adb import output_lines

    assert output_lines("a\rb\u2028c\r\nd\n") == ["a\rb\u2028c", "d", ""]


def test_adb_output_keeps_a_lone_carriage_return(monkeypatch):
    """Text mode would turn a lone "\\r" (part of a name) into a line break."""
    import subprocess

    from soundmanager import adb

    monkeypatch.setattr(adb, "find_tool", lambda name: "adb")
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(cmd, 0, stdout=b"a\rb\r\nc\n", stderr=b"")

    monkeypatch.setattr(adb.subprocess, "run", fake_run)
    assert adb.AdbDevice("FAKE1").shell("x") == "a\rb\r\nc\n"
    assert not seen.get("text") and "encoding" not in seen


def test_line_and_paragraph_separators_are_hidden_controls():
    from soundmanager.adb import display_name, has_hidden_controls, valid_phone_file_name

    for sep in ("\u2028", "\u2029", "\x85"):
        assert has_hidden_controls(f"a{sep}b")
        assert not valid_phone_file_name(f"tone{sep}.mp3")
        assert display_name(f"a{sep}b") == "a\ufffdb"


def test_invisible_formatting_is_shown_by_its_code():
    from soundmanager.adb import display_name, valid_phone_file_name

    # Allowed in names (so such a file can still be backed up), but never shown invisibly:
    # "tone<U+200B>.mp3" must not look exactly like "tone.mp3".
    assert valid_phone_file_name("tone\u200b.mp3")
    assert display_name("tone\u200b.mp3") == "tone\u27e8U+200B\u27e9.mp3"
    assert display_name("a\u00adb\u2060c\ufeff") == (
        "a\u27e8U+00AD\u27e9b\u27e8U+2060\u27e9c\u27e8U+FEFF\u27e9"
    )
    assert display_name("x\U000e0041.mp3") == "x\u27e8U+E0041\u27e9.mp3"  # a tag, no emoji
    # Left alone: joiners in emoji, the variation selector, and the tags of a flag emoji.
    family = "\U0001f468\u200d\U0001f469\u200d\U0001f467"
    assert display_name(family) == family
    assert display_name("\u2764\ufe0f.mp3") == "\u2764\ufe0f.mp3"
    assert display_name("\u0928\u094d\u200c\u0928") == "\u0928\u094d\u200c\u0928"  # ZWNJ
    england = "\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f"
    assert display_name(f"{england} anthem.mp3") == f"{england} anthem.mp3"
