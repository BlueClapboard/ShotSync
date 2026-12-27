"""The level of the reference audio where it fills a range without source audio: one calculation shared by the
analysis (the overall baseline, measured once and saved), the export and the editor, so that what the editor
shows and plays is what is exported.

The source audio that clips (its loudest sample at 0 dBFS or over it, measured in the analysis in the same reading
as its loudness) is lowered as a whole, just enough for that sample to be at -1 dBFS (extraction.source_trim), and
everything is measured on it as it is then: the overall baseline, the ceiling, the local corrections.

The reference audio is measured as it is heard: brought to the channels of the source audio as the export and the
editor play it (heard_channels and spread: one channel for a source that is actually mono, two for one actually
stereo, otherwise its own ones), in floating point, so that nothing lowers it on the way (ffmpeg lowers a mix of
several channels brought to integers so that it cannot clip, a 5.1 to stereo about 7.7 dB; and the channels of a
5.1 added up in stereo can sound louder than they measure with their own channels, 3 dB in a 5.1 whose front
channels carry the same sound).

The level of each such range, in dB:
  overall baseline (the whole film: the reference audio as loud as the source audio, ITU-R BS.1770)
  + local correction (what the source audio and the reference audio measure up to 10 s before and after the range)
  - what goes over the ceiling (the reference audio no louder than the loudest of the source audio)
  + the level set in the editor
  - what would clip (its loudest sample never over -1 dBFS; never below its original level, unless that already
    goes over full scale)
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import numpy as np

from .. import state
from ..i18n import _t
from ..log import log
from ..utils import cache_errors, save_npz
from .extraction import audio_info, extract_audio, read_peak, source_trim, trim_of  # noqa: F401 (trim_of: also from here)
from .mixing import (
    CLIP_CEILING_DB,
    _integrated_difference,
    _k_weighting,
    _multichannel_loudness,
    _short_term,
)

SR = 16000  # the rate the loudness is measured at (analysis, export and editor: the same)
CONTEXT = 10.0  # s of source audio before and after a range that its local correction listens to
MIN_CONTEXT = 1.0  # s: a side with less source audio than this does not count


def heard_channels(mix) -> int:
    """How many channels the reference audio is brought to for a source audio of this mix (extraction.ChannelMix):
    one if it is actually mono, two if it is actually stereo, otherwise its own ones (as the export and the editor
    play it)."""
    return {"mono": 1, "stereo": 2}.get(mix.effective, mix.channels)


def spread(v: np.ndarray, mix) -> np.ndarray:
    """The reference audio brought to heard_channels (n, k) placed in the channels of the source audio: the same
    ones, or each in the channels with signal, one after another."""
    if v.shape[1] == mix.channels:
        return v
    out = np.zeros((len(v), mix.channels), v.dtype)
    for kk, c in enumerate(mix.active_channels):
        out[:, c] = v[:, kk % v.shape[1]]
    return out


def mix_dict(mix) -> dict:
    """The mix of the source audio as the analysis keeps it (for the editor)."""
    return {"channels": int(mix.channels), "active": [int(c) for c in mix.active_channels], "effective": mix.effective}


def mix_of(d):
    """The mix of the source audio kept by the analysis (mix_dict), or None."""
    from .extraction import ChannelMix

    if not d:
        return None
    return ChannelMix(int(d["channels"]), [int(c) for c in d["active"]], str(d["effective"]), "")


class Reader:
    """Pieces of the source audio (at a timeline offset, with the speed corrected, with its channels) and of the
    reference audio (as it is heard: brought to the channels of the source audio, see the module description), at
    the measuring rate, as float. Nothing is kept on disk. source_gain_db: the source audio lowered as a whole
    because it clips (trim_of). mix: the mix of the source audio (extraction.ChannelMix; None: found here)."""

    def __init__(self, source, source_track, reference, reference_track, speed: float = 1.0, keep_pitch: bool = False,
                 source_gain_db: float = 0.0, mix=None):  # fmt: skip
        from .extraction import analyse_mix

        self.source, self.source_track = source, int(source_track or 0)
        self.source_gain_db = float(source_gain_db or 0.0)
        self.reference, self.reference_track = reference, int(reference_track or 0)
        self.speed, self.keep_pitch = float(speed or 1.0), bool(keep_pitch)
        self.cs = audio_info(Path(source), self.source_track)[1]
        self.mix = mix if mix is not None else analyse_mix(Path(source), self.source_track)
        self.ct = heard_channels(self.mix)

    def _read(self, path, track, channels, begin, length, speed, keep_pitch, gain_db=0.0, to=None) -> np.ndarray:
        """to: the channels it is brought to (None: its own ones)."""
        n = int(round(length * SR))
        out = np.zeros((max(n, 0), channels), np.float32)
        if n <= 0:
            return out
        skip = 0
        if begin < 0:  # (before the start of the file: silence)
            skip, length, begin = int(round(-begin * speed * SR)), length + begin * speed, 0.0
            if length <= 0:
                return out
        try:
            raw = extract_audio(Path(path), track, SR, to, speed, "f32le", begin=begin,
                                chunk_duration=length / speed, keep_pitch=keep_pitch, gain_db=gain_db)  # fmt: skip
        except subprocess.CalledProcessError:
            return out
        x = np.frombuffer(raw, np.float32)
        x = x[: len(x) // channels * channels].reshape(-1, channels)[: n - skip]
        out[skip : skip + len(x)] = x
        return out

    def source_audio(self, t0: float, t1: float, A: float) -> np.ndarray:
        """The source audio that plays at [t0, t1) of the timeline with offset A."""
        return self._read(self.source, self.source_track, self.cs, (t0 - A) / self.speed, t1 - t0, self.speed, self.keep_pitch,
                          self.source_gain_db)  # fmt: skip

    def reference_audio(self, t0: float, t1: float) -> np.ndarray:
        """The reference audio of [t0, t1) as it is heard (in the channels of the source audio)."""
        return spread(self._read(self.reference, self.reference_track, self.ct, t0, t1 - t0, 1.0, False, to=self.ct),
                      self.mix)  # fmt: skip


FRAME = 0.4  # s: the loudness frames (BS.1770 blocks)
PROFILE_VERSION = 3  # (3: with the loudest sample of the track)


def _frames(raw: Path, channels: int, report=None) -> np.ndarray:
    """The loudness in 400 ms frames of audio at SR Hz, s16 with its channels, in a file. report: told how far
    it is (0-1)."""
    k = _k_weighting(SR)
    x = np.memmap(raw, np.int16, "r")
    x = x[: len(x) // channels * channels].reshape(-1, channels)
    step = int(round(60 / FRAME)) * int(round(FRAME * SR))  # (60 s: a whole number of frames)
    parts = []
    for i in range(0, len(x), step):
        parts.append(_multichannel_loudness(x[i : i + step] / 32768, SR, k))
        if report is not None:
            report(min(1.0, (i + step) / max(len(x), 1)))
    del x  # (the file is closed before it goes)
    return np.concatenate(parts) if parts else np.array([])


def save_profile(path, track: int, speed: float, raw: Path, channels: int, report=None, peak=None) -> np.ndarray:
    """Keeps the loudness of a whole track (see _profile) from its audio at SR Hz (s16, its channels), extracted
    in the same reading as the audio the analysis measures (audio.sync._extracted_audio), with its loudest
    sample (dBFS, extraction.read_peak; None: not measured)."""
    from ..video.reader import cache_write, track_suffix

    l = _frames(Path(raw), channels, report)
    try:
        save_npz(cache_write(Path(path), track_suffix(".loudness.npz", track)), l=l, track=int(track or 0), speed=float(speed), sr=SR,
                 version=PROFILE_VERSION, peak=np.nan if peak is None else float(peak))  # fmt: skip
    except OSError:
        pass
    return l


def _profile(path, track: int, speed: float, label: str, with_peak: bool = False):
    """The loudness of a whole audio track in 400 ms frames (LUFS, BS.1770, K-weighted, with its channels), on
    its timeline (the speed corrected). Normally measured in the same reading as the audio the analysis
    measures and kept in the reference's work folder; if it is not there (that audio came from an earlier
    analysis), the track is read now, once (from the copy made while reading the video, if there is one).
    with_peak: (loudness, its loudest sample in dBFS or None)."""
    from ..video.reader import cache_file_track

    path, track = Path(path), int(track or 0)
    cache = cache_file_track(path, ".loudness.npz", track)
    try:
        if cache.stat().st_mtime > path.stat().st_mtime:
            with np.load(cache) as d:
                if (int(d["track"]) == track and float(d["speed"]) == float(speed) and int(d["sr"]) == SR
                        and int(d["version"]) in ((PROFILE_VERSION,) if with_peak else (2, PROFILE_VERSION))):  # fmt: skip
                    pk = float(d["peak"]) if "peak" in d.files else np.nan  # (2: the same loudness, without it)
                    return (d["l"], pk if np.isfinite(pk) else None) if with_peak else d["l"]
    except cache_errors():
        pass
    r = read_profiles(path, track, speed, label)
    return (r[0], r[2]) if with_peak else r[0]


def read_profiles(path, track: int, speed: float, label: str) -> tuple:
    """Reads a whole audio track once (from the copy made while reading the video, if there is one) and keeps
    its loudness profile and its spectrum (audio/eq) in the reference's work folder: (loudness, spectrum, its loudest
    sample in dBFS or None)."""
    from . import eq
    from .extraction import extract_measure_and_loudness

    path, track = Path(path), int(track or 0)
    copy = state.run.audio_copies.get((str(path), track))
    src, idx, origin = (Path(copy), 0, None) if copy is not None and Path(copy).exists() else (path, track, None)
    if src != path:
        from .sync import _start_time

        origin = _start_time(path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True, dir=state.run.temp_dir) as tmp:  # (in the run's one)
        raw, spec, pk = Path(tmp) / "a.raw", Path(tmp) / "s.raw", Path(tmp) / "peak.txt"
        extract_measure_and_loudness(src, idx, 8000, speed, SR, raw, label, origin, spec_sr=eq.SR, spec_file=spec, peak_file=pk)
        peak = read_peak(pk)
        loud = save_profile(path, track, speed, raw, audio_info(src, idx)[1], peak=peak)
        return loud, eq.save_profile(path, track, speed, spec), peak


HEARD_VERSION = 1


def _heard_key(mix) -> np.ndarray:
    return np.array([mix.channels, heard_channels(mix)] + list(mix.active_channels), np.int64)


def load_heard(path, track: int, mix):
    """heard_profile kept in the reference's work folder for this mix, or None."""
    from ..video.reader import cache_file_track

    path, track = Path(path), int(track or 0)
    cache = cache_file_track(path, ".loudness_heard.npz", track)
    try:
        if cache.stat().st_mtime > path.stat().st_mtime:
            with np.load(cache) as d:
                if int(d["version"]) == HEARD_VERSION and np.array_equal(d["key"], _heard_key(mix)) and int(d["sr"]) == SR:
                    return d["l"]
    except cache_errors():
        pass
    return None


def save_heard(path, track: int, mix, raw) -> np.ndarray:
    """The loudness frames of the reference audio brought to heard_channels (raw: float32 at SR, interleaved),
    placed in the channels of the source audio of this mix, kept in the reference's work folder."""
    from ..video.reader import cache_write, track_suffix

    n = heard_channels(mix)
    k = _k_weighting(SR)
    x = np.memmap(raw, np.float32, "r")
    x = x[: len(x) // n * n].reshape(-1, n)
    step = int(round(60 / FRAME)) * int(round(FRAME * SR))  # (60 s: a whole number of frames)
    loud = np.concatenate([_multichannel_loudness(spread(np.asarray(x[i : i + step]), mix), SR, k)
                           for i in range(0, len(x), step)] or [np.array([])])  # fmt: skip
    del x  # (the file is closed before it goes)
    try:
        save_npz(cache_write(Path(path), track_suffix(".loudness_heard.npz", int(track or 0))), l=loud,
                 key=_heard_key(mix), sr=SR, version=HEARD_VERSION)  # fmt: skip
    except OSError:
        pass
    return loud


def heard_profile(path, track: int, mix, label: str) -> np.ndarray:
    """The loudness of the whole reference audio as it is heard (brought to the channels of the source audio of
    this mix: see the module description), in 400 ms frames on its timeline. Kept in the reference's work folder
    for this mix: measured in the same reading as the audio of the analysis (audio.sync._extracted_audio) or, if it
    is not there, the track is read once more (from the copy made while reading the video, if there is one), in
    floating point."""
    path, track = Path(path), int(track or 0)
    kept = load_heard(path, track, mix)
    if kept is not None:
        return kept
    copy = state.run.audio_copies.get((str(path), track))
    src, idx, origin = (Path(copy), 0, None) if copy is not None and Path(copy).exists() else (path, track, None)
    if src != path:
        from .sync import _start_time

        origin = _start_time(path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True, dir=state.run.temp_dir) as tmp:  # (in the run's one)
        raw = Path(tmp) / "heard.raw"
        extract_audio(src, idx, SR, heard_channels(mix), 1.0, "f32le", str(raw), progress_label=label,
                      time_origin=origin)  # fmt: skip
        return save_heard(path, track, mix, raw)


def spectrum_profile(path, track: int, speed: float, label: str):
    """The spectrum of a whole track kept by the analysis or, if it is not there (that audio came from an
    earlier analysis), read now (with its loudness, in the same reading). None if it cannot be read."""
    from . import eq

    s = eq.load_profile(path, track, speed)
    if s is not None:
        return s
    try:
        return read_profiles(path, track, speed, label)[1]
    except (subprocess.CalledProcessError, OSError) as e:
        log.info(_t("  the spectrum of the audio could not be measured ({0})").format(e))
        return None


def measure_baseline(segs: list, args, speed: float) -> dict | None:
    """The overall baseline, measured once in the analysis over all the material both audios share: the gain
    (dB) that makes the reference audio as loud as the source audio (integrated loudness, BS.1770; the reference
    audio as it is heard, heard_profile, with the mix of the source audio kept for the editor: source_mix) and the ceiling
    (LUFS short-term: the loudest moment of the source audio, compared with the loudest moment of each range), with
    the loudest sample of the source audio (source_peak_db) and how much it is lowered as a whole because it clips
    (source_trim_db, see extraction.source_trim): the gain and the ceiling are those of the source audio lowered. None if it cannot be
    measured. The two videos are read one after the other (at the same time, from the same disk, it is slower)."""
    common = sorted((g.start, g.end, g.A) for g in segs if g.A is not None and g.end > g.start)
    if not common:
        return None
    try:
        from .extraction import analyse_mix

        ls, peak = _profile(args.source, args.source_track, speed, _t("measuring the loudness of the source audio"), True)
        mix = analyse_mix(Path(args.source), int(args.source_track or 0))
        lt = heard_profile(args.reference, args.reference_track, mix, _t("measuring the loudness of the reference audio"))
    except (subprocess.CalledProcessError, OSError) as e:
        log.info(_t("  the loudness of the audio could not be measured ({0})").format(e))
        return None
    trim = source_trim(peak)
    ls = ls + trim  # (a gain moves the loudness by as much)
    l_src, l_ref, short = [], [], []
    for a, b, A in common:
        i = np.arange(int(np.ceil(a / FRAME)), int(b / FRAME))
        j = i - int(round(A / FRAME))
        ok = (i >= 0) & (i < len(lt)) & (j >= 0) & (j < len(ls))
        if ok.sum() == 0:
            continue
        l_src.append(ls[j[ok]])
        l_ref.append(lt[i[ok]])
        short.append(_short_term(l_src[-1]))
    empty = np.array([])
    g = _integrated_difference(np.concatenate(l_src) if l_src else empty, np.concatenate(l_ref) if l_ref else empty)
    st = np.concatenate(short) if short else empty
    st = st[st > -70]
    ceiling = float(st.max()) if len(st) >= 10 else None
    if g is None:
        return None
    return {"gain_db": round(float(np.clip(g, -30, 30)), 3), "ceiling": None if ceiling is None else round(ceiling, 3),
            "source_peak_db": None if peak is None else round(float(peak), 3), "source_trim_db": trim,
            "source_mix": mix_dict(mix)}  # fmt: skip


def range_level(reader: Reader, a: float, b: float, left, right, base: dict, user_db: float = 0.0,
                edge: bool = False, offset: float = 0.0) -> dict:  # fmt: skip
    """The level of the reference audio in the range [a, b) (s) without source audio. left / right: the source
    clip right before and right after it, (start, end, A, gain dB), or None. edge: the range at the start or the
    end of the film (logos, credits: its surroundings say nothing, only the overall baseline counts).
    Returns its parts in dB: overall, local, ceiling (what is taken off, <= 0), user, clip (what is taken off so
    that it does not clip, <= 0) and total."""
    k = _k_weighting(SR)
    overall = float(base["gain_db"])
    src, ref = [], []
    for clip, side in ((left, "left"), (right, "right")):
        if clip is None:
            continue
        s0, s1, A, g_db = clip
        c0, c1 = (max(s0, s1 - CONTEXT), s1) if side == "left" else (s0, min(s1, s0 + CONTEXT))
        if c1 - c0 < MIN_CONTEXT:
            continue
        src.append(_multichannel_loudness(reader.source_audio(c0, c1, A) * 10 ** (float(g_db or 0) / 20), SR, k))
        ref.append(_multichannel_loudness(reader.reference_audio(c0, c1), SR, k))
    local = 0.0
    if src and not edge:
        d = _integrated_difference(np.concatenate(src), np.concatenate(ref), minimum=8)
        if d is not None:
            local = float(d - overall)
    level = overall + local
    x = reader.reference_audio(a - offset, b - offset)  # (offset: a reference audio clip moved in the editor)
    cut = 0.0
    if base.get("ceiling") is not None:
        st = _short_term(_multichannel_loudness(x, SR, k))
        st = st[st > -70]
        if len(st):
            cut = min(0.0, float(base["ceiling"]) - (float(st.max()) + level))
    level += cut + float(user_db or 0)
    clip = 0.0
    peak = float(np.abs(x).max()) if x.size else 0.0
    if peak > 0:
        pk = 20 * np.log10(peak)
        most = CLIP_CEILING_DB - pk
        if pk <= 0:  # (never below its original level, unless that already goes over full scale: the channels of
            most = max(most, 0.0)  # a 5.1 added up in stereo can)
        clip = min(0.0, most - level)
    total = level + clip
    return {"overall": round(overall, 3), "local": round(local, 3), "ceiling": round(cut, 3),
            "user": round(float(user_db or 0), 3), "clip": round(clip, 3), "total": round(total, 3)}  # fmt: skip
