from pathlib import Path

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
    assert not devices[1].ready and devices[1].label == "emulator-5554 (unauthorized)"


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
