"""Library import and YouTube safety tests. No network access; ffmpeg generates test media."""

import subprocess
import threading
from pathlib import Path

import pytest

from soundmanager import audio, library, youtube
from soundmanager.tools import ToolNotFoundError, find_tool


def make_media(path, *args):
    try:
        ffmpeg = find_tool("ffmpeg")
    except ToolNotFoundError:
        pytest.skip("ffmpeg not installed")
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", *args, str(path)], check=True)
    return path


@pytest.fixture
def video(tmp_path):
    return make_media(
        tmp_path / "My Clip.mp4",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
        "-f", "lavfi", "-i", "color=c=black:s=64x64:d=3",
        "-c:a", "aac", "-shortest",
    )  # fmt: skip


def test_import_video_copies_aac_without_reencoding(video, tmp_path):
    lib = tmp_path / "lib"
    out = library.import_file(video, lib)
    assert out == lib / "My Clip.m4a"
    assert audio.audio_codec(out) == "aac"
    assert audio.probe_duration(out) == pytest.approx(3, abs=0.2)
    assert video.exists()  # original untouched


def test_import_never_overwrites(video, tmp_path):
    lib = tmp_path / "lib"
    first = library.import_file(video, lib)
    second = library.import_file(video, lib)
    assert first != second and second.name == "My Clip (2).m4a"


def test_import_wav_is_converted_and_mp3_is_copied(tmp_path):
    lib = tmp_path / "lib"
    wav = make_media(tmp_path / "a.wav", "-f", "lavfi", "-i", "sine=duration=1")
    mp3 = make_media(tmp_path / "b.mp3", "-f", "lavfi", "-i", "sine=duration=1")
    assert library.import_file(wav, lib).suffix == ".m4a"
    copied = library.import_file(mp3, lib)
    assert copied.read_bytes() == mp3.read_bytes()


def test_failed_import_leaves_nothing_in_library(tmp_path):
    lib = tmp_path / "lib"
    fake = tmp_path / "not really.mp4"
    fake.write_bytes(b"this is not a video")
    with pytest.raises(audio.AudioError):
        library.import_file(fake, lib)
    assert not lib.exists() or list(lib.iterdir()) == []


def test_video_without_audio_is_rejected(tmp_path):
    silent = make_media(tmp_path / "silent.mp4", "-f", "lavfi", "-i", "color=c=red:s=32x32:d=1")
    with pytest.raises(audio.AudioError, match="no audio"):
        library.import_file(silent, tmp_path / "lib")


def test_list_library_skips_hidden_and_non_audio(video, tmp_path):
    lib = tmp_path / "lib"
    library.import_file(video, lib)
    (lib / "notes.txt").write_text("x")
    (lib / ".hidden.mp3").write_bytes(b"x")
    items = library.list_library(lib)
    assert [i.name for i in items] == ["My Clip.m4a"]
    assert items[0].duration == pytest.approx(3, abs=0.2)
    assert library.list_library(tmp_path / "missing") == []


def test_format_duration():
    assert library.format_duration(None) == ""
    assert library.format_duration(29.6) == "0:30"
    assert library.format_duration(3725) == "1:02:05"


def test_ffmpeg_inputs_are_forced_to_local_files(tmp_path):
    assert audio._file_arg(tmp_path / "x.mp3").startswith("file:")


# --------------------------------------------------------------------------- YouTube


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "   ",
        "file:///C:/Windows/win.ini",
        "javascript:alert(1)",
        "ftp://example.com/a.mp3",
        "https://",
        "https://example.com/a b",
        "https://example.com/\nhttps://evil.example",
        "https://example.com/" + "a" * 3000,
    ],
)
def test_validate_url_rejects(bad):
    with pytest.raises(youtube.YoutubeError):
        youtube.validate_url(bad)


def test_validate_url_accepts_and_trims():
    url = "  https://www.youtube.com/watch?v=abc123  "
    assert youtube.validate_url(url) == url.strip()


def test_download_options_enforce_limits(tmp_path):
    opts = youtube.build_options(tmp_path / "lib", tmp_path / "tmp")
    assert opts["noplaylist"] is True and opts["playlist_items"] == "1"
    assert opts["max_filesize"] == youtube.MAX_FILESIZE
    assert opts["paths"]["temp"] == str(tmp_path / "tmp")  # partial files stay out of library
    assert opts["windowsfilenames"] is True
    assert "no-certifi" in opts["compat_opts"]  # TLS stays verified, via the Windows store
    reject = opts["match_filter"]({"duration": youtube.MAX_DURATION_S + 1}, incomplete=False)
    assert reject  # a reason string means "skip this video"
    assert opts["match_filter"]({"duration": 30}, incomplete=False) is None


def test_cancel_stops_the_download_hook(tmp_path):
    import yt_dlp

    cancel = threading.Event()
    hook = youtube.build_options(tmp_path, tmp_path, cancel=cancel)["progress_hooks"][0]
    hook({"status": "downloading", "downloaded_bytes": 1, "total_bytes": 10})  # fine
    cancel.set()
    with pytest.raises(yt_dlp.utils.DownloadCancelled):
        hook({"status": "downloading", "downloaded_bytes": 2, "total_bytes": 10})


def test_update_downloader_runs_pip_safely(monkeypatch):
    import sys

    calls = []

    class Done:
        returncode, stdout, stderr = 0, "2099.1.1\n", ""

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return Done()

    monkeypatch.setattr(youtube.subprocess, "run", fake_run)
    monkeypatch.setattr(youtube, "installed_version", lambda: "2026.1.1")
    assert youtube.update_downloader() == ("2026.1.1", "2099.1.1")
    pip_cmd, kwargs = calls[0]
    assert pip_cmd[:4] == [sys.executable, "-m", "pip", "install"]  # this app's own Python
    assert pip_cmd[-1] == "yt-dlp[default]" and "--upgrade" in pip_cmd
    assert not kwargs.get("shell")  # argument list, never a shell string


def test_update_downloader_reports_pip_failure(monkeypatch):
    class Failed:
        returncode, stdout, stderr = 1, "", "ERROR: network is unreachable"

    monkeypatch.setattr(youtube.subprocess, "run", lambda *a, **k: Failed())
    with pytest.raises(youtube.YoutubeError, match="network is unreachable"):
        youtube.update_downloader()


def test_list_library_includes_subfolders_top_level_first(tmp_path):
    lib = tmp_path / "lib"
    for rel in ("z.mp3", "Cartoons/b.ogg", "Cartoons/Old/a.ogg", "A/B/C/deep.ogg"):
        (lib / rel).parent.mkdir(parents=True, exist_ok=True)
        (lib / rel).write_bytes(b"x")
    (lib / "A/B/C/D").mkdir()
    (lib / "A/B/C/D/too deep.ogg").write_bytes(b"x")
    (lib / ".cache").mkdir()
    (lib / ".cache/hidden.ogg").write_bytes(b"x")
    items = library.list_library(lib, with_duration=False)
    assert [(i.folder, i.name) for i in items] == [
        ("", "z.mp3"),
        ("A/B/C", "deep.ogg"),
        ("Cartoons", "b.ogg"),
        ("Cartoons/Old", "a.ogg"),
    ]
    assert library.list_folders(lib) == ["A", "A/B", "A/B/C", "Cartoons", "Cartoons/Old"]


def test_folder_names_can_never_leave_the_library(tmp_path):
    lib = tmp_path / "lib"
    for bad in ("..", "../x", "a/../../x", ".hidden", "a\\b", "C:", "con", "a/", "/a", "a//b",
                "A/B/C/D"):  # fmt: skip
        with pytest.raises(library.LibraryError):
            library.make_folder(lib, bad)
    assert not (tmp_path / "x").exists()
    assert library.make_folder(lib, "Cartoons/Old") == lib / "Cartoons" / "Old"
    assert library.valid_folder_name("SpongeBob SquarePants")
    assert not library.valid_folder_name("a:b")  # fine on the phone, not on Windows


def test_move_to_folder_never_overwrites(tmp_path):
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "tone.mp3").write_bytes(b"one")
    library.make_folder(lib, "Cartoons")
    (lib / "Cartoons" / "tone.mp3").write_bytes(b"two")
    moved = library.move_to_folder(lib / "tone.mp3", lib, "Cartoons")
    assert moved == lib / "Cartoons" / "tone (2).mp3" and moved.read_bytes() == b"one"
    assert (lib / "Cartoons" / "tone.mp3").read_bytes() == b"two"
    back = library.move_to_folder(moved, lib, "")
    assert back == lib / "tone (2).mp3"


def test_import_into_a_folder_and_library_folder(tmp_path):
    lib = tmp_path / "lib"
    mp3 = make_media(tmp_path / "b.mp3", "-f", "lavfi", "-i", "sine=duration=1")
    out = library.import_file(mp3, lib, "Cartoons")
    assert out == lib / "Cartoons" / "b.mp3"
    assert library.import_file(out, lib) == out  # already in the library: left where it is
    assert library.library_folder(out, lib) == "Cartoons"
    assert library.library_folder(lib / "top.mp3", lib) == ""
    assert library.library_folder(mp3, lib) is None  # not in the library


# --------------------------------------------------------------------------- sound lengths


def count_probes(monkeypatch):
    probed = []

    def fake_probe(path):
        probed.append(path.name)
        return 12.5

    monkeypatch.setattr(audio, "probe_duration", fake_probe)
    return probed


def test_refresh_only_reads_lengths_of_new_or_changed_files(tmp_path, monkeypatch):
    import os

    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "a.mp3").write_bytes(b"a")
    (lib / "b.ogg").write_bytes(b"b")
    probed = count_probes(monkeypatch)
    cache = library.DurationCache()

    items = library.list_library(lib, cache=cache)
    assert sorted(probed) == ["a.mp3", "b.ogg"] and {i.duration for i in items} == {12.5}
    probed.clear()
    items = library.list_library(lib, cache=cache)
    assert probed == [] and {i.duration for i in items} == {12.5}  # nothing ran ffprobe

    (lib / "b.ogg").write_bytes(b"changed")
    os.utime(lib / "b.ogg", ns=(2_000_000_000 * 10**9, 2_000_000_000 * 10**9))
    (lib / "c.m4a").write_bytes(b"c")
    library.list_library(lib, cache=cache)
    assert sorted(probed) == ["b.ogg", "c.m4a"]


def test_lengths_are_remembered_between_runs(tmp_path, monkeypatch):
    lib, cache_file = tmp_path / "lib", tmp_path / "app" / "durations.json"
    lib.mkdir()
    (lib / "a.mp3").write_bytes(b"a")
    probed = count_probes(monkeypatch)
    library.list_library(lib, cache=library.DurationCache(cache_file))
    assert cache_file.is_file() and probed == ["a.mp3"]

    probed.clear()
    items = library.list_library(lib, cache=library.DurationCache(cache_file))  # a new session
    assert probed == [] and items[0].duration == 12.5


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[]",
        '{"version": 99, "entries": {}}',
        '{"version": 1, "entries": []}',
        '{"version": 1, "entries": {"X": "nope"}}',
        '{"version": 1, "entries": {"X": [1, 2, -5]}}',
        '{"version": 1, "entries": {"X": [1, 2, NaN]}}',
        '{"version": 1, "entries": {"X": [true, 2, 3]}}',
    ],
)
def test_a_damaged_lengths_file_is_ignored(tmp_path, monkeypatch, content):
    lib, cache_file = tmp_path / "lib", tmp_path / "durations.json"
    lib.mkdir()
    (lib / "a.mp3").write_bytes(b"a")
    cache_file.write_text(content.replace("X", str(lib / "a.mp3").replace("\\", "\\\\")))
    probed = count_probes(monkeypatch)
    items = library.list_library(lib, cache=library.DurationCache(cache_file))
    assert probed == ["a.mp3"] and items[0].duration == 12.5  # read again, no crash


# --------------------------------------------------------------------------- downloads


class FakeYoutubeDL:
    """Stands in for yt_dlp.YoutubeDL: "downloads" a local file, no network."""

    source = None
    after = None

    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=True):
        home = Path(self.opts["paths"]["home"])
        home.mkdir(parents=True, exist_ok=True)
        dest = home / f"A Song [abc123]{self.source.suffix}"
        dest.write_bytes(self.source.read_bytes())
        if self.after:
            self.after()
        return {"duration": 3, "requested_downloads": [{"filepath": str(dest)}]}


def test_download_converts_with_our_own_ffmpeg(tmp_path, monkeypatch):
    import yt_dlp

    opus = make_media(
        tmp_path / "src.webm", "-f", "lavfi", "-i", "sine=duration=1", "-c:a", "libopus"
    )
    FakeYoutubeDL.source, FakeYoutubeDL.after = opus, None
    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYoutubeDL)
    out = youtube.download_audio("https://example.com/watch?v=abc123", tmp_path / "lib")
    assert out == tmp_path / "lib" / "A Song [abc123].m4a"
    assert audio.audio_codec(out) == "aac"
    opts = youtube.build_options(tmp_path, tmp_path)
    assert opts["postprocessors"] == [] and opts["fixup"] == "never"


def test_cancel_after_the_download_skips_the_conversion(tmp_path, monkeypatch):
    import yt_dlp

    opus = make_media(
        tmp_path / "src.webm", "-f", "lavfi", "-i", "sine=duration=1", "-c:a", "libopus"
    )
    cancel = threading.Event()
    FakeYoutubeDL.source, FakeYoutubeDL.after = opus, cancel.set  # cancel pressed meanwhile
    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYoutubeDL)
    converted = []
    monkeypatch.setattr(audio, "extract_best", lambda *a: converted.append(a))
    with pytest.raises(youtube.Cancelled):
        youtube.download_audio("https://example.com/x", tmp_path / "lib", cancel=cancel)
    assert converted == [] and list((tmp_path / "lib").iterdir()) == []


def test_cancel_stops_post_processing_hooks(tmp_path):
    import yt_dlp

    cancel = threading.Event()
    hook = youtube.build_options(tmp_path, tmp_path, cancel=cancel)["postprocessor_hooks"][0]
    hook({"status": "started"})
    cancel.set()
    with pytest.raises(yt_dlp.utils.DownloadCancelled):
        hook({"status": "started"})
