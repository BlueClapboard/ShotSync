"""Audio analysis: one source audio clip per synced segment, validated by waveform against the reference audio."""

from __future__ import annotations

import argparse
import dataclasses
import subprocess
from bisect import bisect_left
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .. import events, state
from ..i18n import _t
from ..log import log, progress
from ..utils import cache_errors, duration, save_npz
from ..video.reader import Video, cache_file_track, cache_write, track_suffix
from .extraction import audio_info, extract_audio, extract_measure_and_loudness, read_peak
from .measure import _measure_one, envelope, measure_windows


def one_offset_per_segment(segs: list, segments: list, fps: float):
    """Each synced segment carries a single source audio clip: one offset for the whole segment. It is the
    median, weighted by duration and reliability, of the waveform-validated offsets inside the segment
    (if there are none, of all those that fall inside). The audio that continues outside the segment
    (audio only) keeps its own. The labels of each part (validated, unverified range...) are kept for the
    report; the project gets a single clip per segment."""
    if not segs:
        return segs
    for t in segments:
        v0, v1 = t.n(t.a0) / fps, (t.n(t.a1) + 1) / fps
        new_items = []
        for g in segs:  # split at the segment edges
            cuts = sorted({g.start, g.end} | {x for x in (v0, v1) if g.start < x < g.end})
            for a, b in zip(cuts, cuts[1:]):
                new_items.append(
                    AudioSegment(
                        a,
                        b,
                        g.A,
                        measured=g.measured,
                        method=g.method,
                        confidence=g.confidence,
                        visual=g.visual,
                    )
                )
        segs = new_items
        inside = [g for g in segs if g.start >= v0 - 1e-6 and g.end <= v1 + 1e-6]
        if not inside:
            continue
        base = [g for g in inside if g.measured == "waveform"] or inside
        weights = np.array([(g.end - g.start) * max(g.confidence, 1.0) for g in base])
        As = np.array([g.A for g in base])
        order = np.argsort(As)
        accum = np.cumsum(weights[order])
        A = float(As[order][np.searchsorted(accum, accum[-1] / 2)])
        for g in inside:
            g.A = A
        t._A_audio = A
    # Between two segments, the audio that is almost at the offset of a neighbouring segment (up to 2 frames
    # and a half: a dropped or repeated frame or two, an unverified range) takes that segment's offset: this way it forms a single
    # audio clip with it. Whatever is at a clearly different offset (other music, another scene found only by
    # the audio) keeps its own.
    segs = sorted(segs, key=lambda g: g.start)
    lims = [((t.n(t.a0) / fps, (t.n(t.a1) + 1) / fps), getattr(t, "_A_audio", None)) for t in segments]
    for g in segs:
        c = (g.start + g.end) / 2
        if any(v0 - 1e-6 <= c <= v1 + 1e-6 for (v0, v1), _ in lims):
            continue
        left = [x for x in lims if x[0][1] <= g.start + 1e-6 and x[1] is not None]
        right = [x for x in lims if x[0][0] >= g.end - 1e-6 and x[1] is not None]
        candidates = ([max(left, key=lambda x: x[0][1])[1]] if left else []) + (
            [min(right, key=lambda x: x[0][0])[1]] if right else []
        )
        near = [A for A in candidates if abs(A - g.A) <= 2.5 / fps]
        if near:
            g.A = min(near, key=lambda A: abs(A - g.A))
    return segs




def picture_offsets(segs: list, segments: list, fps: float, f_speed: float = 1.0) -> list:
    """The two syncs of each clip, so that the editor can choose (Original / Waveform): A_picture, the offset of
    its picture (the sync the source audio had with the source picture), and A_wave, the waveform one (its
    offset now). The picture of a clip is the synced segment it overlaps most, or the neighbouring one whose
    audio it continues (its audio offset within 2.5 frames); audio at an offset of its own (found only by the
    waveform) has none. With the audio at another speed than the video (drift corrected, f_speed), the picture
    offset is the one at the middle of the clip.

    A clip with nothing in common to measure (INHERITED_METHOD) takes again, with the final offsets, its picture
    offset plus the audio-picture difference of the nearest clip validated by the waveform of its own picture
    segment (one audio offset per segment: no cut inside the segment); with none, of
    the previous clip validated by the waveform (or of the next one, if there is none before it): the source audio
    keeps the delay it has in that part of the film. Before that: when the nearest clips validated by the waveform
    before it and after it have the same audio offset (whole frames apart: none), the source audio has not moved
    between them, and the clip takes that offset itself (the nearer one's), whatever its picture does (a frame lost
    or repeated only in the picture does not move the audio). A range
    between two segments with the same offset (unverified, or confirmed by the picture) then takes again the
    offset of the clip it continues, the one before it with the same picture offset: the source audio goes
    on (it took that offset when it was made, before this)."""
    vis = [((t.n(t.a0)) / fps, (t.n(t.a1) + 1) / fps, t.offset_frames / fps, getattr(t, "_A_audio", None)) for t in segments]
    near = 2.5 / fps
    for g in segs:
        c = (g.start + g.end) / 2
        ov = [(min(g.end, v[1]) - max(g.start, v[0]), k) for k, v in enumerate(vis) if min(g.end, v[1]) - max(g.start, v[0]) > 1e-6]
        cands = [k for _, k in sorted(ov, reverse=True)]
        if not cands:  # (outside the picture: the segment before and the one after)
            left = [k for k, v in enumerate(vis) if v[1] <= g.start + 1e-6]
            right = [k for k, v in enumerate(vis) if v[0] >= g.end - 1e-6]
            cands = ([left[-1]] if left else []) + ([right[0]] if right else [])
        k = next((k for k in cands if vis[k][3] is None or abs(g.A - vis[k][3]) <= near), None)
        g.A_picture = None if k is None else c - f_speed * (c - vis[k][2])
        g._picture_segment = k
    ok = sorted(((g.start + g.end) / 2, g.A - g.A_picture, g._picture_segment) for g in segs
                if g.measured == "waveform" and g.A_picture is not None)  # fmt: skip
    sure = sorted(((g.start + g.end) / 2, g.A) for g in segs if g.measured == "waveform")
    for g in segs:
        if g.method == INHERITED_METHOD and sure:
            c = (g.start + g.end) / 2
            before = [(cv, Av) for cv, Av in sure if cv < c]
            after = [(cv, Av) for cv, Av in sure if cv >= c]
            if before and after and round((after[0][1] - before[-1][1]) * fps) == 0:
                (cb, Ab), (ca, Aa) = before[-1], after[0]
                g.A = Ab if c - cb <= ca - c else Aa
                g.inherited = "both"
                g._audio_kept = True
    for g in segs:
        if g.method == INHERITED_METHOD and g.A_picture is not None and ok and not getattr(g, "_audio_kept", False):
            c = (g.start + g.end) / 2
            own = [(abs(cv - c), cv, dv) for cv, dv, kv in ok if kv == g._picture_segment]
            if own:
                _, cv, dv = min(own)
                g.A = g.A_picture + dv
                g.inherited = "previous" if cv < c else "next"
                continue
            before = [dv for cv, dv, _kv in ok if cv < c]
            g.A = g.A_picture + (before[-1] if before else next(dv for cv, dv, _kv in ok if cv >= c))
            g.inherited = "previous" if before else "next"
    gap_methods = {method for _measured, method in GAP_LABELS.values()}
    order = sorted(segs, key=lambda g: g.start)
    for prev, g in zip(order, order[1:]):
        if (g.method in gap_methods and not g.visual and abs(prev.end - g.start) < 1e-6
                and prev.A_picture is not None and g.A_picture is not None
                and abs(prev.A_picture - g.A_picture) < 0.5 / fps):  # fmt: skip
            g.A = prev.A
    for g in segs:
        g.A_wave = g.A
    return segs


EXTENDED_METHODS = ("segment audio extended before its picture (the waveform still matches)",
                    "segment audio extended after its picture (the waveform still matches)")  # fmt: skip


def _best_offset(x_src, x_ref, sr: int, a: float, b: float, center: float, half: float, with_score: bool = False):
    """The offset (s) at which the source audio of the range a..b of the reference matches it best, between
    center - half and center + half: the two waveforms compared directly (normalised correlation, sample by
    sample; with_score: (offset, that correlation)). None if either is silent or out of the audio."""
    p, n, M = int(round(a * sr)), int(round((b - a) * sr)), int(np.ceil(half * sr))
    q0 = p - int(round(center * sr))
    if n < 2 or p < 0 or p + n > len(x_ref) or q0 - M < 0 or q0 + n + M > len(x_src):
        return None
    ref, seg = x_ref[p : p + n], x_src[q0 - M : q0 + n + M]
    if np.std(ref) < 1e-4 or np.std(seg) < 1e-4:
        return None
    c = np.correlate(seg, ref, "valid") / (np.sqrt(np.convolve(seg * seg, np.ones(n), "valid")) * np.linalg.norm(ref) + 1e-12)
    k = int(np.argmax(c))
    return (center - (k - M) / sr, float(c[k])) if with_score else center - (k - M) / sr


def unify_clips(segs: list, fps: float) -> list:
    """The last step of the audio: what will be one clip is measured as one.

    After the joins (splice_joins: the clips as the editor will show them), and before them again (main): the
    joins between the clips that are left go to their quietest point with the offsets measured here.

    1. An extension of the audio of a segment (outside its picture) between two clips goes with the one whose
       offset matches better what is measured in it (not with the segment that reached it first: both may
       accept it, within half a frame), and takes exactly its offset: it is that clip's audio, going on. What
       is measured in it: its pieces of EDGE_STEP compared directly (_best_offset) above the noise of that
       comparison in the film (noise_direct), their median. With none above it (too quiet, too short), it
       goes with the segment it extends.
    2. Every clip that results (pieces in a row with the same offset, as the editor joins them: also those that
       took the offset of a measured neighbour, picture_offsets) is measured again whole by the waveform
       (refine_offsets): its value is the one of all of it."""
    x_src, x_ref, sr = (
        state.run.measure_audio.get("x_src"),
        state.run.measure_audio.get("x_ref"),
        state.run.measure_audio.get("sr", 8000),
    )
    noise_direct = state.run.measure_audio.get("noise_direct", 1.0)
    if x_src is None or x_ref is None or not segs:
        return segs
    segs = sorted(segs, key=lambda g: g.start)
    for i, g in enumerate(segs):
        if g.method not in EXTENDED_METHODS:
            continue
        sides = [s for s in (segs[i - 1] if i > 0 else None, segs[i + 1] if i + 1 < len(segs) else None)
                 if s is not None and s.method not in EXTENDED_METHODS and min(abs(s.end - g.start), abs(s.start - g.end)) < 1e-6]  # fmt: skip
        if not sides:
            continue
        after = g.method == EXTENDED_METHODS[1]  # (the segment it extends: the clip before it, or the one after)
        owner = next((s for s in sides if (abs(s.end - g.start) < 1e-6) == after), sides[0])
        if len(sides) == 2 and abs(sides[0].A - sides[1].A) > 1e-9:
            c, half = (sides[0].A + sides[1].A) / 2, abs(sides[0].A - sides[1].A) / 2 + 0.5 / fps
            found = []
            t = g.start
            while t + EDGE_STEP <= g.end + 1e-9:
                r = _best_offset(x_src, x_ref, sr, t, t + EDGE_STEP, c, half, with_score=True)
                if r is not None and r[1] > noise_direct:
                    found.append(r[0])
                t += EDGE_STEP
            g.A = min(sides, key=lambda s: abs(s.A - float(np.median(found)))).A if found else owner.A
        else:
            g.A = owner.A
    segs = refine_offsets(segs)
    for g in segs:
        g.A_wave = g.A
    return segs


def measure_clips(x_src: np.ndarray, x_ref: np.ndarray, sr: int, clips, noise: float, parallel: bool = True) -> list:
    """How far each clip (start, end, A) is from the waveform of the reference audio: the waveform measured
    (sample-accurate) in windows spread over the clip (AUDIO_WINDOW, every AUDIO_STEP, ±0.5 s), only those above
    the noise level of the film; the reliability-weighted median of their deviations is the correction that
    best fits the whole clip (the value that minimises the sum of the deviations: no part ends up badly off in
    exchange for leaving another perfect). The one measurement of the analysis (refine_offsets) and of the
    editor (ui/editing.audio_match), so both give the same. Per clip: {measured, windows} and, with two
    windows or more, {deviation, reliability, low, high, e, w}."""
    L = int(AUDIO_WINDOW * sr)
    jobs, owner = [], []
    for k, (start, end, A) in enumerate(clips):
        t = start
        while t + AUDIO_WINDOW <= end:
            p = int(t * sr)
            q = p - int(round(A * sr))
            if q >= 0 and q + L <= len(x_src) and p + L <= len(x_ref):
                jobs.append((p, [(0, A)]))
                owner.append(k)
            t += AUDIO_STEP
    results = measure_windows(x_src, x_ref, jobs, L, int(0.5 * sr), sr, quiet=True, parallel=parallel) if jobs else []
    found = [[] for _ in clips]
    out = [{"measured": 0, "windows": 0} for _ in clips]
    for k, (_, cands), r in zip(owner, jobs, results):
        out[k]["measured"] += 1
        if r is not None and r[2] > noise:
            lag = int(round((r[1] - cands[0][1]) * sr))  # the delay found, in samples
            found[k].append((lag / sr, r[2]))
    for o, f in zip(out, found):
        o["windows"] = len(f)
        if len(f) < 2:
            continue
        e = np.array([m[0] for m in f])
        w = np.array([m[1] for m in f])
        order = np.argsort(e)
        c = np.cumsum(w[order])
        o.update(deviation=float(e[order][np.searchsorted(c, c[-1] / 2)]), reliability=float(np.median(w)),
                 low=float(np.quantile(e, 0.1)), high=float(np.quantile(e, 0.9)), e=e, w=w)  # fmt: skip
    return out


def refine_offsets(segs: list):
    """The offset of each audio clip (one value per range) is refined so that it gives the smallest total
    offset error across the whole range (measure_clips). Measured again after each correction until what is
    left is under half a sample (at most 3 times): a clip refined here, measured again (also in the editor),
    gives 0."""
    x_src, x_ref, sr = (
        state.run.measure_audio.get("x_src"),
        state.run.measure_audio.get("x_ref"),
        state.run.measure_audio.get("sr", 8000),
    )
    noise = state.run.measure_audio.get("noise", 0.0)
    if x_src is None or not segs:
        return segs
    segs = sorted(segs, key=lambda g: g.start)
    chunks, act = [], [segs[0]]
    for g in segs[1:]:
        if abs(g.A - act[-1].A) < 1e-9 and g.start <= act[-1].end + 1e-6:
            act.append(g)
        else:
            chunks.append(act)
            act = [g]
    chunks.append(act)
    changed, before, after = set(), {}, {}
    todo = list(range(len(chunks)))
    for _round in range(3):
        res = measure_clips(x_src, x_ref, sr, [(chunks[k][0].start, chunks[k][-1].end, chunks[k][0].A) for k in todo], noise)
        again = []
        for k, r in zip(todo, res):
            if "deviation" not in r:
                continue
            e, w, corr = r["e"], r["w"], r["deviation"]
            before.setdefault(k, float(np.average(np.abs(e), weights=w)))
            after[k] = float(np.average(np.abs(e - corr), weights=w))
            if abs(corr) >= 0.5 / sr:
                for g in chunks[k]:
                    g.A = g.A + corr
                changed.add(k)
                again.append(k)
        todo = again
        if not todo:
            break
    if before:
        log.info(
            _t("  audio offset refined in {0} of {1} clips: mean offset {2:.1f} ms -> {3:.1f} ms").format(
                len(changed), len(chunks), np.mean(list(before.values())) * 1000, np.mean(list(after.values())) * 1000
            )
        )
    return segs


def gcc_phat(ref: np.ndarray, sig: np.ndarray, max_lag: int):
    """Delay (in samples) of sig relative to ref and peak reliability. GCC-PHAT gives a very sharp peak even
    if the dialogue differs in each language, because it keeps what is common: music and effects."""
    n = 1 << int(np.ceil(np.log2(len(ref) + len(sig))))
    R = np.fft.rfft(ref, n) * np.conj(np.fft.rfft(sig, n))
    cc = np.fft.irfft(R / (np.abs(R) + 1e-9), n)
    cc = np.concatenate([cc[-max_lag:], cc[: max_lag + 1]])
    k = int(np.argmax(cc))
    return k - max_lag, float(cc[k] / (np.median(np.abs(cc)) + 1e-9))


def clip_to_source_audio(segs: list, args: argparse.Namespace, audio_speed: float):
    """Each source audio clip only where that audio exists: if its offset needs audio from before the start
    of the source file (or after its end), that part is removed and becomes an unmatched range, covered
    with the reference audio like the others (so no moment is left silent, with neither source nor reference
    audio)."""
    if not segs or args.no_audio:
        return segs
    source_end = duration(args.source) * audio_speed  # in conformed source time
    out = []
    for g in segs:
        start, end = max(g.start, g.A), min(g.end, g.A + source_end)
        if end - start <= 1e-6:
            continue
        if start != g.start or end != g.end:
            g = dataclasses.replace(g, start=start, end=end)
        out.append(g)
    return out


@dataclass
class AudioSegment:
    """Range of the reference timeline (seconds) where the source audio plays, placed with an offset A:
    t_reference = t_source_conformed + A (t_source_conformed = source time with its speed already
    corrected)."""

    start: float
    end: float
    A: float
    measured: str = None  # "waveform": validated by waveform; "image": only by the synced segment;
    # "continuity": short range between two validations with the same offset
    method: str = ""  # how it was found: synced segment, inherited offset, audio search
    confidence: float = 0.0  # median reliability of the windows that validate it
    visual: bool = False  # overlaps (at least partly) a synced segment
    gain_db: float = 0.0  # level set in the editor (dB)
    fade_in: float = None  # crossfade at its start set in the editor (ms); None: the usual one
    fade_out: float = None  # crossfade at its end set in the editor (ms); None: the usual one
    xfade_in: float = None  # length of the automatic crossfade at its start changed in the editor (ms); None: the usual one
    xfade_out: float = None  # the same at its end, when no source clip follows it (ms)
    xfade_in_shift: float = None  # where that crossfade was moved to in the editor: its middle, ms after the cut
    xfade_out_shift: float = None  # (None: centred on the cut)
    fade_in_curve: str = None  # the shape of each fade and crossfade set in the editor (audio/fadecurve; None:
    fade_out_curve: str = None  # constant power)
    xfade_in_curve: str = None
    xfade_out_curve: str = None
    A_picture: float = None  # the offset of its picture (the sync the source audio had with the source picture);
    # None: it has none (audio found only by the waveform, at an offset of its own)
    A_wave: float = None  # the offset of the waveform sync (measured, or inherited); None: not synced by waveform
    inherited: str = None  # "previous" / "next": nothing in common to measure, its picture offset plus the
    # audio-picture difference of the previous (or next) clip validated by the waveform


INHERITED_METHOD = "synced segment with no measurable common audio"


def unverified_gaps(segments: list, fps: float):
    """Ranges between two consecutive synced segments with the SAME offset. What lies between them takes the
    same frames in both versions (same length), so it is not an edit change: normally it is
    picture that does not look alike enough (noisy analogue source, dark scene, different framing, a
    different title). The same offset is the same frame mapping (less than half a frame apart): a different
    one, even by one frame, is a change, and where the picture keeps matching the segments have already
    been continued over it (see video.rescale.continue_offsets). It is treated as common material, but UNVERIFIED: neither the picture nor the audio
    validates it, it is inferred from its position. Returns [(start, end, offset, confirmed)] in reference seconds;
    confirmed: how the picture confirms it (see state.run.confirmed_gaps), or None."""
    unverified = []
    for left, right in zip(segments, segments[1:]):
        if abs(left.offset_frames - right.offset_frames) < 0.5:
            n0, n1 = left.n(left.a1) + 1, right.n(right.a0)
            a, b = n0 / fps, n1 / fps
            if b - a > 1e-3:
                unverified.append(
                    (
                        a,
                        b,
                        (left.offset_frames + right.offset_frames) / 2 / fps,
                        state.run.confirmed_gaps.get((n0, n1)),
                    )
                )
    return unverified


# label of a gap between two segments with the same offset: (measured, method)
GAP_LABELS = {
    None: ("unverified", "unverified range"),
    "black": ("image", "black in both versions"),
    "picture": ("image", "confirmed by the picture"),
}


def segments_from_video(segments: list, reference: Video, with_unverified: bool = True):
    """Ranges from the synced segments only (when the audio is not analysed)."""
    segs = [
        AudioSegment(
            t.n(t.a0) / reference.fps,
            (t.n(t.a1) + 1) / reference.fps,
            t.offset_frames / reference.fps,
            measured="image",
            method="synced segment",
            visual=True,
            A_picture=t.offset_frames / reference.fps,
        )
        for t in segments
    ]
    segs += [
        AudioSegment(a, b, A, measured=GAP_LABELS[c][0], method=GAP_LABELS[c][1], A_picture=A)
        for a, b, A, c in unverified_gaps(segments, reference.fps)
        if with_unverified or c is not None
    ]
    return sorted(segs, key=lambda g: g.start)


# AUDIO ANALYSIS: waveform validation against the reference audio
#
# The reference audio is the base. There is a single source audio clip for each visual segment, with one
# offset:
# 1. inside the segment, the offset is measured in 6 s windows every 2 s (sample-accurate GCC-PHAT + onset
# envelope, see measure_delay); the segment offset is the median of all of them above the noise of the film
# (the one that leaves the least offset in total). If the audio has nothing reliable in common, the picture
# offset plus the audio-picture difference of the previous segment validated by the waveform. If the source
# audio drifts by a clear factor over the whole film, its speed is corrected first (see audio_drift);
# 2. the segment audio is extended before and after its picture only while the waveform keeps matching at THAT
# offset (in 6 s windows, then the two waveforms compared directly in short pieces, _direct_tail);
# 3. between two segments with the same offset (unverified range), the source audio continues (flagged as
# UNVERIFIED).
# Source audio is not searched on its own, without a matching picture: whatever no segment (or its extension)
# covers plays with the reference audio.
AUDIO_WINDOW = 6.0  # s
AUDIO_STEP = 2.0  # s
DRIFT_GAIN = 0.5  # a drift correction is kept only if it at least halves the deviation of the waveform
DRIFT_MIN_FRAMES = 0.25  # ... and only if without it the waveform deviates more than this (in frames, median)
NOISE_WINDOWS = 400  # windows measured at a wrong offset to know the noise of the film (see _noise_level)
# s: windows with closer offsets are the same range (1/4 of a frame: below that it is measurement noise, not
# an edit change)
OFFSET_TOLERANCE = 0.010


_PREFETCH = {}  # (path, track, sr, speed) -> {"thread", "data", "error"}: audio being extracted in advance
MEASURE_SR = 8000  # sample rate of the audio used for measuring (see audio_engine)


def _cached_audio(path: Path, track: int, sr: int, speed: float) -> np.ndarray | None:
    """The audio for measuring kept from an earlier analysis (in the reference's work folder, like the signatures), if it
    is newer than the video and has the same track, sample rate and speed, and was extracted keeping the
    audio on its timestamps (an older one may be shifted, see audio.extraction._audio_filters)."""
    cache = cache_file_track(Path(path), ".measure_audio.npz", track)
    try:
        if cache.stat().st_mtime <= Path(path).stat().st_mtime:
            return None
        with np.load(cache) as d:
            if (
                int(d["track"]) == track
                and int(d["sr"]) == sr
                and float(d["speed"]) == float(speed)
                and int(d["timing"]) == 2
            ):
                return d["x"]
    except cache_errors():
        pass
    return None


def _save_audio(path: Path, track: int, sr: int, speed: float, x: np.ndarray) -> None:
    """Keeps the audio for measuring in the reference's work folder for the next analyses (see _cached_audio)."""
    try:
        save_npz(cache_write(Path(path), track_suffix(".measure_audio.npz", track)), x=x, track=track, sr=sr,
                 speed=speed, timing=2)  # fmt: skip
    except OSError:
        pass


def _start_time(path) -> float:
    """Start time of a video file (the origin ffmpeg measures its timestamps from)."""
    import json
    import subprocess

    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=start_time", "-of", "json", str(path)],
        capture_output=True,
        text=True,
    ).stdout
    try:
        return float(json.loads(out or "{}").get("format", {}).get("start_time") or 0)
    except ValueError:
        return 0.0


def _extracted_audio(path, track: int, sr: int, speed: float, label: str | None = None, job: dict | None = None) -> np.ndarray:
    """Mono audio at sr Hz with the speed corrected, extracted with ffmpeg: from the copy of the track made
    while reading the video (state.run.audio_copies: a small file instead of the whole video, with exactly
    the same audio) or, if there is none, from the video itself. It is then kept for the next analyses."""
    import tempfile

    from .reference_level import SR as LOUD_SR
    from .eq import SR as SPEC_SR
    from .eq import save_profile as save_spectrum
    from .reference_level import save_profile

    source = state.run.audio_copies.get((str(path), track))
    copy = source is not None and Path(source).exists()
    # in the same reading, the audio its loudness is measured on (audio/reference_level: so the video is not
    # read again for it)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True, dir=state.run.temp_dir) as tmp:  # (in the run's one)
        loud, spec, pk = Path(tmp) / "loud.raw", Path(tmp) / "spec.raw", Path(tmp) / "peak.txt"  # (its loudest sample too)
        # in the background (job): how far it is, kept for when the analysis waits for it (85 % reading, 10 %
        # the loudness, 5 % the spectrum)
        rep = (lambda f: job.__setitem__("fraction", 0.85 * f)) if job is not None else None
        if copy:  # measured from the start of the video, not of the copy (see extract_audio, time_origin)
            data = extract_measure_and_loudness(Path(source), 0, sr, speed, LOUD_SR, loud, label, _start_time(path), rep,
                                                SPEC_SR, spec, pk)  # fmt: skip
        else:
            data = extract_measure_and_loudness(path, track, sr, speed, LOUD_SR, loud, label, report=rep,
                                                spec_sr=SPEC_SR, spec_file=spec, peak_file=pk)  # fmt: skip
        try:
            save_profile(path, track, speed, loud, audio_info(Path(source) if copy else Path(path), 0 if copy else track)[1],
                         (lambda f: job.__setitem__("fraction", 0.85 + 0.1 * f)) if job is not None else None,
                         read_peak(pk))  # fmt: skip
        except (OSError, ValueError, subprocess.CalledProcessError):
            pass  # (measured later, when it is needed)
        try:
            save_spectrum(path, track, speed, spec, (lambda f: job.__setitem__("fraction", 0.95 + 0.05 * f)) if job is not None else None)
        except (OSError, ValueError):
            pass
    x = np.frombuffer(data, np.float32)
    _save_audio(path, track, sr, speed, x)
    return x


def prefetch_audio(args: argparse.Namespace, speed_factor: float, sr: int = MEASURE_SR) -> None:
    """Starts extracting, in the background, the source and reference audio that the audio analysis will
    need, while the picture is still being analysed (extracting audio uses little processor). It is the
    same extraction that _measure_audio would do, so the audio is identical; _measure_audio takes it from
    here if the parameters are the same and otherwise extracts it as always. Audio kept from an earlier
    analysis is not extracted again."""
    import threading

    for path, track, speed in (
        (args.source, args.source_track, speed_factor),
        (args.reference, args.reference_track, 1.0),
    ):
        key = (str(path), track, sr, speed)
        if key in _PREFETCH or _cached_audio(path, track, sr, speed) is not None:
            continue
        job = {"data": None, "error": None, "fraction": 0.0}

        def run(job=job, path=path, track=track, speed=speed):
            try:
                job["data"] = _extracted_audio(path, track, sr, speed, job=job)
            except BaseException as e:  # noqa: BLE001 - given back where the audio is used
                job["error"] = e

        job["thread"] = threading.Thread(target=run, daemon=True)
        _PREFETCH[key] = job
        job["thread"].start()


def _audio_for_measuring(path, track, sr: int, speed: float, label: str) -> np.ndarray:
    """Mono audio at sr Hz with the speed corrected: kept from an earlier analysis, extracted in advance
    (prefetch_audio) or, otherwise, extracted now."""
    job = _PREFETCH.pop((str(path), track, sr, speed), None)
    if job is not None:
        if job["thread"].is_alive():
            import time

            t0 = time.monotonic()
            progress(_t("  {0}: waiting for its audio...").format(Path(path).name))
            label = _t("waiting for the audio of {0}").format(Path(path).name)
            while job["thread"].is_alive():  # (how far the extraction in the background is)
                events.progress(label, min(job.get("fraction", 0.0), 0.999))
                job["thread"].join(0.5)
            log.info(_t(" done ({0:.0f} s)").format(time.monotonic() - t0))
        if job["error"] is None:
            log.info(
                _t("  {0}: audio already extracted while the picture was analysed").format(Path(path).name)
            )
            return job["data"]
        # it failed in the background: extracted again now, so that any error shows as always
    cached = _cached_audio(path, track, sr, speed)
    if cached is not None:
        log.info(_t("  {0}: audio read from the cache").format(Path(path).name))
        return cached
    return _extracted_audio(path, track, sr, speed, label)


def _measure_audio(args: argparse.Namespace, speed_factor: float, sr: int, x_ref: np.ndarray | None = None):
    """Source audio (speed corrected) and reference audio at sr Hz, mono. The mono downmix is done by ffmpeg
    with its standard matrix (5.1 included) only for measuring: the original audio is not touched."""
    x_src = _audio_for_measuring(
        args.source,
        args.source_track,
        sr,
        speed_factor,
        _t("extracting the source audio (speed corrected)"),
    )
    if x_ref is None:
        x_ref = _audio_for_measuring(
            args.reference, args.reference_track, sr, 1.0, _t("extracting the reference audio")
        )
    method = _t("source against reference")
    return x_src, x_ref, x_src, method


def _validate(x_src: np.ndarray, x_ref: np.ndarray, p, A, long: int, sr: int, margin):
    """Validates offset A in the window starting at reference sample p. The reliability is always computed over
    the same delay range (±0.5 s, as in the other measurements, so it is comparable) and the peak must
    fall less than `margin` samples from A; if it falls far away, the window does not validate A
    (reliability 0). Returns (refined A, reliability), or None if there is no signal."""
    r = _measure_one(x_src, x_ref, p, [(0, A)], long, int(0.5 * sr), sr)
    if r is None:
        return None
    if abs(r[1] - A) * sr > margin:
        return (A, 0.0)
    return (r[1], r[2])


def audio_engine(
    segments: list,
    reference: Video,
    args: argparse.Namespace,
    speed_factor: float,
    sr: int = MEASURE_SR,
    image_speed=None,
):
    """Source audio ranges synced with the reference. Returns (segments, approximate gain, source audio at 8
    kHz, final source audio speed: the video one, or corrected for drift (unless --no-correct-drift) and the
    audio drifts).

    image_speed: speed of the source video if the audio runs at another one (drift corrected); the
    picture offsets are converted to the audio speed to search around them."""
    x_src, x_ref, x_source, cmp_method = _measure_audio(args, speed_factor, sr)
    state.run.measure_audio.update(x_src=x_src, x_ref=x_ref, sr=sr)
    fps = reference.fps
    total = len(reference) / fps
    long, step = int(AUDIO_WINDOW * sr), int(AUDIO_STEP * sr)
    max_lag = int(0.5 * sr)
    vis = [(t.n(t.a0) / fps, (t.n(t.a1) + 1) / fps, t.offset_frames / fps) for t in segments]
    f_speed = speed_factor / image_speed if image_speed else 1.0

    def expected(k, c):
        """Audio offset corresponding to the picture of segment k at reference time c (with the audio at a
        different speed from the video, source time c - A becomes c - f·(c - A))."""
        return c - f_speed * (c - vis[k][2])

    starts = [v[0] for v in vis]
    positions = list(range(0, max(1, len(x_ref) - long + 1), step))

    def segment_at(c):
        k = bisect_left(starts, c + 1e-9) - 1
        return k if k >= 0 and c < vis[k][1] else None

    # 0) The polarity of the source audio (audio/polarity): inverted, it is measured inverted back (exact), so
    # that the waveform peaks are found where they are; what is heard follows the option (--source-polarity).
    from .polarity import detect

    pol = detect(x_src, x_ref, [(p, expected(k, (p + long / 2) / sr)) for p in positions
                                if (k := segment_at((p + long / 2) / sr)) is not None], long, max_lag, sr)  # fmt: skip
    state.run.source_polarity = pol["sign"]
    if pol["sign"] < 0:
        x_src = -x_src
        x_source = x_src
        state.run.measure_audio["x_src"] = x_src
        log.info(_t("  the source audio has its phase inverted against the reference audio ({0} of {1} windows): it is inverted")
                 .format(pol["inverted"], pol["inverted"] + pol["same"]))  # fmt: skip

    # 1) Every window against the offset of the segment containing it AND of the previous and next ones: the
    # audio of a segment may not follow an edit that only changed the picture (e.g. a second of picture that
    # the source has and its audio does not), so it is also searched where the neighbouring segments put it.
    # They are independent of each other: measured in parallel.
    jobs = []
    for p in positions:
        b = (p + long) / sr
        k = bisect_left(starts, b) - 1
        near = {j for j in (k - 1, k, k + 1) if 0 <= j < len(vis)}
        jobs.append((p, [(j, expected(j, (p + long / 2) / sr)) for j in sorted(near)]))
    measurements = measure_windows(x_src, x_ref, jobs, long, max_lag, sr) if vis else [None] * len(jobs)
    # The noise of this film: the same windows measured where they certainly do NOT match (the source shifted
    # far away). A measurement counts only if it is above what those reach (see _consensus).
    noise = _noise_level(x_src, x_ref, jobs, long, max_lag, sr, total)
    # the same for the 2 s chunks that place the exact edge of the audio outside the picture (_precise_edge)
    noise_edge = _noise_level(x_src, x_ref, jobs, int(2 * sr), max_lag, sr, total)
    # an offset is the same if it is less than half a frame away: edits change it by whole frames
    same = 0.5 / fps
    log.info(_t("  audio noise level of this video (reliability of a wrong offset): {0:.1f}").format(noise))
    log.info(_t("  ... and of the 2 s chunks that place the edges of the audio outside the picture: {0:.1f}").format(noise_edge))
    # ... and of the direct comparison of short pieces that follows the audio past those edges (_direct_tail)
    noise_direct = _direct_noise(x_src, x_ref, jobs, long, sr, total, int(0.5 / fps * sr))
    log.info(_t("  ... and of the short pieces that follow the audio past those edges: {0:.2f}").format(noise_direct))
    state.run.measure_audio["noise"] = noise
    state.run.measure_audio["noise_edge"] = noise_edge
    state.run.measure_audio["noise_direct"] = noise_direct

    # The windows of each segment are kept: they give its offset, the reference audio gain and the drift.
    per_segment = [[] for _ in vis]
    gains = []
    for (p, _), r in zip(jobs, measurements):
        if r is None:
            continue
        j, A, rel, gain_def = r
        c = (p + long / 2) / sr
        kv = segment_at(c)
        if kv is not None:
            per_segment[kv].append((c, A, rel))
            if rel > noise:
                gains.append(gain_def)

    # 2) One audio offset per synced segment (the audio is never moved in parts): the one that leaves the least
    # offset in total over all its points, i.e. the median of all its windows measured above the noise of the
    # film, each weighing as much as it is reliable (at least two of them, so that a single chance window does
    # not decide).
    blocks = []
    for k, (v0, v1, vA) in enumerate(vis):
        good = [(A, rel) for c, A, rel in per_segment[k] if rel > noise]
        if len(good) >= 2:
            As = np.array([a for a, _ in good])
            w = np.array([r for _, r in good])
            o = np.argsort(As)
            cw = np.cumsum(w[o])
            A_med = float(As[o][min(len(o) - 1, int(np.searchsorted(cw, cw[-1] / 2)))])
            blocks.append(
                dict(
                    start=v0, end=v1, segment=k, A=A_med,
                    rel=float(np.median([r for _, r in good])), measured="waveform",
                    method="median of the waveform measurements of the whole synced segment",
                )
            )
        else:
            blocks.append(
                dict(
                    start=v0, end=v1, segment=k, A=None, rel=0.0, measured="image", method=INHERITED_METHOD,
                )
            )
    # Segment with nothing in common to measure: the picture offset plus the audio-picture difference of the
    # previous range validated by the waveform (the source audio keeps the delay it has in that part of the
    # film); if there is none before it, that of the next one.
    validated = sorted(
        ((b["start"] + b["end"]) / 2, b["A"] - expected(b["segment"], (b["start"] + b["end"]) / 2))
        for b in blocks
        if b["measured"] == "waveform"
    )
    for b in blocks:
        if b["A"] is None:
            c = (b["start"] + b["end"]) / 2
            before = [dv for cv, dv in validated if cv < c]
            after = [dv for cv, dv in validated if cv >= c]
            delay = before[-1] if before else (after[0] if after else 0.0)
            b["A"] = expected(b["segment"], c) + delay
    events.emit(
        "audio",
        final=False,
        ranges=[[round(b["start"], 3), round(b["end"], 3), b["measured"], round(b["A"], 4)] for b in blocks],
    )

    A_segment = [b["A"] for b in blocks]
    state.run.measure_audio["spread"] = _spread(per_segment, A_segment, noise)

    # 3) Drift: once synced, how far each measurement still deviates from its segment offset. If the source
    # audio runs slightly slower or faster than the reference by a constant factor, that error grows with the same
    # slope inside every segment: its speed is corrected with that single factor (the whole audio, no cuts)
    # and the audio sync is repeated. Only a clear factor for the whole film, never one per segment, and only
    # if it is worth it and proves itself: without it the waveform must deviate more than a quarter of a frame
    # from its offsets, and with it at most half as much (otherwise a chance slope, e.g. from tiny differences
    # between ffmpeg versions, would move correct audio).
    if image_speed is None and not getattr(args, "correct_drift", True):
        log.info(_t("  audio drift: not checked (the drift correction is turned off)"))
    elif image_speed is None:
        k_right, reason = audio_drift(per_segment, A_segment, vis, total, noise)
        before = _spread(per_segment, A_segment, noise)
        if k_right and (before is None or before <= DRIFT_MIN_FRAMES / fps):
            # Without the correction the waveform already fits its offsets within the precision of the
            # measurement: the slope is chance (or too small to matter) and the audio keeps its speed.
            reason = _t("the waveform already fits its offsets ({0} ms, less than a quarter of a frame)").format(
                "?" if before is None else f"{before * 1000:.1f}"
            )
        elif k_right:
            audio_speed = speed_factor / (1 - k_right)
            log.info(
                _t(
                    "  the source audio seems to drift {0:+.2f} ms per minute, the same in every segment ({1:+.0f} ms over the whole video): the audio sync is repeated with its speed corrected to x{2:.7f} to check it"
                ).format(k_right * 60000, k_right * total * 1000, 1 / audio_speed)
            )
            kept = dict(state.run.measure_audio)
            corrected = audio_engine(segments, reference, args, audio_speed, sr, image_speed=speed_factor)
            after = state.run.measure_audio.get("spread")
            if after is not None and after <= DRIFT_GAIN * before:
                log.info(
                    _t("  drift correction kept: the waveform deviates {0:.1f} ms from its offsets instead of {1:.1f} ms").format(
                        after * 1000, before * 1000
                    )
                )
                return corrected
            # The correction does not make the waveform fit clearly better: the slope was chance and the audio
            # stays at the speed of the video.
            state.run.measure_audio.clear()
            state.run.measure_audio.update(kept)
            reason = _t("correcting it does not make the waveform fit better ({0} ms instead of {1} ms)").format(
                "?" if after is None else f"{after * 1000:.1f}", f"{before * 1000:.1f}"
            )
        log.info(_t("  audio drift: nothing corrected, {0}").format(reason))

    # 4) Outside the picture, audio is not searched on its own: the audio of each segment is only extended
    # before and after it while the waveform keeps matching at ITS offset (6 s windows falling completely
    # outside the picture, one after another; a silent window does not decide and the search continues; the
    # first one that does not match stops it). The final edge is refined with 2 s chunks.
    def extend(k, towards_end):
        A = A_segment[k]
        v0, v1 = vis[k][0], vis[k][1]
        limit = (
            (vis[k + 1][0] if k + 1 < len(vis) else total)
            if towards_end
            else (vis[k - 1][1] if k > 0 else 0.0)
        )
        last_ok, t = None, (v1 if towards_end else v0)
        while True:
            p = int(t * sr) if towards_end else int((t - AUDIO_WINDOW) * sr)
            if (
                p < 0
                or p + long > len(x_ref)
                or (towards_end and (p + long) / sr > limit + AUDIO_WINDOW / 2)
                or (not towards_end and p / sr < limit - AUDIO_WINDOW / 2)
            ):
                break
            v = _validate(x_src, x_ref, p, A, long, sr, int(same * sr))
            if v is not None:
                if v[1] > noise and abs(v[0] - A) <= same:
                    last_ok = t + (AUDIO_WINDOW if towards_end else -AUDIO_WINDOW)
                else:
                    break
            t += AUDIO_STEP if towards_end else -AUDIO_STEP
        if last_ok is None:
            return v1 if towards_end else v0
        if towards_end:
            end = _precise_edge(x_src, x_ref, sr, A, max(v1, last_ok - AUDIO_WINDOW / 2), last_ok, True, cuts, noise_edge, same)
            return float(min(end, limit))
        start = _precise_edge(x_src, x_ref, sr, A, min(v0, last_ok + AUDIO_WINDOW / 2), last_ok, False, cuts, noise_edge, same)
        return float(max(start, limit))

    cuts = [p.start / fps for p in getattr(reference, "shots", []) if p.start > 0]
    ext = [(extend(k, False), extend(k, True)) for k in range(len(vis))]
    # past those edges, the audio of each segment is followed in short pieces while the waveforms themselves
    # still match at its offset (a sound that goes on less than a whole window), without taking source audio
    # that another segment uses
    margin = int(same * sr)
    for k in range(len(vis)):
        for towards_end in (True, False):
            e0, e1 = ext[k]
            used = [(ext[j][0] - A_segment[j], ext[j][1] - A_segment[j]) for j in range(len(vis)) if j != k]
            if towards_end:
                limit = vis[k + 1][0] if k + 1 < len(vis) else total
                e1 = _direct_tail(x_src, x_ref, sr, A_segment[k], e1, limit, True, noise_direct, margin, used)
            else:
                limit = vis[k - 1][1] if k > 0 else 0.0
                e0 = _direct_tail(x_src, x_ref, sr, A_segment[k], e0, limit, False, noise_direct, margin, used)
            ext[k] = (e0, e1)
    segs = []
    for k, (v0, v1, _) in enumerate(vis):
        for b in (b for b in blocks if b["segment"] == k):
            segs.append(
                AudioSegment(
                    b["start"],
                    b["end"],
                    A_segment[k],
                    measured=b["measured"],
                    method=b["method"],
                    confidence=b["rel"],
                    visual=True,
                )
            )
        e0, e1 = ext[k]
        if e0 < v0 - 1e-3:
            segs.append(
                AudioSegment(
                    e0,
                    v0,
                    A_segment[k],
                    measured="waveform",
                    method="segment audio extended before its picture (the waveform still matches)",
                    confidence=noise,
                    visual=False,
                )
            )
        if e1 > v1 + 1e-3:
            segs.append(
                AudioSegment(
                    v1,
                    e1,
                    A_segment[k],
                    measured="waveform",
                    method="segment audio extended after its picture (the waveform still matches)",
                    confidence=noise,
                    visual=False,
                )
            )
    # between two segments, if both extensions overlap, the change goes where the content says (and to a shot
    # cut if there is one in the region)
    segs.sort(key=lambda g: g.start)
    for k in range(len(vis) - 1):
        left = [g for g in segs if not g.visual and abs(g.start - vis[k][1]) < 1e-6]
        right = [g for g in segs if not g.visual and abs(g.end - vis[k + 1][0]) < 1e-6]
        if left and right and right[0].start < left[0].end:
            a, b = right[0].start, left[0].end
            P = _cut_between(x_src, x_ref, sr, a, b, left[0].A, right[0].A)
            near = [c for c in cuts if a <= c <= b]
            if near:
                P = min(near, key=lambda c: abs(c - P))
            left[0].end = right[0].start = P
    # unverified ranges (same offset on both sides): what the audio has not covered
    n_z = 0
    for a, b, _, confirmed in unverified_gaps(segments, fps):
        if args.no_unverified and confirmed is None:
            continue
        k = max(i for i, v in enumerate(vis) if v[1] <= a + 1e-6)
        parts = [(a, b)]
        for g in segs:
            parts = [
                x
                for p0, p1 in parts
                for x in ((p0, min(p1, g.start)), (max(p0, g.end), p1))
                if x[1] - x[0] > 1e-3
            ]
        for p0, p1 in parts:
            segs.append(
                AudioSegment(
                    p0,
                    p1,
                    A_segment[k],
                    measured=GAP_LABELS[confirmed][0],
                    method=GAP_LABELS[confirmed][1],
                    visual=False,
                )
            )
            n_z += confirmed is None
    segs = sorted((g for g in segs if g.end - g.start > 1e-3), key=lambda g: g.start)
    extended = sum(g.end - g.start for g in segs if g.measured == "waveform" and not g.visual)
    log.info(_t("  segment audio extended outside its picture by waveform match: {0:.1f} s").format(extended))
    if n_z:
        log.info(
            _t(
                "  {0} unverified ranges (same offset on both sides) with UNVERIFIED source audio ({1:.1f} s): see the report"
            ).format(n_z, sum(g.end - g.start for g in segs if g.measured == "unverified"))
        )
    gain = float(np.median(gains)) if gains else 1.0
    return segs, gain, x_source, speed_factor


def _spread(per_segment, A_segment, noise: float) -> float | None:
    """How far the waveform windows measured above the noise are from the offset of their segment: the median
    of their distances in seconds (None if there are none). With a real drift it shrinks clearly once the
    speed is corrected; with a chance slope it stays the same."""
    d = [abs(A - A_segment[k]) for k, m in enumerate(per_segment) for c, A, rel in m if rel > noise]
    return float(np.median(d)) if d else None


def audio_drift(per_segment, A_segment, vis, total_duration: float, noise: float = 0.0):
    """Drift of the source audio after syncing: one speed factor for the whole film, only if it is clear.
    Each window measured above the noise is a point (time from the middle of its segment, deviation from its
    segment offset). The slope of the whole film is the median of the slopes between points of the same
    segment. It is clear when
    - it is not zero by chance: repeating it with the windows resampled, 99 of 100 times it keeps its sign;
    - one factor for the whole film does most of the work: it removes more than half of what a factor of
      their own for each segment would remove from the total deviation.

    Returns (drift in s per s, or 0 if not applied; reason)."""
    rng = np.random.default_rng(0)
    segs = []
    for k, m in enumerate(per_segment):
        pts = [(c, A - A_segment[k]) for c, A, rel in m if rel > noise]
        if len(pts) >= 3:
            x, y = np.array(pts, float).T
            segs.append((x - x.mean(), y))
    if not segs:
        return 0.0, _t("there are no audio measurements to see it")

    def slopes(x, y, n=2000, rs=None):
        r = rs or rng
        i = r.integers(0, len(x), (n, 2))
        dx = x[i[:, 1]] - x[i[:, 0]]
        ok = np.abs(dx) >= AUDIO_WINDOW
        return (y[i[ok, 1]] - y[i[ok, 0]]) / dx[ok]

    def film_slope(data, rs=None):
        sl = [slopes(x, y, rs=rs) for x, y in data]
        sl = np.concatenate([v for v in sl if len(v)]) if any(len(v) for v in sl) else np.array([])
        return float(np.median(sl)) if len(sl) else 0.0

    def deviation(data, ks):
        return sum(float(np.abs((y - kk * x) - np.median(y - kk * x)).sum()) for (x, y), kk in zip(data, ks))

    g = film_slope(segs)
    boot = []
    for _ in range(100):
        rs = np.random.default_rng(rng.integers(1 << 30))
        data = [(x[i], y[i]) for x, y in segs for i in [rs.integers(0, len(x), len(x))]]
        boot.append(film_slope(data, rs))
    if np.mean(np.sign(boot) == np.sign(g)) < 0.99 or g == 0:
        return 0.0, _t("there is no clear slope ({0:+.2f} ms per minute)").format(g * 60000)
    own = [float(np.median(v)) if len(v := slopes(x, y)) else 0.0 for x, y in segs]
    e0, eg, es = deviation(segs, [0.0] * len(segs)), deviation(segs, [g] * len(segs)), deviation(segs, own)
    if e0 - eg <= (e0 - es) / 2:
        return 0.0, (
            _t("it is not the same over the whole video (per segment: ")
            + ", ".join(f"{k * 60000:+.2f}" for k in own)
            + _t(" ms per minute)")
        )
    return g, ""


EDGE_STEP = 0.25  # (s) the step of _precise_edge; past an edge, the length of each piece of _direct_tail


def _direct(x_src: np.ndarray, x_ref: np.ndarray, p: int, q: int, n: int, margin: int):
    """The two waveforms compared directly, sample by sample: the normalised correlation of n samples of the
    reference at p with the source at q, the best within ±margin samples (the same offset). None if either is
    silent (as in the windows) or out of the audio."""
    if p < 0 or p + n > len(x_ref) or q - margin < 0 or q + n + margin > len(x_src):
        return None
    ref = x_ref[p : p + n]
    seg = x_src[q - margin : q + n + margin]
    if np.std(ref) < 1e-4 or np.std(seg) < 1e-4:
        return None
    c = np.correlate(seg, ref, "valid")
    e = np.sqrt(np.convolve(seg * seg, np.ones(n), "valid")) * np.linalg.norm(ref) + 1e-12
    return float((c / e).max())


def _direct_noise(x_src, x_ref, jobs, long: int, sr: int, total: float, margin: int) -> float:
    """What _direct reaches by chance in this film, as _noise_level: pieces of EDGE_STEP spread over the film
    (the middle of the windows) compared with the source shifted far from any plausible offset (a third of the
    film); the 99th percentile (with enough of them; otherwise the highest)."""
    if not jobs:
        return 1.0
    n, shift = int(EDGE_STEP * sr), total / 3
    vals = []
    for p, cands in jobs[:: max(1, len(jobs) // NOISE_WINDOWS)]:
        c = p + long // 2
        d = cands[0][1]
        for s in (shift, -shift):
            v = _direct(x_src, x_ref, c, c - int(round((d + s) * sr)), n, margin)
            if v is not None:
                vals.append(v)
                break
    if not vals:
        return 1.0
    return float(np.quantile(vals, 0.99) if len(vals) >= 100 else max(vals))


def _direct_tail(x_src, x_ref, sr: int, A: float, t: float, limit: float, towards_end: bool, noise: float,
                 margin: int, used=()) -> float:  # fmt: skip
    """Past the edge t of the audio of a segment (towards the end or the start, up to limit), the waveforms
    compared directly (_direct) in pieces of EDGE_STEP at offset A: while each piece is above the noise of this
    comparison in the film, the edge moves past it; a silent piece does not decide and the search continues; the
    first one that does not match stops it, and so does source audio that another segment uses (used: its
    ranges in the source, in s). Returns the new edge (t if nothing matches)."""
    n, edge = int(EDGE_STEP * sr), t
    while True:
        a = t if towards_end else t - EDGE_STEP
        b = a + EDGE_STEP
        if (towards_end and b > limit + 1e-9) or (not towards_end and a < limit - 1e-9):
            break
        if any(a - A < u1 - 1e-9 and b - A > u0 + 1e-9 for u0, u1 in used):
            break
        v = _direct(x_src, x_ref, int(round(a * sr)), int(round((a - A) * sr)), n, margin)
        if v is not None and v <= noise:
            break
        t = b if towards_end else a
        if v is not None:
            edge = t
    return edge


def _noise_level(x_src, x_ref, jobs, long: int, max_lag: int, sr: int, total: float) -> float:
    """Reliability that measurements reach by chance in this film: windows spread over the film measured with
    the source shifted far from any plausible offset (a third of the film), with the same candidates as the
    real ones. The highest of them (the 99th percentile, with enough of them) is the noise level."""
    if not jobs:
        return 0.0
    shift = total / 3
    picks = jobs[:: max(1, len(jobs) // NOISE_WINDOWS)]
    wrong = []
    for p, cands in picks:
        c = (p + long / 2) / sr
        sign = 1 if c - (cands[0][1] + shift) > 0 else -1  # towards the side where the source exists
        wrong.append((p, [(j, d + sign * shift) for j, d in cands]))
    res = [r for r in measure_windows(x_src, x_ref, wrong, long, max_lag, sr, quiet=True) if r is not None]
    if not res:
        return 0.0
    rel = np.array([r[2] for r in res])
    return float(np.quantile(rel, 0.99) if len(rel) >= 100 else rel.max())


def _consensus(measurements, noise: float):
    """Offset on which several windows agree: (A, median reliability, number of windows) or None. Only the
    measurements above the noise of the film count (see _noise_level: what a wrong offset reaches by chance);
    the offset with the most reliability within ±OFFSET_TOLERANCE wins if at least two of them agree on it
    (one alone could still be chance)."""
    m = [x for x in measurements if x[2] > noise]
    if len(m) < 2:
        return None
    A = np.array([x[1] for x in m])
    F = np.array([x[2] for x in m])
    weights = np.array([F[np.abs(A - a) <= OFFSET_TOLERANCE].sum() for a in A])
    i = int(np.argmax(weights))
    group = np.abs(A - A[i]) <= OFFSET_TOLERANCE
    n = int(group.sum())
    if n < 2:
        return None
    order = np.argsort(A[group])
    accum = np.cumsum(F[group][order])
    Am = float(A[group][order][np.searchsorted(accum, accum[-1] / 2)])  # weighted median
    return Am, float(np.median(F[group])), n


def _cut_between(x_src: np.ndarray, x_ref: np.ndarray, sr: int, a, b, A1, A2):
    """Change point between two validated offsets in the reference range [a, b]: where the reference envelope
    stops resembling the source at A1 and starts resembling it at A2."""
    if b - a < 0.2:
        return (a + b) / 2
    i0, i1 = int(a * sr), int(b * sr)
    in_ = envelope(x_ref[i0:i1], sr)

    def src_env(A):
        j0 = int((a - A) * sr)
        if j0 < 0 or j0 + (i1 - i0) > len(x_src):
            return None
        return envelope(x_src[j0 : j0 + (i1 - i0)], sr)

    e1, e2 = src_env(A1), src_env(A2)
    if e1 is None or e2 is None:
        return (a + b) / 2
    m = min(len(in_), len(e1), len(e2))
    s1 = np.convolve(in_[:m] * e1[:m], np.ones(25) / 25, "same")
    s2 = np.convolve(in_[:m] * e2[:m], np.ones(25) / 25, "same")
    accum = np.concatenate([[0], np.cumsum(s1)]) + (np.sum(s2) - np.concatenate([[0], np.cumsum(s2)]))
    k = int(np.argmax(accum))
    return a + k / 100.0


def _precise_edge(
    x_src: np.ndarray, x_ref: np.ndarray, sr: int, A, start_from, until, towards_end: bool, cuts=(),
    noise: float = 0.0, same: float = 0.02, agree: int = 0,
):
    """Edge of a range that faces an unmatched range. It is validated in 2 s chunks every 0.25 s from the
    safe part towards the edge; a chunk matches if it is above the noise level of 2 s chunks in this film
    and at the same offset (less than `same` seconds away); the last chunk that still matches leaves the
    true end within its 2 s. With `agree`, a chunk below the noise level also matches when it and the `agree`
    chunks before it all find the same offset (within `same` of A and within AGREE_SPREAD of each other): quiet
    music under other sound gives each chunk a low reliability, but a wrong place does not give the same delay
    again and again; a quiet chunk that finds that offset does not count against either, and if the chunks keep
    finding it up to the edge given, the range reaches that edge. If
    there is a reference shot change there, the edge goes to that cut (edit changes are made at cuts);
    otherwise, to the middle of the chunk."""
    long = int(2 * sr)
    steps = (
        np.arange(start_from, until + 1e-9, 0.25)
        if towards_end
        else np.arange(start_from, until - 1e-9, -0.25)
    )
    last_ok = None
    failures = 0
    recent = []  # offsets found by the last chunks (for `agree`)
    to_the_end = True  # (with `agree`) no chunk after the last match went against it
    for t in steps:
        p = int((t - 2.0) * sr) if towards_end else int(t * sr)
        if p < 0 or p + long > len(x_ref):
            break
        v = _validate(x_src, x_ref, p, A, long, sr, int(same * sr))
        if v is None:  # silence: does not decide, continue
            continue
        near = v[1] > 0 and abs(v[0] - A) <= same
        recent = (recent + [v[0]])[-(agree + 1):] if near else []
        steady = agree and len(recent) == agree + 1 and max(recent) - min(recent) <= AGREE_SPREAD
        if near and (v[1] > noise or steady):
            last_ok, failures, to_the_end = t, 0, True
        elif near and agree:
            pass  # the same offset, still too quiet to tell: neither for nor against
        else:
            failures += 1
            to_the_end = False
            if failures >= 3:
                break
    if last_ok is None:
        return start_from
    if agree and to_the_end:
        return until  # the offset holds up to the previous edge
    z0, z1 = (last_ok - 2.0, last_ok) if towards_end else (last_ok, last_ok + 2.0)
    inside = [c for c in cuts if z0 <= c <= z1]
    if inside:
        medium = (z0 + z1) / 2
        return min(inside, key=lambda c: abs(c - medium))
    if last_ok == steps[-1]:
        return until  # matches up to the previous edge
    return (z0 + z1) / 2


FOUND_MIN = 2.0  # (s) shorter pieces are not searched: the waveform alone does not tell them apart
# (s) how far apart the offsets of the chunks of a found piece may be. Wider than in the rest of the program
# (half a frame): the piece is placed with one offset, and a long piece of the source can run slightly faster
# or slower than the reference (opening credits: 0.4 % in a film, 0.34 s over 90 s); one offset then stays within
# this of the exact one. Wrong offsets of repeated music (a bar or more away) remain far outside it.
FOUND_TOLERANCE = 0.2
AGREE_SPREAD = 0.1  # (s) see _precise_edge: chunks that agree on the offset this closely
FOUND_AGREE = 8  # (chunks of 0.25 s: 2 s) see _precise_edge: at the edges of a found piece


def place_unused_audio(segs: list, x_src: np.ndarray, x_ref: np.ndarray, sr: int, fps: float, cuts=()) -> list:
    """After the analysis: source audio that nothing uses, placed in the gap of the reference (where the reference
    audio plays) that lies between the same neighbours, if its waveform matches there clearly (e.g. the same
    music under opening credits that are different in each version).

    The order of the film is kept: an unused piece of the source that comes between the source audio of clips
    P and N can only go into the gap of the reference between P and N, never elsewhere even if it matches; and
    no source audio is used twice. Pieces and gaps shorter than FOUND_MIN are not searched. The match is
    looked for with 2 s chunks every 0.5 s of the gap against that part of the source, kept only if at
    least two of them agree on one offset well above the noise level of 2 s chunks of this film and no other
    offset comes close; then its edges are found as those of any range (_precise_edge)."""
    noise = float(state.run.measure_audio.get("noise_edge", 0.0))
    same = FOUND_TOLERANCE
    long = int(2 * sr)
    found, failed = [], set()  # (gap, piece) already searched without a match: not again
    for _ in range(20):  # each placement leaves new gaps and unused pieces: again, until nothing is added
        added = False
        src = sorted((g for g in segs if g.A is not None), key=lambda g: g.start)
        used = sorted((g.start - g.A, g.end - g.A) for g in src)
        total = len(x_ref) / sr
        covered, pos, gaps = sorted((g.start, g.end) for g in src), 0.0, []
        for a, b in covered:
            if a - pos >= FOUND_MIN:
                gaps.append((pos, a))
            pos = max(pos, b)
        if total - pos >= FOUND_MIN:
            gaps.append((pos, total))
        for h0, h1 in gaps:
            before = [g for g in src if g.end <= h0 + 1e-3]
            after = [g for g in src if g.start >= h1 - 1e-3]
            s_lo = (before[-1].end - before[-1].A) if before else 0.0
            s_hi = (after[0].start - after[0].A) if after else len(x_src) / sr
            pieces = [(s_lo, s_hi)]  # that part of the source, without what is used
            for u0, u1 in used:
                pieces = [x for p0, p1 in pieces for x in ((p0, min(p1, u0)), (max(p0, u1), p1)) if x[1] - x[0] > 1e-3]
            for p0, p1 in [x for x in pieces if x[1] - x[0] >= FOUND_MIN]:
                key = (round(h0, 3), round(h1, 3), round(p0, 3), round(p1, 3))
                hit = None if key in failed else _match_gap(x_src, x_ref, sr, h0, h1, p0, p1, long, noise, same)
                if hit is None:
                    failed.add(key)
                    continue
                A, c0, c1 = hit
                lo, hi = max(h0, p0 + A), min(h1, p1 + A)  # inside the gap, with its source inside the piece
                e0 = _precise_edge(x_src, x_ref, sr, A, min(max(c0 + 1.0, lo), hi), lo, False, cuts, noise, same, FOUND_AGREE)
                e1 = _precise_edge(x_src, x_ref, sr, A, max(min(c1 - 1.0, hi), lo), hi, True, cuts, noise, same, FOUND_AGREE)
                e0, e1 = max(lo, min(e0, c0)), min(hi, max(e1, c1))
                if e1 - e0 < FOUND_MIN:
                    continue
                segs.append(
                    AudioSegment(
                        e0, e1, A, measured="waveform", visual=False, confidence=noise,
                        method="unused source audio placed in its gap (waveform match, in the order of the film)",
                    )
                )  # fmt: skip
                found.append([round(float(e0), 3), round(float(e1), 3)])
                log.debug(f"  found: {e0:.2f}-{e1:.2f} s, offset {A:+.4f} s")
                added = True
                break
            if added:
                break
        if not added:
            break
    state.run.audio_found[:] = found
    if found:
        log.info(
            _t("  unused source audio placed in its gap by waveform match: {0} ranges, {1:.1f} s").format(
                len(found), sum(b - a for a, b in found)
            )
        )
    return sorted(segs, key=lambda g: g.start)


def _match_gap(x_src, x_ref, sr: int, h0, h1, p0, p1, long: int, noise: float, same: float):
    """Where the reference audio of the gap [h0, h1] matches the source piece [p0, p1]: (A, first and last time of
    the chunks that agree) or None. Each 2 s chunk of the gap (every 0.5 s) is looked for in the whole piece by
    normalized cross-correlation, at a quarter of the sample rate (enough to find where; it is fast); the
    offsets found are then checked at full rate as the program checks any offset (_validate)."""
    k = 4  # 8 kHz -> 2 kHz for the search
    a, b = int(p0 * sr), int(p1 * sr)
    piece = x_src[a : a + (b - a) // k * k].astype(np.float64).reshape(-1, k).mean(axis=1)
    lk = long // k
    if len(piece) < lk or np.std(piece) < 1e-4:
        return None
    energy = np.concatenate([[0.0], np.cumsum(piece * piece)])
    n = len(piece) - lk + 1
    m = 1 << int(np.ceil(np.log2(len(piece) + lk)))
    spec = np.fft.rfft(piece, m)  # once per piece
    win = np.sqrt(np.maximum(energy[lk:] - energy[:-lk], 1e-12))[:n]
    hits = []
    for c in np.arange(h0, h1 - 2.0 + 1e-9, 0.5):
        p = int(c * sr)
        full = x_ref[p : p + long]
        if len(full) < long or np.std(full) < 1e-4:
            continue
        ref = full.astype(np.float64).reshape(-1, k).mean(axis=1)
        corr = np.fft.irfft(spec * np.conj(np.fft.rfft(ref, m)), m)[:n]
        ncc = corr / (win * np.linalg.norm(ref))
        j = int(np.argmax(ncc))
        if ncc[j] < 0.3:
            continue
        A = c - (p0 + j * k / sr)  # reference time c is source time c - A
        v = _validate(x_src, x_ref, p, A, long, sr, int(same * sr))
        if v is not None and v[1] > noise and abs(v[0] - A) <= same:
            hits.append((v[0], c))
    if len(hits) < 2:
        return None
    groups = []
    for A, c in sorted(hits):
        if groups and A - groups[-1][-1][0] <= same:
            groups[-1].append((A, c))
        else:
            groups.append([(A, c)])
    groups.sort(key=len, reverse=True)
    best = groups[0]
    if len(best) < 2 or (len(groups) > 1 and len(groups[1]) * 2 > len(best)):
        return None  # not enough, or another offset matches almost as well (repeated music)
    A = float(np.median([x[0] for x in best]))
    cs = [x[1] for x in best]
    return A, min(cs), max(cs) + 2.0
