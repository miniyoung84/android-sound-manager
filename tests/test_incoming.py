"""Bringing in files, folders and zip files (untrusted input)."""

import stat
import zipfile
from pathlib import Path

import pytest

from soundmanager import incoming

AUDIO = (".mp3", ".ogg", ".m4a")
VIDEO = (".mp4",)


def make_zip(path: Path, entries: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return path


def mark_encrypted(path: Path, name: str) -> None:
    """Set the "encrypted" flag on entry *name* (the zipfile module can't write such zips)."""
    data = bytearray(path.read_bytes())
    raw = name.encode()
    for signature, flag_at, name_at in ((b"PK\x03\x04", 6, 30), (b"PK\x01\x02", 8, 46)):
        start = 0
        while (i := data.find(signature, start)) >= 0:
            start = i + 4
            if data[i + name_at : i + name_at + len(raw)] == raw:
                data[i + flag_at] |= 0x1
    path.write_bytes(bytes(data))


def where(found):
    return [(s.folder, s.name) for s in found.sources]


# --------------------------------------------------------------------------- names


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("Zelda", "Zelda"),
        ("tone\u202egpj.mp3", "tonegpj.mp3"),  # text-direction trick removed
        ("a\u200bb", "ab"),  # invisible character removed
        ("line\nbreak", "linebreak"),
        ("what?.mp3", "what_.mp3"),  # not allowed on Windows
        ("con", "_con"),  # reserved on Windows
        ("..", ""),
        (" . ", ""),
        ("\u202e", ""),
        ("👨\u200d👩\u200d👧", "👨\u200d👩\u200d👧"),  # joiners inside emoji are kept
        ("COM¹", "_COM¹"),  # also reserved on Windows
        ("conout$", "_conout$"),
    ],
)
def test_clean_name(raw, clean):
    assert incoming.clean_name(raw) == clean


@pytest.mark.parametrize("raw", ["  .mp3", ".mp3", "\u202e.mp3", "..mp3"])
def test_file_names_with_nothing_before_the_extension_are_unusable(raw):
    assert incoming.clean_name(raw, keep_suffix=True) == ""


def test_long_names_keep_their_extension():
    name = incoming.clean_name("x" * 400 + ".mp3", keep_suffix=True)
    assert name.endswith(".mp3") and len(name) <= incoming.MAX_NAME_CHARS


def test_join_folder_merges_levels_beyond_the_limit():
    assert incoming.join_folder("", "") == ""
    assert incoming.join_folder("Games", "") == "Games"
    assert incoming.join_folder("", "Pack/Sub") == "Pack/Sub"
    assert incoming.join_folder("Games/Mario", "Pack/Sub/Deeper") == "Games/Mario/Pack"


# --------------------------------------------------------------------------- folders


def test_folder_becomes_a_subfolder_keeping_its_structure(tmp_path):
    top = tmp_path / "Zelda"
    (top / "Items" / "Rare" / "Deeper").mkdir(parents=True)
    (top / "intro.mp3").write_bytes(b"x")
    (top / "Items" / "rupee.ogg").write_bytes(b"x")
    (top / "Items" / "Rare" / "Deeper" / "fairy.m4a").write_bytes(b"x")  # 4 levels: merged
    (top / "notes.txt").write_bytes(b"x")
    (top / "clip.mp4").write_bytes(b"x")
    (top / ".hidden.mp3").write_bytes(b"x")
    (top / "__MACOSX").mkdir()
    (top / "__MACOSX" / "junk.mp3").write_bytes(b"x")

    found = incoming.find([top], AUDIO, VIDEO)
    assert where(found) == [
        ("Zelda", "intro.mp3"),
        ("Zelda/Items", "rupee.ogg"),
        ("Zelda/Items/Rare", "fairy.m4a"),
    ]
    assert not any(s.loose for s in found.sources)
    assert found.skipped == [
        "clip.mp4: a video (add it on its own to take the audio out)",
        "notes.txt: not a sound",
    ]


def test_loose_files_and_folders_together(tmp_path):
    (tmp_path / "a.mp3").write_bytes(b"x")
    (tmp_path / "b.txt").write_bytes(b"x")
    (tmp_path / "Pack").mkdir()
    (tmp_path / "Pack" / "c.ogg").write_bytes(b"x")
    found = incoming.find([tmp_path / "a.mp3", tmp_path / "b.txt", tmp_path / "Pack"], AUDIO)
    assert where(found) == [("", "a.mp3"), ("Pack", "c.ogg")]
    assert [s.loose for s in found.sources] == [True, False]
    assert found.skipped == ["b.txt: not a sound"]


def test_folder_walk_and_sound_count_are_capped(tmp_path, monkeypatch):
    top = tmp_path / "Many"
    top.mkdir()
    for i in range(5):
        (top / f"{i}.mp3").write_bytes(b"x")
    monkeypatch.setattr(incoming, "MAX_SOUNDS", 3)
    found = incoming.find([top], AUDIO)
    assert len(found.sources) == 3
    assert sum("only 3 sounds" in s for s in found.skipped) == 2

    monkeypatch.setattr(incoming, "MAX_SOUNDS", 100)
    monkeypatch.setattr(incoming, "MAX_WALK_ENTRIES", 2)
    found = incoming.find([top], AUDIO)
    assert len(found.sources) == 2
    assert any("only the first 2 entries" in s for s in found.skipped)


def test_links_inside_folders_are_not_followed(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.mp3").write_bytes(b"x")
    top = tmp_path / "Pack"
    top.mkdir()
    try:
        (top / "link").symlink_to(outside, target_is_directory=True)
        (top / "file.mp3").symlink_to(outside / "secret.mp3")
    except OSError:
        pytest.skip("this account can't make links")
    found = incoming.find([top], AUDIO)
    assert found.sources == []
    assert sorted(found.skipped) == [
        "file.mp3: a link (not followed)",
        "link: a link (not followed)",
    ]


# --------------------------------------------------------------------------- zips


def test_zip_with_one_top_folder_uses_that_folder(tmp_path):
    z = make_zip(
        tmp_path / "Download (3).zip",
        {"Mario/coin.mp3": b"1", "Mario/Galaxy/star.ogg": b"2", "Mario/readme.txt": b"3"},
    )
    found = incoming.find([z], AUDIO)
    assert where(found) == [("Mario", "coin.mp3"), ("Mario/Galaxy", "star.ogg")]
    assert found.skipped == ["readme.txt: not a sound"]


def test_zip_with_loose_files_is_named_after_the_zip(tmp_path):
    z = make_zip(tmp_path / "Pack.zip", {"a.mp3": b"1", "Sub/b.mp3": b"2"})
    assert where(incoming.find([z], AUDIO)) == [("Pack", "a.mp3"), ("Pack/Sub", "b.mp3")]


def test_zip_top_folder_ignores_case_and_other_files(tmp_path):
    z = make_zip(
        tmp_path / "Mix.zip",
        {"Pack/a.mp3": b"1", "pack/Sub/b.mp3": b"2", "readme.txt": b"x", "Other/": b""},
    )
    found = incoming.find([z], AUDIO)
    assert where(found) == [("Pack", "a.mp3"), ("Pack/Sub", "b.mp3")]  # one spelling


def test_zip_top_folder_with_an_unusable_name_falls_back_to_the_zip_name(tmp_path):
    z = make_zip(tmp_path / "Mix.zip", {"\u200b/a.mp3": b"1"})
    assert where(incoming.find([z], AUDIO)) == [("Mix", "a.mp3")]


def test_very_long_or_deep_zip_paths_are_skipped_quickly(tmp_path):
    deep = "ab/" * 5000 + "x.mp3"
    z = make_zip(tmp_path / "Deep.zip", {deep: b"1", "ok/y.mp3": b"2"})
    found = incoming.find([z], AUDIO)
    assert where(found) == [("ok", "y.mp3")]
    assert found.skipped == ["x.mp3: a path that's too long"]

    levels = "/".join("abcdefghij"[i % 10] for i in range(40)) + "/z.mp3"  # short but deep
    z = make_zip(tmp_path / "Deep2.zip", {levels: b"1"})
    assert incoming.find([z], AUDIO).skipped == ["z.mp3: a path that's too long"]


def test_dropped_link_to_a_folder_is_not_followed(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (real / "a.mp3").write_bytes(b"x")
    link = tmp_path / "link"
    try:
        link.symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("this account can't make links")
    found = incoming.find([link], AUDIO)
    assert found.sources == [] and found.skipped == ["link: a link (not followed)"]


def test_stale_temp_folders_are_removed(tmp_path, monkeypatch):
    import os
    import time

    monkeypatch.setattr(incoming.tempfile, "gettempdir", lambda: str(tmp_path))
    old = tmp_path / f"{incoming.TEMP_PREFIX}old"
    new = tmp_path / f"{incoming.TEMP_PREFIX}new"
    other = tmp_path / "someone-elses"
    for d in (old, new, other):
        (d / "1").mkdir(parents=True)
        (d / "1" / "a.mp3").write_bytes(b"x")
    two_days_ago = time.time() - 2 * 24 * 3600
    for d in (old, other):
        os.utime(d, (two_days_ago, two_days_ago))
    incoming.remove_stale_temp()
    assert not old.exists() and new.exists() and other.exists()


def test_unsafe_zip_entries_are_left_out(tmp_path):
    entries = {
        "../escape.mp3": b"1",
        "Pack/../../escape2.mp3": b"2",
        "/abs/rooted.mp3": b"3",  # read as folder "abs", never as a path
        "Pack/.hidden.mp3": b"4",
        "__MACOSX/Pack/._a.mp3": b"5",
        "Pack/inner.zip": b"6",
        "Pack/a\u202egpj.mp3": b"7",
        "Pack/ok.mp3": b"8",
    }
    z = make_zip(tmp_path / "Bad.zip", entries)
    with zipfile.ZipFile(z, "a") as zf:
        link = zipfile.ZipInfo("Pack/link.mp3")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(link, "/etc/passwd")
        zf.writestr("Pack/locked.mp3", b"x")
    mark_encrypted(z, "Pack/locked.mp3")
    found = incoming.find([z], AUDIO)
    assert where(found) == [
        ("Bad/abs", "rooted.mp3"),
        ("Bad/Pack", "agpj.mp3"),
        ("Bad/Pack", "ok.mp3"),
    ]
    assert sorted(found.skipped) == sorted(
        [
            "../escape.mp3: an unsafe path in the zip",
            "Pack/../../escape2.mp3: an unsafe path in the zip",
            "inner.zip: a zip inside a folder or zip (add it on its own)",
            "link.mp3: a link (not followed)",
            "locked.mp3: password-protected",
        ]
    )


def test_not_a_zip_and_too_many_entries(tmp_path, monkeypatch):
    fake = tmp_path / "fake.zip"
    fake.write_bytes(b"not a zip at all")
    assert incoming.find([fake], AUDIO).skipped == ["fake.zip: not a zip file that can be read"]

    z = make_zip(tmp_path / "big.zip", {f"{i}.mp3": b"x" for i in range(3)})
    monkeypatch.setattr(incoming, "MAX_ZIP_ENTRIES", 2)
    found = incoming.find([z], AUDIO)
    assert found.sources == [] and found.skipped == ["big.zip: has more than 2 files in it"]


def test_extracting_writes_only_into_the_temp_folder(tmp_path):
    z = make_zip(tmp_path / "Pack.zip", {"../../evil/a.mp3": b"no", "x/y/b.mp3": b"bee"})
    found = incoming.find([z], AUDIO)
    temp = tmp_path / "temp"
    temp.mkdir()
    with incoming.Extractor(temp) as extract:
        (source,) = found.sources
        local = extract.local_file(source)
        assert local.read_bytes() == b"bee" and local.name == "b.mp3"
        assert local.is_relative_to(temp)
        extract.discard(local)
        assert list(temp.iterdir()) == []  # nothing left once used
    assert not (tmp_path / "evil").exists()


def test_files_on_disk_are_used_where_they_are_and_never_deleted(tmp_path):
    f = tmp_path / "a.mp3"
    f.write_bytes(b"x")
    (source,) = incoming.find([f], AUDIO).sources
    with incoming.Extractor(tmp_path / "temp") as extract:
        assert extract.local_file(source) == f
        extract.discard(f)
    assert f.exists()


def test_size_limits_count_what_is_really_extracted(tmp_path, monkeypatch):
    z = make_zip(tmp_path / "Pack.zip", {"a.mp3": b"a" * 100, "b.mp3": b"b" * 100})
    found = incoming.find([z], AUDIO)
    temp = tmp_path / "temp"
    temp.mkdir()

    monkeypatch.setattr(incoming, "MAX_FILE_BYTES", 50)
    with incoming.Extractor(temp) as extract, pytest.raises(incoming.Skip):
        extract.local_file(found.sources[0])

    monkeypatch.setattr(incoming, "MAX_FILE_BYTES", 1000)
    monkeypatch.setattr(incoming, "MAX_TOTAL_BYTES", 150)
    monkeypatch.setattr(incoming, "_CHUNK", 10)
    with incoming.Extractor(temp) as extract:
        extract.discard(extract.local_file(found.sources[0]))
        with pytest.raises(incoming.IncomingError):
            extract.local_file(found.sources[1])
    assert list(temp.iterdir()) == []  # the partial file was removed


def test_a_zip_that_changed_since_it_was_read_is_skipped(tmp_path):
    z = make_zip(tmp_path / "Pack.zip", {"a.mp3": b"a"})
    found = incoming.find([z], AUDIO)
    make_zip(z, {"other.mp3": b"b"})
    with incoming.Extractor(tmp_path) as extract, pytest.raises(incoming.Skip, match="changed"):
        extract.local_file(found.sources[0])


def test_damaged_zip_entry_is_skipped(tmp_path):
    z = make_zip(tmp_path / "Pack.zip", {"a.mp3": b"a" * 1000})
    data = bytearray(z.read_bytes())
    data[100:110] = b"\xff" * 10  # inside the sound itself: its checksum no longer matches
    z.write_bytes(bytes(data))
    found = incoming.find([z], AUDIO)
    temp = tmp_path / "temp"
    temp.mkdir()
    with incoming.Extractor(temp) as extract, pytest.raises(incoming.Skip, match="damaged"):
        extract.local_file(found.sources[0])
    assert list(temp.iterdir()) == []
