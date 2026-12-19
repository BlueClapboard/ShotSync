"""The polarity of the source audio against the reference audio: a source with its phase inverted (every sample
with the opposite sign) is common. Detected once in the analysis for the whole film; the source audio is then
inverted (exact: only the sign of each sample changes) for measuring and, as the option says, in what is heard:
the export, the preview, the editor and the waveform the editor shows.

Detection: windows spread over the film, each at the offset its picture gives; in each one the cross-correlation
(GCC-PHAT, as the audio sync measures) has its peak upwards (same polarity) or downwards (inverted). The windows
with a clear peak vote; the source is inverted if most of them say so.
"""

from __future__ import annotations

import numpy as np

CLEAR = 7.0  # the peak (in standard deviations of the correlation) that a window needs to vote
MARGIN = 1.3  # one side must be this much higher than the other
MIN_VOTES = 8
MAJORITY = 0.75
MOST_WINDOWS = 300


def window_vote(ref: np.ndarray, seg: np.ndarray, max_lag: int):
    """+1 (same polarity), -1 (inverted) or 0 (no clear peak) for one window."""
    if np.std(ref) < 1e-4 or np.std(seg) < 1e-4:
        return 0
    n = 1 << int(np.ceil(np.log2(len(ref) + len(seg))))
    R = np.fft.rfft(ref, n) * np.conj(np.fft.rfft(seg, n))
    cc = np.fft.irfft(R / (np.abs(R) ** 0.8 + 1e-9), n)
    g = cc[np.arange(-max_lag, max_lag + 1) % n]
    z = (g - np.median(g)) / (np.std(g) + 1e-12)
    up, down = float(z.max()), float(-z.min())
    if max(up, down) < CLEAR:
        return 0
    if up > down * MARGIN:
        return 1
    if down > up * MARGIN:
        return -1
    return 0


def detect(x_src: np.ndarray, x_ref: np.ndarray, windows, long: int, max_lag: int, sr: int) -> dict:
    """The polarity of the source audio: windows: (reference sample p, offset A in s). Returns {"sign": ±1,
    "inverted": votes, "same": votes}."""
    windows = list(windows)
    if len(windows) > MOST_WINDOWS:
        windows = [windows[int(i)] for i in np.linspace(0, len(windows) - 1, MOST_WINDOWS).round()]
    votes = {1: 0, -1: 0}
    for p, A in windows:
        q = p - int(round(A * sr))
        if q < 0 or q + long > len(x_src) or p + long > len(x_ref):
            continue
        v = window_vote(x_ref[p : p + long], x_src[q : q + long], max_lag)
        if v:
            votes[v] += 1
    n = votes[1] + votes[-1]
    sign = -1 if n >= MIN_VOTES and votes[-1] >= MAJORITY * n else 1
    return {"sign": sign, "inverted": votes[-1], "same": votes[1]}


def effective(option, detected) -> int:
    """The polarity applied to the source audio in what is heard: the option (normal, inverted) or, if it is
    automatic, the one the analysis detected (normal for an analysis from before it)."""
    if option == "inverted":
        return -1
    if option == "normal":
        return 1
    return -1 if detected is not None and int(detected) < 0 else 1
