"""Reference shots left without picture from the source at the end of the video step: their picture is looked for
in the part of the source that no segment uses, and an offset found that way goes on in the shots next to it while
they match it as well.

1. A reference shot with picture and no source frame on it (no segment touches it) looks for its picture in the
   free source between the segment before it and the one after it: each frame of the shot points to the source
   frame most alike to it there (the small picture, at least the match threshold), and every offset they point to
   is compared over the whole shot with the careful comparison of the analysis (framing, detail, higher
   resolution: rescale._Matcher). Of those whose mean reaches the threshold of a frame, the one with the most total
   matching; within a chance level of it, the closest to the offsets of the segments next to it (the order of the
   film: a logo that the source shows twice). The shot gets a segment with that offset. E.g. a logo that the
   other version shows a little earlier, whose cuts do not fall in the same place in both versions (the shot
   matching needs them to).
2. That offset goes on in the shots next to it, one by one, while each one matches it (mean at the threshold) and
   its own offset does not beat it by more than what a wrong offset wins by chance in a shot of this film (the
   chance level of the global alignment): changing offset needs evidence, a cut alone is not enough (a cut that is
   only in one version, as the flash of a logo, does not change the offset). The shot taken leaves its segment.

The shots are those of the shot detection (cuts, dissolves and fades), the frames of a dissolve or a fade with the
shot after them. No new number: the threshold, the chance level and the comparisons are those of the rest of the
analysis. A source frame used twice is resolved afterwards as always (source_used_once)."""

from __future__ import annotations

import copy
from collections import Counter

import numpy as np

from .. import state
from ..i18n import _t
from ..log import log
from .alignment import SEARCH_SAMPLES, _best_in_range
from .reader import Video
from .rescale import _Frames, _Matcher
from .segments import Segment, _dense_samples
from .shots import Shot


def _units(reference: Video) -> list:
    """The reference shots as (first, last) frames, the frames between two shots (dissolve, fade) with the shot
    after them, the whole film covered."""
    N = len(reference)
    shots = sorted(getattr(reference, "shots", None) or [], key=lambda p: p.start)
    out, s = [], 0
    for p in shots:
        e = min(int(p.end), N - 1)
        if e >= s:
            out.append((s, e))
            s = e + 1
    if s < N:
        if out:
            out[-1] = (out[-1][0], N - 1)
        else:
            out.append((0, N - 1))
    return out


def _tc(n: int, fps: float) -> str:
    """Reference frame n as minutes:seconds:frames (as the editor shows it)."""
    f = max(1, int(round(fps)))
    return f"{n // f // 60}:{n // f % 60:02d}:{n % f:02d}"


def _carve(segments: list, s: int, e: int, ratio: float) -> list:
    """The segments without reference frames s..e (a segment across them is split in two)."""
    out = []
    for t in segments:
        n0, n1 = t.n(t.a0, ratio), t.n(t.a1, ratio)
        if n1 < s or n0 > e:
            out.append(t)
            continue
        if n0 < s:
            u = copy.copy(t)
            while u.a1 >= u.a0 and u.n(u.a1, ratio) >= s:
                u.a1 -= 1
            if u.a1 >= u.a0:
                out.append(u)
        if n1 > e:
            u = copy.copy(t)
            while u.a0 <= u.a1 and u.n(u.a0, ratio) <= e:
                u.a0 += 1
            if u.a1 >= u.a0:
                out.append(u)
    return out


def fill_unmatched_shots(segments: list, source: Video, reference: Video, ratio: float) -> list:
    """See the module description. Returns the segments (sorted by reference)."""
    NA = len(source)
    U = state.run.match_threshold - 0.10
    chance = state.run.chance_level if state.run.chance_level is not None else 1.0 - U
    units = _units(reference)
    tf, sf = _Frames(reference), _Frames(source)
    segs = sorted([t for t in segments if t.a1 >= t.a0], key=lambda t: t.n(t.a0, ratio))

    def a_of(n, d):
        return int(round((n - d) / ratio))

    def covering(n):
        for t in segs:
            if t.n(t.a0, ratio) <= n <= t.n(t.a1, ratio):
                return t
        return None

    def fine(k, d):
        """The careful comparison on frames spread over unit k at offset d (None if it falls outside the source)."""
        s, e = units[k]
        xs = [x for x in _dense_samples(Shot(s, e, "cut", "cut")) if reference.valid[x]]
        if not xs or not (0 <= a_of(s, d) and a_of(e, d) < NA):
            return None
        m = _Matcher(reference, source, tf, sf, ratio, float(d), s, 1)
        return np.array([max(m.score(x, True), 0.0) for x in xs], float)

    def empty(k):
        s, e = units[k]
        return reference.valid[s : e + 1].any() and not any(
            t.n(t.a1, ratio) >= s and t.n(t.a0, ratio) <= e for t in segs
        )

    found, taken = [], []
    fps = reference.fps
    for k in range(len(units)):
        if not empty(k):
            continue
        s, e = units[k]
        prev = [t for t in segs if t.n(t.a1, ratio) < s]
        nxt = [t for t in segs if t.n(t.a0, ratio) > e]
        lo = max(t.a1 for t in prev) + 1 if prev else 0
        hi = min(t.a0 for t in nxt) - 1 if nxt else NA - 1
        f = np.arange(s, e + 1)
        f = f[reference.valid[f]]
        if hi < lo or not len(f):
            continue
        fs = f[np.unique(np.linspace(0, len(f) - 1, min(len(f), SEARCH_SAMPLES)).round().astype(int))]
        best, top = _best_in_range(source, reference, lo, hi, fs)
        votes = Counter(
            round(float(fn - ratio * (lo + b)), 3) for fn, b, v in zip(fs, best, top) if v >= state.run.match_threshold
        )
        # every place its frames point to is compared over the whole shot (in a nearly still picture or a logo
        # that the source shows twice the votes spread); the places that match it, by their total; within a chance
        # level of the best one, the closest to the offsets of the segments next to it (the order of the film)
        near = [t.offset_frames for t in prev[-1:] + nxt[:1]]
        tried = []
        for d in votes:
            sc = fine(k, d)
            if sc is not None and sc.mean() >= U:
                tried.append((float((sc - U).sum()), d, sc))
        if not tried:
            continue
        top_gain = max(g for g, _, _ in tried)
        _, d, sc = min(
            (x for x in tried if x[0] >= top_gain - chance),
            key=lambda x: min((abs(x[1] - o) for o in near), default=0.0),
        )
        a0, a1 = max(lo, a_of(s, d)), min(hi, a_of(e, d))
        if a1 < a0:
            continue
        new = Segment(a0, a1, float(d), 1, float(sc.mean()))
        segs = sorted(segs + [new], key=lambda t: t.n(t.a0, ratio))
        found.append((k, d))
        # 2. the offset goes on in the shots next to it while they match it as well
        for step in (1, -1):
            j = k + step
            while 0 <= j < len(units):
                sj, ej = units[j]
                if not reference.valid[sj : ej + 1].any():
                    j += step  # (a black shot: it goes on through it)
                    continue
                sn = fine(j, d)
                if sn is None or sn.mean() < U:
                    break
                cur = covering((sj + ej) // 2)
                if cur is not None:
                    sc_cur = fine(j, cur.offset_frames)
                    if sc_cur is not None and float((sc_cur - sn).sum()) * reference.valid[sj : ej + 1].sum() / len(sn) > chance:
                        break  # its own offset is clearly better: the change goes here
                segs = _carve(segs, sj, ej, ratio)
                b0, b1 = a_of(sj, d), a_of(ej, d)
                if step == 1:
                    new.a1 = max(new.a1, min(NA - 1, b1))
                else:
                    new.a0 = min(new.a0, max(0, b0))
                new.shots += 1
                if new not in segs:
                    segs.append(new)
                segs = sorted(segs, key=lambda t: t.n(t.a0, ratio))
                taken.append(j)
                j += step
    if found:
        log.info(
            _t("  {0} reference shots without picture found it in the free source; {1} shots next to them go on with that offset").format(
                len(found), len(taken)
            )
        )
        for k, d in found:
            log.info(f"    {_tc(units[k][0], fps)} - {_tc(units[k][1], fps)}: {d:+g}")
    return segs
