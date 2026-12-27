"""The waveform the editor draws from afar, at the real level of the audio: for every 10 ms, the lowest and the
highest sample of the track with all its channels (those of the channel that has the most signal there, not a mix
of them). The mix the sync is measured on (audio.sync) adds the channels up, so it was drawn larger than the audio
is (a 5.1 up to about 3.4 times, a stereo up to 1.4 times) and looked clipped where the audio does not clip; this
one reaches the edge of the clip only where a channel reaches full scale.

It is made from the audio the analysis already reads with its own channels to measure the loudness (16 kHz, the
same reading: audio.sync._extracted_audio) or, for an analysis made before, by the editor from the original once
(the same filters, so the same timeline). Kept in the reference's work folder."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

# the rate it is read at: that of the loudness (the same reading in the analysis)
from .reference_level import SR

RATE = 100  # points per second (one every 10 ms)
KIND = 2  # what the kept file holds (before: the mix the sync is measured on)
SUFFIX = ".wave.npz"


def peaks(read, channels: int, sr: int = SR) -> np.ndarray:
    """(n, 2) int8, full scale = ±127: the lowest and the highest sample of all the channels in every 1/RATE s of
    16-bit audio with its channels interleaved, read in pieces by read(number of bytes) (b"": the end)."""
    per = max(1, sr // RATE)
    step = per * channels * 2  # bytes of one point
    out, rest = [], b""
    while True:
        data = read(step * 1000)  # (10 s at a time)
        if not data:
            break
        data = rest + data
        k = len(data) // step * step
        rest = data[k:]
        if k:
            x = np.frombuffer(data[:k], np.int16).reshape(-1, per * channels)
            out.append(np.stack([x.min(axis=1), x.max(axis=1)], axis=1))
    if not out:
        return np.zeros((0, 2), np.int8)
    mm = np.concatenate(out).astype(np.float32) * (127 / 32767)
    return np.clip(np.round(mm), -127, 127).astype(np.int8)


def from_file(raw, channels: int, sr: int = SR) -> np.ndarray:
    """peaks() of a file of 16-bit audio with its channels (the one the analysis measures the loudness on)."""
    with open(raw, "rb") as f:
        return peaks(f.read, channels, sr)


def from_original(path: Path, track: int, speed: float) -> np.ndarray | None:
    """peaks() of the track of a video, read from the original with the filters of the audio of the analysis (its
    speed corrected, on its timestamps: audio.extraction), or None if it cannot be read."""
    from .extraction import _audio_filters, audio_info

    channels = audio_info(Path(path), track)[1]
    cmd = ["ffmpeg", "-v", "error", "-i", str(path), "-map", f"0:a:{track}", "-vn",
           "-af", ",".join(_audio_filters(Path(path), track, SR, speed, "s16le")), "-f", "s16le", "-"]  # fmt: skip
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        mm = peaks(p.stdout.read, channels, SR)
    finally:
        p.stdout.close()
        code = p.wait()
    return mm if code == 0 and len(mm) else None


def save(path: Path, track: int, speed: float, mm: np.ndarray, reference: Path | None = None) -> None:
    """Keeps the waveform of a track in the reference's work folder."""
    from ..utils import save_npz
    from ..video.reader import cache_write, track_suffix

    save_npz(cache_write(Path(path), track_suffix(SUFFIX, track), reference), mm=mm, speed=speed, track=track,
             kind=KIND)  # fmt: skip


def load(kept: Path, video: Path, speed: float) -> np.ndarray | None:
    """The kept waveform, if it is this kind, of the audio at this speed and newer than the video (otherwise
    None: it is made again)."""
    try:
        if kept.stat().st_mtime <= Path(video).stat().st_mtime:
            return None
        with np.load(kept) as d:
            if int(d["kind"]) == KIND and float(d["speed"]) == float(speed):
                return d["mm"]
    except (OSError, ValueError, KeyError):
        pass
    return None
