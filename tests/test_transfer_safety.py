"""Upload/download behave safely when the phone disconnects, and phone file names can't escape."""

from pathlib import Path

import pytest

from soundmanager import adb
from soundmanager.journal import Journal


class FakeTransport(adb.AdbDevice):
    """AdbDevice whose adb calls hit an in-memory 'phone' filesystem."""

    def __init__(self, files=None):
        super().__init__("FAKE1")
        self.files: dict[str, bytes] = dict(files or {})
        self.fail_on: str | None = None  # "push", "pull", "mv" -> simulate a disconnect there
        self.truncate_push = False
        self.rescanned: list[str] = []

    def _gone(self):
        return adb.AdbError("adb: device 'FAKE1' not found")

    def _adb(self, *args, timeout=60):
        cmd = args[0]
        if cmd == "push":
            if self.fail_on == "push":
                self.files[args[2]] = b"partial"  # half a file arrived, then the cable went
                raise self._gone()
            data = Path(args[1]).read_bytes()
            self.files[args[2]] = data[: len(data) // 2] if self.truncate_push else data
            return ""
        if cmd == "pull":
            if self.fail_on == "pull":
                Path(args[2]).write_bytes(b"partial")
                raise self._gone()
            Path(args[2]).write_bytes(self.files[args[1]])
            return ""
        raise AssertionError(args)

    def _find(self, path: str) -> str | None:
        """The stored file *path* names. Like phone storage, names match ignoring case and
        Unicode spelling (composed or decomposed accents)."""
        key = adb.name_key(path)
        return next((p for p in self.files if adb.name_key(p) == key), None)

    def _is_dir(self, path: str) -> bool:
        key = adb.name_key(path) + "/"
        return any(adb.name_key(p).startswith(key) for p in self.files)

    def _mv(self, src: str, dest: str) -> None:
        if self.fail_on == "mv":
            raise self._gone()
        data = self.files.pop(src)
        if (old := self._find(dest)) is not None:
            del self.files[old]  # replaced, keeping the existing spelling like real storage
            dest = old
        self.files[dest] = data

    def _if_taken_else_mv(self, command: str) -> str:
        """`if [ -d X ]; then echo T; else mv -f A X; fi` (or `[ -e X ] || [ -L X ]`)."""
        import shlex

        toks = list(shlex.shlex(command, posix=True, punctuation_chars=";|"))
        then, els = toks.index("then"), toks.index("else")
        cond = toks[1 : then - 1]
        taken = False
        for i in range(0, len(cond), 5):  # "[", flag, path, "]", "||"
            _, flag, path, _ = cond[i : i + 4]
            taken |= (
                self._is_dir(path)
                if flag == "-d"
                else (self._find(path) is not None or self._is_dir(path))
            )
        if taken:
            assert toks[then + 1] == "echo"
            return toks[then + 2] + "\n"
        mv = toks[els + 1 : toks.index(";", els)]
        assert mv[:2] == ["mv", "-f"]
        self._mv(mv[2], mv[3])
        return ""

    def shell(self, command, timeout=60):
        import shlex

        if command.startswith("if "):
            return self._if_taken_else_mv(command)
        argv = shlex.split(command)
        if argv[0] == "mkdir":
            return ""
        if argv[0] == "stat":
            data = self.files.get(argv[3])
            return f"{len(data)}\n" if data is not None else ""
        if argv[0] == "mv":
            self._mv(argv[2], argv[3])
            return ""
        if argv[:2] == ["am", "broadcast"]:
            if self.fail_on:
                raise self._gone()
            self.rescanned.append(argv[-1])
            return "Broadcast completed: result=0"
        if argv[0] == "rm":
            if self.fail_on:
                raise self._gone()  # still disconnected: cleanup can't happen yet
            self.files.pop(argv[2], None)
            return ""
        raise AssertionError(argv)


FINAL = "/sdcard/Ringtones/tone.mp3"


@pytest.fixture
def song(tmp_path):
    p = tmp_path / "tone.mp3"
    p.write_bytes(b"NEW SONG DATA" * 100)
    return p


def test_upload_success_replaces_atomically(song):
    phone = FakeTransport({FINAL: b"old"})
    phone.push(song, "/sdcard/Ringtones")
    assert phone.files == {FINAL: song.read_bytes()}  # no temp file left
    # Android is told to re-read the final file so pickers show its real name, not the temp one.
    assert phone.rescanned == ["file:///storage/emulated/0/Ringtones/tone.mp3"]


def test_rescan_uri_encodes_awkward_names(tmp_path):
    odd = tmp_path / "Tone #1 50% (v2).mp3"
    odd.write_bytes(b"x")
    phone = FakeTransport()
    phone.push(odd, "/sdcard/Ringtones")
    assert phone.rescanned == [
        "file:///storage/emulated/0/Ringtones/Tone%20%231%2050%25%20%28v2%29.mp3"
    ]


@pytest.mark.parametrize("where", ["push", "mv"])
def test_upload_interrupted_keeps_original_file(song, where):
    phone = FakeTransport({FINAL: b"old"})
    phone.fail_on = where
    with pytest.raises(adb.AdbError):
        phone.push(song, "/sdcard/Ringtones")
    assert phone.files[FINAL] == b"old"  # original untouched
    leftovers = [p for p in phone.files if p != FINAL]
    assert all(Path(p).name.startswith(".") and p.endswith(adb.PARTIAL_SUFFIX) for p in leftovers)


def test_no_replace_upload_never_replaces_a_differently_spelled_name(song):
    # The phone already has these, spelled differently from the upload ("tone.mp3" into
    # "cartoons" vs "Cartoons", and an accented name in its other Unicode spelling).
    phone = FakeTransport(
        {
            "/sdcard/Ringtones/cartoons/TONE.mp3": b"someone else's",
            "/sdcard/Ringtones/cartoons/tone (2).mp3": b"another",
            "/sdcard/Ringtones/Café/ping.ogg": b"accent",
        }
    )
    path = phone.push(song, "/sdcard/Ringtones/Cartoons", replace=False)
    assert path == "/sdcard/Ringtones/Cartoons/tone (3).mp3"
    assert phone.files["/sdcard/Ringtones/cartoons/TONE.mp3"] == b"someone else's"
    assert phone.files["/sdcard/Ringtones/cartoons/tone (2).mp3"] == b"another"

    ping = song.with_name("ping.ogg")
    ping.write_bytes(b"new ping")
    path = phone.push(ping, "/sdcard/Ringtones/Café", replace=False)
    assert path.endswith("/ping (2).ogg")
    assert phone.files["/sdcard/Ringtones/Café/ping.ogg"] == b"accent"
    assert not any(p.endswith(adb.PARTIAL_SUFFIX) for p in phone.files)


def test_upload_never_lands_inside_a_folder_of_the_same_name(song):
    phone = FakeTransport({"/sdcard/Ringtones/tone.mp3/inner.ogg": b"x"})
    with pytest.raises(adb.AdbError, match="folder"):
        phone.push(song, "/sdcard/Ringtones")
    assert phone.files == {"/sdcard/Ringtones/tone.mp3/inner.ogg": b"x"}  # temp file removed
    path = phone.push(song, "/sdcard/Ringtones", replace=False)
    assert path == "/sdcard/Ringtones/tone (2).mp3"


def test_truncated_upload_is_rejected(song):
    phone = FakeTransport({FINAL: b"old"})
    phone.truncate_push = True
    with pytest.raises(adb.AdbError, match="incomplete"):
        phone.push(song, "/sdcard/Ringtones")
    assert phone.files == {FINAL: b"old"}


def test_unfinished_uploads_are_hidden_from_listings():
    out = f"10|1|/sdcard/Ringtones/.abc{adb.PARTIAL_SUFFIX}\n20|1|/sdcard/Ringtones/ok.mp3\n"
    assert [f.name for f in adb.parse_stat_listing(out)] == ["ok.mp3"]


def test_download_interrupted_leaves_no_partial_file(tmp_path):
    phone = FakeTransport({FINAL: b"data"})
    phone.fail_on = "pull"
    with pytest.raises(adb.AdbError):
        phone.pull(FINAL, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_download_never_overwrites(tmp_path):
    phone = FakeTransport({FINAL: b"data"})
    (tmp_path / "tone.mp3").write_bytes(b"mine")
    dest = phone.pull(FINAL, tmp_path)
    assert dest.name == "tone (2).mp3"
    assert (tmp_path / "tone.mp3").read_bytes() == b"mine"


@pytest.mark.parametrize(
    "phone_name",
    ["..\\..\\evil.mp3", "a\\..\\..\\b.mp3", "CON.mp3", "what?:*.mp3", "...", "nul"],
)
def test_phone_file_names_cannot_escape_download_folder(tmp_path, phone_name):
    phone = FakeTransport({f"/sdcard/Ringtones/{phone_name}": b"x"})
    dest = phone.pull(f"/sdcard/Ringtones/{phone_name}", tmp_path)
    assert dest.parent == tmp_path
    assert dest.read_bytes() == b"x"


def test_journal_survives_restart_and_hides_serial(tmp_path):
    j = Journal(tmp_path)
    j.save("SERIAL123", {"kind": "settings", "old": {}, "new": {}})
    assert Journal(tmp_path).load("SERIAL123") is not None  # a new instance (app restart)
    assert all("SERIAL123" not in p.name for p in tmp_path.iterdir())
    (next(tmp_path.iterdir())).write_text("{corrupt")
    assert j.load("SERIAL123") is None  # unreadable entries are discarded, not trusted
