import subprocess

import pytest

from soundmanager import audio
from soundmanager.audio import EditSpec, build_filters, export, extract_audio, probe_duration
from soundmanager.tools import ToolNotFoundError, find_tool


def test_build_filters_places_fade_out_at_clip_end():
    spec = EditSpec(fade_in=1, fade_out=2, gain_db=-3, normalize=True)
    assert build_filters(spec, clip_duration=10) == [
        "volume=-3dB",
        "loudnorm=I=-14:TP=-1.5:LRA=11",
        "afade=t=in:st=0:d=1",
        "afade=t=out:st=8.000:d=2",
    ]


def test_build_filters_empty_for_noop_edit():
    assert build_filters(EditSpec(), clip_duration=5) == []


@pytest.fixture
def tone_video(tmp_path):
    try:
        ffmpeg = find_tool("ffmpeg")
    except ToolNotFoundError:
        pytest.skip("ffmpeg not installed")
    path = tmp_path / "clip.mp4"
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=5",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=64x64:d=5",
            "-shortest",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


def test_extract_then_trim(tone_video, tmp_path):
    audio = extract_audio(tone_video, tmp_path / "tone.ogg")
    assert probe_duration(audio) == pytest.approx(5, abs=0.2)

    clip = export(audio, tmp_path / "clip.mp3", EditSpec(start=1, end=3, fade_out=0.5))
    assert probe_duration(clip) == pytest.approx(2, abs=0.2)


def make_tone(path, rate, seconds=2):
    try:
        ffmpeg = find_tool("ffmpeg")
    except ToolNotFoundError:
        pytest.skip("ffmpeg not installed")
    subprocess.run(
        [ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi",
         "-i", f"sine=frequency=440:duration={seconds}:sample_rate={rate}", str(path)],
        check=True,
    )  # fmt: skip
    return path


def sample_rate(path) -> int:
    return audio.stream_info(path).sample_rate


@pytest.mark.parametrize("fmt", [".ogg", ".m4a", ".mp3", ".wav"])
def test_normalize_keeps_a_phone_friendly_sample_rate(tmp_path, fmt):
    """loudnorm works at 192 kHz; the result must come back to the source rate (max 48 kHz)."""
    src = make_tone(tmp_path / "tone.wav", 44100)
    out = export(src, tmp_path / f"out{fmt}", EditSpec(normalize=True, fade_out=0.5))
    assert sample_rate(out) == 44100
    assert probe_duration(out) == pytest.approx(2, abs=0.2)


def test_high_sample_rates_are_brought_down_to_48k(tmp_path):
    src = make_tone(tmp_path / "hires.wav", 96000)
    assert sample_rate(export(src, tmp_path / "a.ogg", EditSpec(normalize=True))) == 48000
    assert sample_rate(export(src, tmp_path / "b.m4a", EditSpec())) == 48000
    assert sample_rate(extract_audio(src, tmp_path / "c.mp3")) == 48000
    assert sample_rate(audio.extract_best(src, tmp_path / "d")) == 48000  # converted to AAC


def test_export_can_be_cut_short_for_previews(tmp_path):
    src = make_tone(tmp_path / "tone.wav", 44100, seconds=4)
    out = export(src, tmp_path / "p.wav", EditSpec(start=0.5, end=4, fade_out=1), max_length=1)
    assert probe_duration(out) == pytest.approx(1, abs=0.05)


def test_ffmpeg_that_runs_too_long_is_stopped_with_a_clear_error(tmp_path, monkeypatch):
    src = make_tone(tmp_path / "tone.wav", 44100)
    monkeypatch.setattr(audio, "ffmpeg_timeout", lambda duration: 0.001)
    with pytest.raises(audio.AudioError, match="took too long"):
        export(src, tmp_path / "out.ogg", EditSpec(normalize=True))
    with pytest.raises(audio.AudioError, match="took too long"):
        audio.waveform_peaks(src)


def test_ffprobe_has_a_time_limit(tmp_path, monkeypatch):
    src = make_tone(tmp_path / "tone.wav", 44100)
    monkeypatch.setattr(audio, "PROBE_TIMEOUT", 0.001)
    with pytest.raises(audio.AudioError, match="ffprobe took too long"):
        probe_duration(src)


def test_ffmpeg_timeout_scales_with_length():
    assert audio.ffmpeg_timeout(10) == pytest.approx(130)
    assert audio.ffmpeg_timeout(3600) > audio.ffmpeg_timeout(60)
    assert audio.ffmpeg_timeout(None) == audio.ffmpeg_timeout(3600)
