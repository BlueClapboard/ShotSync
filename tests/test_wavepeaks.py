"""The editor's waveform at the real level of the audio (audio/wavepeaks): the channels are not added up."""

import subprocess

import numpy as np
import pytest

from shotsync.audio import wavepeaks


def _reader(data: bytes, piece: int):
    """read(n) that gives back at most `piece` bytes each time (as a pipe can)."""
    pos = [0]

    def read(n):
        k = min(n, piece)
        out = data[pos[0] : pos[0] + k]
        pos[0] += len(out)
        return out

    return read


def test_the_level_is_that_of_the_loudest_channel_not_the_sum():
    sr, ch = 16000, 6
    t = np.arange(sr) / sr
    s = 0.9 * np.sin(2 * np.pi * 220 * t)
    x = np.zeros((sr, ch))
    x[:, 0] = x[:, 1] = x[:, 2] = s  # (front left, right and centre the same: added up they would go over 1)
    x[: sr // 2, 4] = -0.95  # (a surround that goes lower in the first half)
    raw = np.round(x * 32767).astype(np.int16).tobytes()
    mm = wavepeaks.peaks(_reader(raw, 12345), ch, sr)  # (in pieces that do not end on a point)
    assert mm.shape == (100, 2)
    lo, hi = mm[:, 0] / 127, mm[:, 1] / 127
    assert abs(hi.max() - 0.9) < 0.02 and hi.max() < 1.0  # (the real level, not clipped)
    assert np.allclose(lo[:50], -0.95, atol=0.01)  # (the lowest of all the channels)
    assert abs(lo[50:].min() + 0.9) < 0.02


def test_made_from_the_original_with_the_same_level(tmp_path):
    try:
        subprocess.run(["ffmpeg", "-version"], capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("needs ffmpeg")
    f = tmp_path / "a.wav"
    # 2 s of stereo: left at half scale, right silent
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:r=48000:d=2", "-af",
                    "volume=0.5,pan=stereo|c0=c0|c1=0*c0", "-c:a", "pcm_s16le", str(f)], check=True)  # fmt: skip
    mm = wavepeaks.from_original(f, 0, 1.0)
    assert mm is not None and abs(len(mm) - 200) <= 1
    peak = mm[10:-10, 1].max() / 127
    # (ffmpeg's sine is at 1/8 of full scale, here at half of it: the left channel as it is, 0.0625; mixed with the
    # silent one it would be 0.044)
    assert abs(peak - 0.0625) < 0.006
    assert wavepeaks.load(tmp_path / "missing.npz", f, 1.0) is None
