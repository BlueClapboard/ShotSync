"""The level of the target audio where it fills a range without source audio: one calculation shared by the
analysis (the overall reference, measured once and saved), the export and the editor, so that what the editor
shows and plays is what is exported.

The level of each such range, in dB:
  overall reference (the whole film: the target audio as loud as the source audio, ITU-R BS.1770)
  + local correction (the source audio up to 10 s before and after the range, at most ±3 dB)
  - what goes over the ceiling (the target audio no louder than the loudest of the source audio)
  + the level set in the editor
  - what would clip (its loudest sample never over -1 dBFS; never below its original level)
"""

from __future__ import annotations

import subprocess
import tempfile
import threading
from pathlib import Path

import numpy as np

from .. import state
from ..i18n import _t
from ..log import log
from ..utils import progress_bar
from .extraction import audio_info, extract_audio
from .mixing import (
    CLIP_CEILING_DB,
    _integrated_difference,
    _k_weighting,
    _multichannel_loudness,
    _short_term,
)

SR = 16000  # the rate the loudness is measured at (analysis, export and editor: the same)
CONTEXT = 10.0  # s of source audio before and after a range that its local correction listens to
LOCAL_MAX = 3.0  # dB: the most the local correction moves the overall reference
MIN_CONTEXT = 1.0  # s: a side with less source audio than this does not count


class Reader:
    """Pieces of the source audio (at a timeline offset, with the speed corrected) and of the target audio,
    at the measuring rate, with their own channels, as float in [-1, 1]. Nothing is kept on disk."""

    def __init__(self, source, source_track, target, target_track, speed: float = 1.0, keep_pitch: bool = False):
        self.source, self.source_track = source, int(source_track or 0)
        self.target, self.target_track = target, int(target_track or 0)
        self.speed, self.keep_pitch = float(speed or 1.0), bool(keep_pitch)
        self.cs = audio_info(Path(source), self.source_track)[1]
        self.ct = audio_info(Path(target), self.target_track)[1]

    def _read(self, path, track, channels, begin, length, speed, keep_pitch) -> np.ndarray:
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
            raw = extract_audio(Path(path), track, SR, None, speed, "f32le", begin=begin,
                                chunk_duration=length / speed, keep_pitch=keep_pitch)  # fmt: skip
        except subprocess.CalledProcessError:
            return out
        x = np.frombuffer(raw, np.float32)
        x = x[: len(x) // channels * channels].reshape(-1, channels)[: n - skip]
        out[skip : skip + len(x)] = x
        return out

    def source_audio(self, t0: float, t1: float, A: float) -> np.ndarray:
        """The source audio that plays at [t0, t1) of the timeline with offset A."""
        return self._read(self.source, self.source_track, self.cs, (t0 - A) / self.speed, t1 - t0, self.speed, self.keep_pitch)

    def target_audio(self, t0: float, t1: float) -> np.ndarray:
        return self._read(self.target, self.target_track, self.ct, t0, t1 - t0, 1.0, False)


def measure_reference(segs: list, args, speed: float) -> dict | None:
    """The overall reference, measured once in the analysis over all the material both audios share: the gain
    (dB) that makes the target audio as loud as the source audio (integrated loudness, BS.1770) and the ceiling
    (LUFS short-term: the loudest part of the source audio, 95th percentile). None if it cannot be measured."""
    common = sorted((g.start, g.end, g.A) for g in segs if g.A is not None and g.end > g.start)
    if not common:
        return None
    k = _k_weighting(SR)
    cs = audio_info(Path(args.source), args.source_track)[1]
    ct = audio_info(Path(args.target), args.target_track)[1]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        f_s, f_t = Path(tmp) / "s.raw", Path(tmp) / "t.raw"

        failed = []

        def extract(path, track, spd, out, keep_pitch=False):
            try:
                _extract(path, track, spd, out, keep_pitch)
            except (subprocess.CalledProcessError, OSError) as e:
                failed.append(e)

        def _extract(path, track, spd, out, keep_pitch):
            # from the copy of the track made while reading the video, if there is one (a small file instead of
            # the whole video, with exactly the same audio, measured from the start of the video)
            copy = state.run.audio_copies.get((str(path), track))
            if copy is not None and Path(copy).exists():
                from .sync import _start_time

                extract_audio(Path(copy), 0, SR, None, spd, "s16le", str(out), keep_pitch=keep_pitch,
                              time_origin=_start_time(path))  # fmt: skip
            else:
                extract_audio(Path(path), track, SR, None, spd, "s16le", str(out), keep_pitch=keep_pitch)

        # both at the same time (each one mostly waits for its file)
        progress_bar(_t("measuring the loudness of the source and target audio"), 0, 1)
        jobs = [threading.Thread(target=extract, args=(args.source, args.source_track, speed, f_s,
                                                       getattr(args, "pitch", "keep") == "keep")),
                threading.Thread(target=extract, args=(args.target, args.target_track, 1.0, f_t))]  # fmt: skip
        for j in jobs:
            j.start()
        for j in jobs:
            j.join()
        if failed or not f_s.exists() or not f_t.exists():
            log.info(_t("  the loudness of the audio could not be measured ({0})").format(failed[0] if failed else "?"))
            return None
        xs = np.memmap(f_s, np.int16, "r")
        xt = np.memmap(f_t, np.int16, "r")
        xs, xt = xs[: len(xs) // cs * cs].reshape(-1, cs), xt[: len(xt) // ct * ct].reshape(-1, ct)
        l_src, l_dst, short = [], [], []
        total = sum(b - a for a, b, _A in common)
        done = 0.0
        for a, b, A in common:
            for t0 in np.arange(a, b, 60.0):
                t1 = min(b, t0 + 60.0)
                progress_bar(_t("measuring the loudness of the source and target audio"), done, total)
                done += t1 - t0
                i0, i1 = int(round(t0 * SR)), int(round(t1 * SR))
                j0 = int(round((t0 - A) * SR))
                s = np.zeros((i1 - i0, cs), np.float64)
                p, q = max(j0, 0), min(j0 + (i1 - i0), len(xs))
                if q > p:
                    s[p - j0 : q - j0] = xs[p:q]
                v = np.zeros((i1 - i0, ct), np.float64)
                p, q = max(i0, 0), min(i1, len(xt))
                if q > p:
                    v[p - i0 : q - i0] = xt[p:q]
                l_src.append(_multichannel_loudness(s / 32768, SR, k))
                l_dst.append(_multichannel_loudness(v / 32768, SR, k))
                short.append(_short_term(l_src[-1]))
        progress_bar(_t("measuring the loudness of the source and target audio"), 1, 1)
        log.info("")
        xs = xt = None  # (the files are closed before the folder goes)
    empty = np.array([])
    g = _integrated_difference(np.concatenate(l_src) if l_src else empty, np.concatenate(l_dst) if l_dst else empty)
    st = np.concatenate(short) if short else empty
    st = st[st > -70]
    ceiling = float(np.percentile(st, 95)) if len(st) >= 10 else None
    if g is None:
        return None
    return {"gain_db": round(float(np.clip(g, -30, 30)), 3), "ceiling": None if ceiling is None else round(ceiling, 3)}


def range_level(reader: Reader, a: float, b: float, left, right, ref: dict, user_db: float = 0.0,
                edge: bool = False) -> dict:  # fmt: skip
    """The level of the target audio in the range [a, b) (s) without source audio. left / right: the source
    clip right before and right after it, (start, end, A, gain dB), or None. edge: the range at the start or the
    end of the film (logos, credits: its surroundings say nothing, only the overall reference counts).
    Returns its parts in dB: overall, local, ceiling (what is taken off, <= 0), user, clip (what is taken off so
    that it does not clip, <= 0) and total."""
    k = _k_weighting(SR)
    overall = float(ref["gain_db"])
    src, dst = [], []
    for clip, side in ((left, "left"), (right, "right")):
        if clip is None:
            continue
        s0, s1, A, g_db = clip
        c0, c1 = (max(s0, s1 - CONTEXT), s1) if side == "left" else (s0, min(s1, s0 + CONTEXT))
        if c1 - c0 < MIN_CONTEXT:
            continue
        src.append(_multichannel_loudness(reader.source_audio(c0, c1, A) * 10 ** (float(g_db or 0) / 20), SR, k))
        dst.append(_multichannel_loudness(reader.target_audio(c0, c1), SR, k))
    local = 0.0
    if src and not edge:
        d = _integrated_difference(np.concatenate(src), np.concatenate(dst), minimum=8)
        if d is not None:
            local = float(np.clip(d - overall, -LOCAL_MAX, LOCAL_MAX))
    level = overall + local
    x = reader.target_audio(a, b)
    cut = 0.0
    if ref.get("ceiling") is not None:
        st = _short_term(_multichannel_loudness(x, SR, k))
        st = st[st > -70]
        if len(st):
            cut = min(0.0, float(ref["ceiling"]) - (float(st.max()) + level))
    level += cut + float(user_db or 0)
    clip = 0.0
    peak = float(np.abs(x).max()) if x.size else 0.0
    if level > 0 and peak > 0:
        most = max(CLIP_CEILING_DB - 20 * np.log10(peak), 0.0)  # (never below its original level)
        clip = min(0.0, most - level)
    total = level + clip
    return {"overall": round(overall, 3), "local": round(local, 3), "ceiling": round(cut, 3),
            "user": round(float(user_db or 0), 3), "clip": round(clip, 3), "total": round(total, 3)}  # fmt: skip
