"""Audio extraction with ffmpeg: speed correction, output codec arguments and channel layout detection."""

from __future__ import annotations

import math
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .. import state
from ..i18n import _t
from ..log import log
from ..utils import (
    duration,
    ffmpeg_with_progress,
    ffprobe,
    progress_bar,
)


def audio_info(path: Path, track: int):
    """(sample rate, channels, layout) of an audio track."""
    i = ffprobe(path, "stream=sample_rate,channels,channel_layout", f"a:{track}")
    return int(i["sample_rate"]), int(i["channels"]), i.get("channel_layout", "")


def _audio_filters(path: Path, track: int, sr: int, speed: float, fmt_name: str, keep_pitch: bool = False,
                   gain_db: float = 0.0):
    """ffmpeg filters that convert the audio to sr Hz with the speed corrected. Normally the pitch changes
    with the speed, like a tape played slower or faster (undoing a PAL speed-up gives back the original
    pitch, without processing the sound); keep_pitch=True only changes the duration and keeps the pitch the
    audio has (time stretching: rubberband if ffmpeg has it, otherwise atempo).

    The first filter keeps the audio on its timestamps (TIMING): where the track has no audio that can be
    decoded (it starts later than the video, a gap, damaged packets) ffmpeg would simply leave it out and
    everything after it would move earlier; with it, those parts are silence and every sound stays at its
    time (e.g. a DTS track whose first 11 s cannot be decoded: without it, the whole audio came 11 s early).

    gain_db: the source audio lowered as a whole because it clips (see source_trim), in floating point, before
    anything else."""
    filters = [TIMING] + ([f"volume={gain_db:.4f}dB"] if gain_db else [])
    if keep_pitch and abs(speed - 1) > 1e-6:
        tempo = 1 / speed
        filters.append(
            f"rubberband=tempo={tempo:.10f}:pitchq=quality" if _has_rubberband() else f"atempo={tempo:.10f}"
        )
        filters.append(f"aresample={sr}:resampler=soxr" if _has_soxr() else f"aresample={sr}")
        if fmt_name == "file" and state.run.bits == 16:
            filters.append(DITHER_16)
        return filters
    if abs(speed - 1) > 1e-6:
        sr_orig = audio_info(path, track)[0]
        # asetrate only accepts integer sample rates: 44100/1.04271 = 42293.7 would become 42293 and the audio
        # would drift by ~1 ms per minute. The nearest integer is used and the remaining fraction is corrected
        # with atempo (0.002 % at most: inaudible).
        N = int(round(sr_orig / speed))
        filters.append(f"asetrate={N}")
        rest = sr_orig / (N * speed)
    else:
        rest = 1.0
    filters.append(f"aresample={sr}:resampler=soxr" if _has_soxr() else f"aresample={sr}")
    if abs(rest - 1) > 1e-9:
        # after resampling: placed right after asetrate, atempo hangs in ffmpeg 6
        filters.append(f"atempo={rest:.10f}")
    if fmt_name == "file" and state.run.bits == 16:
        filters.append(DITHER_16)
    return filters


def extract_audio(
    path: Path,
    track: int,
    sr: int,
    channels: int,
    speed: float,
    fmt_name: str,
    dest=None,
    begin: float | None = None,
    chunk_duration: float | None = None,
    progress_label: str | None = None,
    keep_pitch: bool = False,
    time_origin: float | None = None,
    gain_db: float = 0.0,
    peak_file=None,
):
    """Audio of one track with the speed corrected (speed > 1 => stretch it, also lowering the pitch:
    exactly undoing the PAL speed-up; keep_pitch=True: keeping the pitch, see _audio_filters). channels=None:
    the original ones.

    time_origin: for a copy of the track taken out of its video (see video.reader), the start time of that
    video. A file holding only the audio starts where its first packet is, so the time before it (e.g. 11 s
    without audio at the start of the film) would be lost; with the original origin the audio keeps its
    place.

    gain_db: lowered as a whole (the source audio that clips: see source_trim). peak_file: its loudest sample
    is measured on the way, in floating point (see read_peak)."""
    return _extract_audio(
        path,
        track,
        sr,
        channels,
        speed,
        fmt_name,
        dest,
        begin,
        chunk_duration,
        progress_label,
        keep_pitch,
        time_origin,
        gain_db,
        peak_file,
    )


def _extract_audio(
    path: Path,
    track: int,
    sr: int,
    channels: int,
    speed: float,
    fmt_name,
    dest,
    begin: float,
    chunk_duration: float,
    progress_label: str,
    keep_pitch: bool = False,
    time_origin: float | None = None,
    gain_db: float = 0.0,
    peak_file=None,
):
    """Runs ffmpeg to extract an audio track with the speed corrected, to a file or (dest=None) to memory."""
    filters = _audio_filters(path, track, sr, speed, fmt_name, keep_pitch, gain_db)
    if peak_file is not None:  # (before the dither: still in floating point)
        k = filters.index(DITHER_16) if DITHER_16 in filters else len(filters)
        filters[k:k] = [peak_filter(peak_file)]
    cmd = ["ffmpeg", "-v", "error", "-y"]
    if time_origin is not None:  # the timestamps of the file as they are, measured from that origin
        cmd += ["-copyts"]
        filters = [f"asetpts=PTS-{time_origin:.6f}/TB"] + filters
    if begin is not None:
        cmd += ["-ss", f"{begin:.3f}", "-t", f"{chunk_duration:.3f}"]
    cmd += ["-i", str(path), "-map", f"0:a:{track}", "-vn", "-af", ",".join(filters)]
    if channels:
        cmd += ["-ac", str(channels)]
    if fmt_name == "file":
        cmd += output_codec_args(Path(dest)) + [dest]
    else:
        cmd += ["-f", fmt_name, dest or "-"]
    if progress_label:
        return ffmpeg_with_progress(cmd, progress_label, duration(path) * speed, capture=not dest)
    if dest:
        subprocess.run(cmd, check=True)
        return None
    return subprocess.run(cmd, capture_output=True, check=True).stdout


def extract_measure_and_loudness(path: Path, track: int, sr: int, speed: float, loud_sr: int, loud_file,
                                 progress_label: str | None = None, time_origin: float | None = None,
                                 report=None, spec_sr: int | None = None, spec_file=None,
                                 peak_file=None, heard_channels: int | None = None, heard_file=None) -> bytes:  # fmt: skip
    """In one reading of the file, the audios the analysis measures: mono at sr Hz (returned, f32, exactly as
    extract_audio(path, track, sr, 1, speed, "f32le")), with its own channels at loud_sr Hz the one its loudness
    is measured on (s16 to loud_file) and, if spec_file is given, mono at spec_sr Hz the one its spectrum is
    measured on (s16 to spec_file, audio/eq). If peak_file is given, the loudest sample of the track with its
    speed and pitch corrected, before it is resampled, in floating point (see read_peak). If heard_file is given,
    brought to heard_channels at loud_sr Hz in floating point (f32 to heard_file, exactly as extract_audio(path,
    track, loud_sr, heard_channels, speed, "f32le"): the reference audio as it is heard, audio/reference_level)."""
    filters = _audio_filters(path, track, sr, speed, "f32le")
    k = next((i for i, f in enumerate(filters) if f.startswith("aresample=") and f != TIMING), len(filters))
    before, after = filters[:k], filters[k:]  # (the resampling and what follows it: one per output)

    def at(rate):
        return [f.replace(f"aresample={sr}", f"aresample={rate}", 1) if f.startswith(f"aresample={sr}") else f for f in after]

    cmd = ["ffmpeg", "-v", "error", "-y"]
    if time_origin is not None:
        cmd += ["-copyts"]
        before = [f"asetpts=PTS-{time_origin:.6f}/TB"] + before
    if peak_file is not None:
        before = before + [peak_filter(peak_file)]
    outs = "[m][l]" + ("[s]" if spec_file is not None else "") + ("[h]" if heard_file is not None else "")
    graph = (f"[0:a:{track}]{','.join(before)},asplit={outs.count('[')}{outs};"
             f"[m]{','.join(after)}[mo];[l]{','.join(at(loud_sr))}[lo]")  # fmt: skip
    if spec_file is not None:
        graph += f";[s]{','.join(at(spec_sr))}[so]"
    if heard_file is not None:
        graph += f";[h]{','.join(at(loud_sr))}[ho]"
    cmd += ["-i", str(path), "-filter_complex", graph,
            "-map", "[mo]", "-ac", "1", "-f", "f32le", "-",
            "-map", "[lo]", "-f", "s16le", str(loud_file)]  # fmt: skip
    if spec_file is not None:
        cmd += ["-map", "[so]", "-ac", "1", "-f", "s16le", str(spec_file)]
    if heard_file is not None:
        cmd += ["-map", "[ho]", "-ac", str(int(heard_channels)), "-f", "f32le", str(heard_file)]
    if progress_label or report is not None:
        return ffmpeg_with_progress(cmd, progress_label or "", duration(path) * speed, capture=True, report=report)
    return subprocess.run(cmd, capture_output=True, check=True).stdout


DITHER_16 = "aresample=osf=s16:dither_method=triangular"  # dither when reducing to 16 bits


def _filter_path(path) -> str:
    """A file name inside a filter graph: escaped for the option parser and then for the graph parser (forward
    slashes also work on Windows and need no escaping)."""
    s = str(path).replace("\\", "/") if os.name == "nt" else str(path)
    s = re.sub(r"([\\':])", r"\\\1", s)
    return re.sub(r"([\\'\[\],;])", r"\\\1", s)


def peak_filter(peak_file) -> str:
    """Filters that measure the loudest sample of the audio passing through them (unchanged), in floating point
    (it also sees what goes over 0 dBFS), every 10 s, written to peak_file (see read_peak)."""
    return ("asetnsamples=n=480000:p=0,astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=Peak_level,"
            f"ametadata=mode=print:key=lavfi.astats.Overall.Peak_level:file={_filter_path(peak_file)}")  # fmt: skip


def read_peak(peak_file) -> float | None:
    """The loudest sample (dBFS, over 0 if it clips) written by peak_filter; None if it was not measured or it is
    all silence."""
    try:
        text = Path(peak_file).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    vals = []
    for line in text.splitlines():
        if "Peak_level=" in line:
            try:
                v = float(line.split("=", 1)[1])
            except ValueError:
                continue
            if math.isfinite(v):
                vals.append(v)
    return max(vals) if vals else None


TRIM_TARGET_DB = -1.0  # where the loudest sample of a source audio that clips is left


def source_trim(peak_db) -> float:
    """The source audio lowered as a whole (dB, <= 0): if its loudest sample reaches 0 dBFS (it clips), just
    enough for it to be at -1 dBFS; otherwise nothing, even if it is close to 0."""
    if peak_db is None or not math.isfinite(float(peak_db)) or float(peak_db) < 0:
        return 0.0
    return round(TRIM_TARGET_DB - float(peak_db), 3)


def trim_of(loudness) -> float:
    """How much the source audio is lowered as a whole because it clips (dB, <= 0), from the overall baseline the
    analysis measured (audio/reference_level; 0: it does not clip, or an analysis from before it was measured)."""
    try:
        return float((loudness or {}).get("source_trim_db") or 0.0)
    except (TypeError, ValueError, AttributeError):
        return 0.0
# the audio follows its timestamps from time 0: what cannot be decoded is silence, never left out (see
# _audio_filters)
TIMING = "aresample=async=1:first_pts=0"


def output_codec_args(path: Path, bits: int = None):
    """Codec arguments from the output file extension and the bit depth (by default, the master's). .wav:
    PCM (RF64 above 4 GB, e.g. a feature film in 5.1). .flac: lossless."""
    bits = bits or state.run.bits
    ext = path.suffix.lower()
    if ext == ".wav":
        return ["-c:a", f"pcm_s{bits}le", "-rf64", "auto"]
    if ext == ".flac":
        return ["-c:a", "flac", "-sample_fmt", "s16" if bits == 16 else "s32"]
    return []  # other extensions: whatever ffmpeg chooses by default


_SOXR = None


_RUBBERBAND = None


def _has_rubberband():
    """Whether the installed ffmpeg has the rubberband filter (time stretching keeping the pitch, better
    quality than atempo)."""
    global _RUBBERBAND
    if _RUBBERBAND is None:
        out = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
        _RUBBERBAND = any(line.split()[1:2] == ["rubberband"] for line in out.splitlines() if line.strip())
    return _RUBBERBAND


def _has_soxr():
    """Whether the installed ffmpeg has the soxr resampler."""
    global _SOXR
    if _SOXR is None:
        out = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "anullsrc",
                "-t",
                "0.01",
                "-af",
                "aresample=8000:resampler=soxr",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
        )
        _SOXR = out.returncode == 0
    return _SOXR


@dataclass
class ChannelMix:
    """Actual channel layout of an audio track."""

    channels: int  # channels of the track (container)
    active_channels: list  # indices of the channels with signal
    effective: str  # "mono", "stereo" or "multichannel"
    description: str


_MIXES = {}


def analyse_mix(path: Path, track: int, quiet: bool = False) -> ChannelMix:
    """Channel layout of a track (cached): which channels carry signal and the actual mix. quiet: without showing
    how far it is (in the background, while the picture is analysed)."""
    key = (str(path), track)
    if key not in _MIXES:
        _MIXES[key] = _analyse_mix(path, track, quiet)
    return _MIXES[key]


def _analyse_mix(path: Path, track: int, quiet: bool = False) -> ChannelMix:
    """Finds the ACTUAL mix of a track: a 2-channel track with identical L and R is mono; a 5.1 with only
    the centre channel is mono; with only L and R it is stereo..."""
    sr, channels, layout = audio_info(path, track)
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
    )
    dur = float(out.stdout.strip() or 60)
    chunks = []
    for k in range(10):  # 10 chunks of 15 s spread over the film
        if not quiet:
            progress_bar(_t("analysing the source audio channel layout"), k, 10)
        start = dur * (k + 0.5) / 10 - 7.5
        raw = extract_audio(path, track, 8000, None, 1.0, "f32le", begin=max(start, 0), chunk_duration=15)
        chunks.append(np.frombuffer(raw, np.float32).reshape(-1, channels))
    if not quiet:
        progress_bar(_t("analysing the source audio channel layout"), 1, 1)
        log.info("")
    x = np.concatenate(chunks)
    rms = np.sqrt((x.astype(np.float64) ** 2).mean(axis=0))
    active_channels = [c for c in range(channels) if rms[c] > rms.max() * 10 ** (-50 / 20)]  # > -50 dB
    name_ = layout or _t("{0} channels").format(channels)
    if len(active_channels) == 1:
        return ChannelMix(
            channels,
            active_channels,
            "mono",
            _t("{0} (actual mono: only one channel has signal)").format(name_),
        )
    if len(active_channels) == 2:
        a, b = x[:, active_channels[0]], x[:, active_channels[1]]
        corr = float(np.corrcoef(a, b)[0, 1])
        if corr > 0.995 and 0.9 < rms[active_channels[0]] / rms[active_channels[1]] < 1.1:
            return ChannelMix(
                channels, active_channels, "mono", _t("{0} (actual mono: identical channels)").format(name_)
            )
        return ChannelMix(channels, active_channels, "stereo", _t("{0} (actual stereo)").format(name_))
    return ChannelMix(
        channels,
        active_channels,
        "multichannel",
        _t("{0} ({1} channels with signal)").format(name_, len(active_channels)),
    )
