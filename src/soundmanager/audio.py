"""Audio extraction and editing via ffmpeg/ffprobe."""

from __future__ import annotations

import json
import math
import subprocess
import sys
from array import array
from dataclasses import dataclass, replace
from pathlib import Path

from . import procs
from .tools import find_tool

PROBE_TIMEOUT = 30.0  # seconds; ffprobe only reads a file's header
MAX_SAMPLE_RATE = 48000  # what phones play everywhere; higher rates gain nothing for ringtones

# Output container -> ffmpeg encoder arguments. All of these play on Android.
ENCODERS: dict[str, list[str]] = {
    ".ogg": ["-c:a", "libvorbis", "-q:a", "6"],
    ".mp3": ["-c:a", "libmp3lame", "-q:a", "2"],
    ".m4a": ["-c:a", "aac", "-b:a", "192k"],
    ".wav": ["-c:a", "pcm_s16le"],
}

# Source codecs we can keep as-is (no quality loss) and the container to put them in.
COPYABLE: dict[str, str] = {"aac": ".m4a", "mp3": ".mp3", "vorbis": ".ogg"}


class AudioError(RuntimeError):
    pass


@dataclass(frozen=True)
class EditSpec:
    """A non-destructive edit applied when exporting."""

    start: float = 0.0  # seconds
    end: float | None = None  # seconds; None = until the end
    fade_in: float = 0.0
    fade_out: float = 0.0
    gain_db: float = 0.0
    normalize: bool = False  # EBU R128 loudness normalization


def _file_arg(path: Path) -> str:
    """Force ffmpeg to treat *path* as a plain local file.

    Without the `file:` prefix, a name like `concat:...` or `http:...` would be interpreted as an
    ffmpeg protocol instead of a file.
    """
    return "file:" + str(Path(path).resolve())


def ffmpeg_timeout(duration: float | None) -> float:
    """A generous time limit for one ffmpeg run over *duration* seconds of audio: two minutes
    plus real time (ffmpeg is usually 20-100x faster than real time, even with Normalize)."""
    if duration is None or not math.isfinite(duration) or duration < 0:
        duration = 3600.0
    return 120.0 + min(duration, 4 * 3600.0)


def _run(cmd: list[str], timeout: float, text: bool = True) -> subprocess.CompletedProcess:
    name = Path(cmd[0]).stem
    try:
        proc = procs.run(cmd, timeout=timeout, text=text)
    except subprocess.TimeoutExpired:
        raise AudioError(f"{name} took too long (over {int(timeout)} s) and was stopped.") from None
    except OSError as exc:
        raise AudioError(f"Couldn't start {name}: {exc}") from exc
    if proc.returncode != 0:
        err = proc.stderr if text else (proc.stderr or b"").decode("utf-8", "replace")
        tail = "\n".join((err or "").strip().splitlines()[-5:])
        raise AudioError(f"{name} failed: {tail}")
    return proc


def _ffmpeg(*args: str, duration: float | None = None) -> None:
    _run([find_tool("ffmpeg"), "-hide_banner", "-nostdin", "-y", *args], ffmpeg_timeout(duration))


def _probe(path: Path, *args: str) -> dict:
    cmd = [find_tool("ffprobe"), "-v", "error", *args, "-of", "json", _file_arg(path)]
    out = _run(cmd, PROBE_TIMEOUT).stdout
    try:
        data = json.loads(out)
    except ValueError as exc:
        raise AudioError(f"Couldn't read {Path(path).name}") from exc
    if not isinstance(data, dict):
        raise AudioError(f"Couldn't read {Path(path).name}")
    return data


def probe_duration(path: Path) -> float:
    try:
        duration = float(_probe(path, "-show_entries", "format=duration")["format"]["duration"])
    except (KeyError, TypeError, ValueError) as exc:
        raise AudioError(f"No duration found for {Path(path).name}") from exc
    if not math.isfinite(duration) or duration < 0:
        raise AudioError(f"No duration found for {Path(path).name}")
    return duration


@dataclass(frozen=True)
class StreamInfo:
    codec: str | None  # None: the file has no audio
    sample_rate: int | None
    channels: int | None
    duration: float | None


def _positive_int(value) -> int | None:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def stream_info(path: Path) -> StreamInfo:
    """The first audio stream's codec, sample rate and channels, and the file's duration."""
    data = _probe(
        path,
        "-select_streams", "a:0",
        "-show_entries", "stream=codec_name,sample_rate,channels:format=duration",
    )  # fmt: skip
    streams = data.get("streams") or []
    stream = streams[0] if isinstance(streams, list) and streams else {}
    stream = stream if isinstance(stream, dict) else {}
    fmt = data.get("format") if isinstance(data.get("format"), dict) else {}
    try:
        duration = float(fmt.get("duration"))
        duration = duration if math.isfinite(duration) and duration >= 0 else None
    except (TypeError, ValueError):
        duration = None
    codec = stream.get("codec_name")
    return StreamInfo(
        codec if isinstance(codec, str) else None,
        _positive_int(stream.get("sample_rate")),
        _positive_int(stream.get("channels")),
        duration,
    )


def audio_codec(path: Path) -> str | None:
    """Codec name of the first audio stream, or None if the file has no audio."""
    return stream_info(path).codec


def output_args(info: StreamInfo) -> list[str]:
    """Keep re-encoded audio phone-friendly: at most 48 kHz and stereo.

    Loudness normalization (loudnorm) works at 192 kHz internally and outputs that rate unless
    told otherwise, which some phones can't play (and makes files several times bigger).
    """
    rate = min(info.sample_rate or MAX_SAMPLE_RATE, MAX_SAMPLE_RATE)
    args = ["-ar", str(rate)]
    if info.channels is not None and info.channels > 2:
        args += ["-ac", "2"]
    return args


def _encoder_args(dst: Path) -> list[str]:
    try:
        return ENCODERS[dst.suffix.lower()]
    except KeyError:
        raise AudioError(
            f"Unsupported output format {dst.suffix!r}; use {sorted(ENCODERS)}"
        ) from None


def extract_audio(src: Path, dst: Path) -> Path:
    """Strip the audio track out of a video (or re-encode any audio file) into *dst*."""
    info = stream_info(src)
    if info.codec is None:
        raise AudioError(f"{Path(src).name} has no audio track.")
    dst.parent.mkdir(parents=True, exist_ok=True)
    _ffmpeg(
        "-i", _file_arg(src), "-vn", "-map", "0:a:0",
        *_encoder_args(dst), *output_args(info), _file_arg(dst),
        duration=info.duration,
    )  # fmt: skip
    return dst


def best_audio_suffix(src: Path) -> tuple[str, bool]:
    """Pick an output container for *src*'s audio: (suffix, can_copy_without_re_encoding)."""
    return _best_suffix(stream_info(src), src)


def _best_suffix(info: StreamInfo, src: Path) -> tuple[str, bool]:
    if info.codec is None:
        raise AudioError(f"{Path(src).name} has no audio track.")
    if info.codec in COPYABLE:
        return COPYABLE[info.codec], True
    return ".m4a", False


def extract_best(src: Path, dst_without_suffix: Path) -> Path:
    """Extract *src*'s audio, copying it untouched when the codec allows, else as AAC (.m4a)."""
    info = stream_info(src)
    suffix, copy = _best_suffix(info, src)
    dst = dst_without_suffix.with_name(dst_without_suffix.name + suffix)
    dst.parent.mkdir(parents=True, exist_ok=True)
    codec_args = ["-c:a", "copy"] if copy else [*_encoder_args(dst), *output_args(info)]
    _ffmpeg(
        "-i", _file_arg(src), "-vn", "-map", "0:a:0", *codec_args, _file_arg(dst),
        duration=info.duration,
    )  # fmt: skip
    return dst


def waveform_peaks(path: Path, buckets: int = 2000) -> tuple[list[float], float]:
    """Return (peaks, duration): `buckets` loudness peaks in 0..1 across the whole file.

    Audio is decoded to mono at a reduced sample rate (at most ~2 million samples, so about
    4 MB of memory even for an hour-long file).
    """
    duration = probe_duration(path)
    rate = int(max(200, min(8000, 2_000_000 / max(duration, 0.1))))
    cmd = [
        find_tool("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error",
        "-i", _file_arg(path), "-map", "0:a:0", "-ac", "1", "-ar", str(rate),
        "-f", "s16le", "pipe:1",
    ]  # fmt: skip
    try:
        proc = _run(cmd, ffmpeg_timeout(duration), text=False)
    except AudioError as exc:
        if "took too long" in str(exc):
            raise
        raise AudioError(f"Couldn't read the audio in {Path(path).name}") from exc
    data = proc.stdout or b""
    samples = array("h")
    samples.frombytes(data[: len(data) // 2 * 2])
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        return [], duration
    step = max(1, len(samples) // max(1, buckets))
    peaks = []
    for i in range(0, len(samples), step):
        chunk = samples[i : i + step]
        peaks.append(max(-min(chunk), max(chunk)) / 32768)
    return peaks, duration


def build_filters(spec: EditSpec, clip_duration: float) -> list[str]:
    filters = []
    if spec.gain_db:
        filters.append(f"volume={spec.gain_db}dB")
    if spec.normalize:
        filters.append("loudnorm=I=-14:TP=-1.5:LRA=11")
    if spec.fade_in > 0:
        filters.append(f"afade=t=in:st=0:d={spec.fade_in}")
    if spec.fade_out > 0:
        start = max(0.0, clip_duration - spec.fade_out)
        filters.append(f"afade=t=out:st={start:.3f}:d={spec.fade_out}")
    return filters


def export(src: Path, dst: Path, spec: EditSpec, max_length: float | None = None) -> Path:
    """Render *src* with *spec* applied into *dst* (format chosen from its extension).

    With *max_length*, at most that many seconds from the start of the selection are rendered
    (used for previews; the fade-out is left off when the end is cut).
    """
    info = stream_info(src)
    if info.codec is None:
        raise AudioError(f"{Path(src).name} has no audio track.")
    if info.duration is None:
        raise AudioError(f"No duration found for {Path(src).name}")
    end = min(spec.end, info.duration) if spec.end is not None else info.duration
    if end <= spec.start:
        raise AudioError("Edit end must be after start")
    if max_length is not None and end - spec.start > max_length:
        end = spec.start + max_length
        spec = replace(spec, fade_out=0.0)

    args = ["-ss", f"{spec.start:.3f}", "-to", f"{end:.3f}", "-i", _file_arg(src)]
    args += ["-vn", "-map", "0:a:0"]
    filters = build_filters(spec, end - spec.start)
    if filters:
        args += ["-af", ",".join(filters)]
    dst.parent.mkdir(parents=True, exist_ok=True)
    _ffmpeg(
        *args, *_encoder_args(dst), *output_args(info), _file_arg(dst),
        duration=end - spec.start,
    )  # fmt: skip
    return dst
