"""The equalization of the reference audio where it fills a range without source audio (like iZotope RX's EQ
Match): one calculation shared by the analysis (the overall baseline, measured once and saved), the export,
the preview and the editor, so that what is heard while editing is what is exported.

The spectrum of an audio is its level in bands of 1/12 octave from 20 Hz to 20 kHz. The curve of a range, in
dB per band:
  automatic: the source audio against the reference audio over all the material both share (the overall
    baseline), corrected by the source audio up to 10 s before and after the range (at most ±4 dB per band)
  learnt in the editor: the spectrum of a fragment the user chose against the one of the range, by an amount
smoothed (1/3 octave), at most ±12 dB and as loud as without it (K-weighted), so the level of the range stays
the one of audio/reference_level.

The source audio is measured as the analysis reads it: its speed corrected changing the pitch. With the pitch
correction on it sounds at its original pitch, so its spectrum is moved by the speed before comparing it (an
instant calculation: nothing is read again when the pitch correction is changed).
"""

from __future__ import annotations

import math
import subprocess
from pathlib import Path

import numpy as np

from ..utils import cache_errors, save_npz

SR = 44100  # the rate the spectrum is measured at (up to 22 kHz)
FRAME = 1.0  # s: the spectrum of each second of the track
NFFT = 16384
K0, K1 = -68, 52  # the bands: 1000 Hz · 2^(k/12), 20 Hz to 20 kHz
BANDS = 1000.0 * 2.0 ** (np.arange(K0, K1 + 1) / 12)
LIMIT = 12.0  # dB: the most a band is raised or lowered
LOCAL_MAX = 4.0  # dB: the most the surroundings of a range move the overall baseline in a band
CONTEXT = 10.0  # s of source audio before and after a range that its local correction listens to
SILENT = -70.0  # dB: a second quieter than this (its loudest band) does not count
WEAK = 60.0  # dB: a band this far under the loudest one of a spectrum is not reliable (it is left as it is)
DELAY = 0.1  # s: half the length of the filter (resolution ~10 Hz: enough for 20 Hz in 1/3 octave)
PROFILE_VERSION = 1


# --- measuring


def _band_matrix(n_fft: int, sr: int) -> np.ndarray:
    """Weights that take the power of each FFT bin into the bands (each band the mean of its bins; one too
    narrow for any bin takes the nearest)."""
    f = np.fft.rfftfreq(n_fft, 1 / sr)
    lo, hi = BANDS * 2 ** (-1 / 24), BANDS * 2 ** (1 / 24)
    W = np.zeros((len(BANDS), len(f)), np.float32)
    for k in range(len(BANDS)):
        m = (f >= lo[k]) & (f < hi[k])
        if not m.any():
            m = np.zeros(len(f), bool)
            m[int(np.argmin(np.abs(f - BANDS[k])))] = True
        W[k, m] = 1.0 / m.sum()
    return W


_W = {}


def spectrum_frames(x: np.ndarray, sr: int = SR, report=None) -> np.ndarray:
    """The spectrum (dB per band) of each FRAME s of a mono audio (float, [-1, 1])."""
    if (sr, NFFT) not in _W:
        _W[(sr, NFFT)] = _band_matrix(NFFT, sr)
    W = _W[(sr, NFFT)]
    step, hop = int(round(FRAME * sr)), NFFT // 2
    win = np.hanning(NFFT).astype(np.float32)
    norm = float((win**2).sum())
    n = len(x) // step
    out = np.full((n, len(BANDS)), -120.0, np.float32)
    for i in range(n):
        seg = np.asarray(x[i * step : (i + 1) * step], np.float32)
        if len(seg) < NFFT:
            seg = np.pad(seg, (0, NFFT - len(seg)))
        starts = range(0, len(seg) - NFFT + 1, hop)
        frames = np.stack([seg[s : s + NFFT] for s in starts]) * win
        p = (np.abs(np.fft.rfft(frames, axis=1)) ** 2).mean(axis=0) / norm
        out[i] = 10 * np.log10(W @ p + 1e-12)
        if report is not None and i % 60 == 0:
            report(i / max(n, 1))
    return out


def save_profile(path, track: int, speed: float, raw: Path, report=None) -> np.ndarray:
    """Keeps the spectrum of a whole track (mono at SR Hz, s16, in a file: extracted in the same reading as the
    audio the analysis measures) in the work folder of its video."""
    from ..video.reader import cache_write, track_suffix

    x = np.memmap(Path(raw), np.int16, "r")
    s = spectrum_frames(_Scaled(x), SR, report)
    del x
    try:
        save_npz(cache_write(Path(path), track_suffix(".spectrum.npz", track)), s=s.astype(np.float16),
                 track=int(track or 0), speed=float(speed), sr=SR, version=PROFILE_VERSION)  # fmt: skip
    except OSError:
        pass
    return s


class _Scaled:
    """An s16 memory-mapped file read as float in [-1, 1], a piece at a time (not all of it in memory)."""

    def __init__(self, x):
        self.x = x

    def __len__(self):
        return len(self.x)

    def __getitem__(self, s):
        return np.asarray(self.x[s], np.float32) / 32768


_PROFILES = {}


def load_profile(path, track: int, speed: float, reference=None):
    """The spectrum of a whole track kept by the analysis (frames × bands, dB) or None. reference: the reference video,
    whose work folder keeps it (needed outside the analysis: the editor, the preview)."""
    from ..video.reader import cache_file_track

    try:
        cache = cache_file_track(Path(path), ".spectrum.npz", int(track or 0), Path(reference) if reference else None)
        key = (str(cache), cache.stat().st_mtime, float(speed))
        if key not in _PROFILES:
            if cache.stat().st_mtime <= Path(path).stat().st_mtime:
                return None
            with np.load(cache) as d:
                ok = (int(d["track"]) == int(track or 0) and abs(float(d["speed"]) - float(speed)) < 1e-9
                      and int(d["sr"]) == SR and int(d["version"]) == PROFILE_VERSION)  # fmt: skip
                _PROFILES[key] = d["s"].astype(np.float32) if ok else None
        return _PROFILES[key]
    except cache_errors():
        return None


def measure_piece(path, track: int, begin: float, length: float, speed: float = 1.0, keep_pitch: bool = False):
    """The mean spectrum of a piece of an audio track as it is heard (speed and pitch as in the export), read
    now. None if it is silent or cannot be read."""
    from .extraction import extract_audio

    if length <= 0.05:
        return None
    try:
        raw = extract_audio(Path(path), int(track or 0), SR, 1, speed, "f32le", begin=max(begin, 0.0),
                            chunk_duration=length / speed, keep_pitch=keep_pitch)  # fmt: skip
    except (subprocess.CalledProcessError, OSError):
        return None
    x = np.frombuffer(raw, np.float32)
    if len(x) < NFFT // 4:
        return None
    step = int(SR * FRAME)
    if len(x) < step:
        x = np.pad(x, (0, step - len(x)))
    return mean_spectrum(spectrum_frames(x))


def measure_range(path, track: int, begin: float, length: float, speed: float = 1.0, keep_pitch: bool = False,
                  most: float = 120.0, piece: float = 10.0):
    """The mean spectrum of a stretch of an audio track as it is heard, read now. begin: where it starts in the
    file (s); length: how long it plays (s, the speed corrected). All of it up to `most` s; a longer one, by
    pieces of `piece` s spread over it. None if it is silent or cannot be read."""
    if length <= most:
        return measure_piece(path, track, begin, length, speed, keep_pitch)
    n = int(most // piece)
    starts = [begin + (length - piece) / speed * k / (n - 1) for k in range(n)]
    spectra = [measure_piece(path, track, b, piece, speed, keep_pitch) for b in starts]
    spectra = [x for x in spectra if x is not None]
    if not spectra:
        return None
    return 10 * np.log10((10 ** (np.array(spectra) / 10)).mean(axis=0))


def mean_spectrum(frames: np.ndarray):
    """The mean (by power) of the seconds that are not silent; None if there are none."""
    if frames is None or not len(frames):
        return None
    ok = frames.max(axis=1) > SILENT
    if not ok.any():
        return None
    return 10 * np.log10((10 ** (frames[ok].astype(np.float64) / 10)).mean(axis=0))


# --- the curve


def heard(src: np.ndarray, speed: float, keep_pitch: bool) -> np.ndarray:
    """The spectrum of the source audio as it sounds: measured changing the pitch with the speed; with the pitch
    correction on, at its original pitch (moved by the speed)."""
    if not keep_pitch or abs(float(speed) - 1) < 1e-6:
        return np.asarray(src, np.float64)
    k = np.arange(len(src), dtype=np.float64)
    return np.interp(k - 12 * math.log2(float(speed)), k, np.asarray(src, np.float64))


SMOOTHING = 5  # bands of the moving mean that smooths a curve: 5 = 1/3 octave (see SMOOTHINGS)
SMOOTHINGS = ((1, "none"), (3, "1/6 oct"), (5, "1/3 oct"), (7, "1/2 oct"), (13, "1 oct"))


def _smooth(c: np.ndarray, width: int = SMOOTHING) -> np.ndarray:
    """A moving mean of `width` bands (odd), twice: no steps. 5 bands: 1/3 octave."""
    width = max(1, int(width) | 1)
    if width == 1:
        return c
    h = width // 2
    for _ in range(2):
        p = np.pad(c, h, mode="edge")
        c = np.convolve(p, np.ones(width) / width, mode="valid")
    return c


def _k_weight() -> np.ndarray:
    """The K-weighting (BS.1770) of each band, as power."""
    from scipy.signal import freqz

    from .mixing import _k_weighting

    out = np.ones(len(BANDS))
    for b, a in _k_weighting(48000):
        _w, h = freqz(b, a, worN=BANDS, fs=48000)
        out *= np.abs(h) ** 2
    return out


_KW = None


def curve(want, have, amount: float = 1.0, smoothing: int = SMOOTHING):
    """The curve (dB per band) that makes a spectrum have sound like want: smoothed (smoothing: bands, see
    SMOOTHINGS), at most ±LIMIT and as loud as without it. None if either is missing."""
    global _KW
    if want is None or have is None:
        return None
    want, have = np.asarray(want, np.float64), np.asarray(have, np.float64)
    c = want - have
    weak = (want < want.max() - WEAK) | (have < have.max() - WEAK)
    c[weak] = 0.0
    c = np.clip(_smooth(c, smoothing), -LIMIT, LIMIT) * float(amount)
    return _loudness_neutral(c, have)


def _loudness_neutral(c: np.ndarray, have: np.ndarray) -> np.ndarray:
    global _KW
    if _KW is None:
        _KW = _k_weight()
    w = 10 ** (have / 10) * _KW
    if w.sum() > 0:
        c = c - 10 * np.log10((w * 10 ** (c / 10)).sum() / w.sum())
    return np.round(np.clip(c, -LIMIT, LIMIT), 2)


def baseline(segs, src_frames, ref_frames) -> dict | None:
    """The overall baseline: the mean spectrum of the source audio (as measured) and of the reference audio over
    all the material both share, from their profiles. segs: (start, end, A) on the reference's timeline."""
    if src_frames is None or ref_frames is None:
        return None
    s, d = _shared(segs, src_frames, ref_frames)
    if s is None:
        return None
    return {"source": np.round(s, 2).tolist(), "reference": np.round(d, 2).tolist(), "version": PROFILE_VERSION}


def _shared(segs, src_frames, ref_frames, minimum: int = 3):
    """The mean spectra of the seconds where both audios play the same thing (neither silent)."""
    S, D = [], []
    for a, b, A in segs:
        i = np.arange(int(math.ceil(a / FRAME)), int(b / FRAME))
        j = i - int(round(A / FRAME))
        ok = (i >= 0) & (i < len(ref_frames)) & (j >= 0) & (j < len(src_frames))
        if ok.any():
            S.append(src_frames[j[ok]])
            D.append(ref_frames[i[ok]])
    if not S:
        return None, None
    S, D = np.concatenate(S), np.concatenate(D)
    ok = (S.max(axis=1) > SILENT) & (D.max(axis=1) > SILENT)
    if ok.sum() < minimum:
        return None, None
    p = lambda x: 10 * np.log10((10 ** (x[ok].astype(np.float64) / 10)).mean(axis=0))  # noqa: E731
    return p(S), p(D)


def range_curve(a: float, b: float, left, right, edge: bool, base: dict | None, profiles, speed: float,
                keep_pitch: bool, manual: dict | None = None, auto: bool = True):  # fmt: skip
    """The curve of the reference audio in the range [a, b) (s) without source audio, or None (no equalization).
    left / right: the source clip right before and right after it, (start, end, A), or None. edge: at the start
    or the end of the film (logos, credits: only the overall baseline). profiles: (source frames, reference
    frames) kept by the analysis, or None. manual: what was set in the editor (EQ Match) for this range
    ({"off": True}; {"curve": [...], "amount": 0-1}: a learnt one; {"amount": 0-1}: the automatic one, by that
    amount)."""
    scale = 1.0
    if manual:
        if manual.get("off"):
            return None
        if manual.get("curve") is not None:
            c = np.asarray(manual["curve"], np.float64) * float(manual.get("amount", 1.0))
            return np.round(np.clip(c, -LIMIT, LIMIT), 2)
        scale = float(manual.get("amount", 1.0))
        auto = True  # (the automatic one chosen in EQ Match: even with the option off)
    if not auto or not base or len(base.get("source") or []) != len(BANDS):
        return None
    src = heard(np.asarray(base["source"]), speed, keep_pitch)
    ref = np.asarray(base["reference"], np.float64)
    c = curve(src, ref)
    if profiles is None or edge or c is None:
        return c if c is None or scale == 1.0 else np.round(c * scale, 2)
    sf, df = profiles
    near = []
    for clip, side in ((left, "left"), (right, "right")):
        if clip is None:
            continue
        s0, s1, A = clip[:3]
        c0, c1 = (max(s0, s1 - CONTEXT), s1) if side == "left" else (s0, min(s1, s0 + CONTEXT))
        if c1 - c0 >= 1.0:
            near.append((c0, c1, A))
    s, d = _shared(near, sf, df)
    if s is not None:
        local = curve(heard(s, speed, keep_pitch), d)
        c = _loudness_neutral(c + np.clip(local - c, -LOCAL_MAX, LOCAL_MAX), ref)
    return c if scale == 1.0 else np.round(c * scale, 2)


# --- applying it (the same filter in the export, the preview and the editor)


# the filter takes the curve every 1/6 octave (61 points: the curve is smoothed by 1/3 octave, nothing is lost;
# ffmpeg's firequalizer refuses more than about 100 entries in some builds)
POINTS = slice(None, None, 2)


def _gains_at(c, f: np.ndarray) -> np.ndarray:
    """The curve at the frequencies f: linear in frequency between its points, flat outside them (as ffmpeg's
    firequalizer interpolates its entries)."""
    return np.interp(f, BANDS[POINTS], np.asarray(c, np.float64)[POINTS])


def kernel(c, sr: int) -> np.ndarray:
    """The filter of a curve at sr Hz: zero phase (centred), 2·DELAY s long, Hann window (as firequalizer
    with zero_phase)."""
    half = int(round(DELAY * sr))
    n = 1
    while n < 4 * half:
        n *= 2
    f = np.fft.rfftfreq(n, 1 / sr)
    h = np.fft.irfft(10 ** (_gains_at(c, f) / 20), n)
    h = np.concatenate([h[-half:], h[: half + 1]])
    return h * np.hanning(2 * half + 3)[1:-1]


def apply(read, t0: int, t1: int, c, sr: int) -> np.ndarray:
    """Audio [t0, t1) (samples) through the curve c. read(a, b): the audio [a, b) (samples, channels last; out
    of the file: silence), read here with the filter's length on both sides so that any piece gives the same
    samples as the whole range."""
    from scipy.signal import oaconvolve

    h = kernel(c, sr)
    m = len(h) // 2
    x = read(t0 - m, t1 + m)
    return oaconvolve(x, h[:, None], mode="valid", axes=0)


def ffmpeg_filter(c, sr: int | None = None) -> str:
    """The same filter as an ffmpeg filter (the preview and the editor)."""
    entries = ";".join(f"entry({f:.2f},{g:.2f})" for f, g in zip(BANDS[POINTS], np.asarray(c)[POINTS]))
    return f"firequalizer=gain_entry='{entries}':delay={DELAY}:zero_phase=1:wfunc=hann:accuracy=2"
