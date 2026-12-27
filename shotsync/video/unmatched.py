"""Reference shots left without picture from the source at the end of the video step: their picture is looked for
in the part of the source that no segment uses, and an offset found that way goes on in the shots next to it while
they match it as well.

1. A reference shot with picture and no source frame on it (no segment touches it) looks for its picture in the
   free source between the segment before it and the one after it: each frame of the shot points to the source
   frame most alike to it there (the small picture, at least the match threshold), and every offset they point to
   is compared over the whole shot with the careful comparison of the analysis (framing, detail, higher
   resolution: rescale._Matcher). A shot that only one version shows zoomed in or shifted (this shot alone, so the
   size measured at the edge of a segment does not see it) looks less alike: its framing is measured at the offsets
   of the segments next to it (the edit goes on, only the framing changes; the same search as the shot matching,
   segments._shot_framing: which version is zoomed in, how much, where), and with that framing each of its frames
   looks for its own frame in the free source, as above. A place it points to is found thanks to the framing only
   where the shot does not match without correcting it and does with it, and only if it matches clearly better
   than every other place (by more than the chance level of the film, below): a nearly still picture, with the
   freedom of the framing, looks alike in many places; and the size and position measured precisely around that
   framing (rescale._fit_around: the fit of the comparison 4 of the extension, refined from the framing found instead
   of searched over every size, which can miss on a picture with little to hold on to, as a fire) must make most of
   its frames match at least the match threshold, as
   that fit must to be taken: the same picture zoomed in, not one that only looks alike in the small picture (titles
   made again, their lines in other places and sizes); and with that fit most of its frames must match in the detail
   as the sure frames of the film do (the detail level of the doubtful rule, video.doubtful): the same shot zoomed in
   keeps its detail, a very similar shot that is not the same one (another take) keeps almost none. In a copy whose
   sure frames do not keep more detail than a wrong place (VHS, a weak DVD) the detail cannot tell them apart, and no
   shot is placed by correcting its framing. The shot matches an offset when, on average, it reaches the
   threshold of a frame, or so does what is left without the frames at its edges that do not reach it, if that is
   most of the shot (frames that one version has at an edge and the other does not; frames that do not match in its
   middle are not left out). Of the offsets it matches, the one with the most total matching; within a chance level
   of it, the closest to the offsets of the segments next to it (the order of the film: a logo that the source shows
   twice), and of those the one that matches more. The shot gets a segment with that offset, without the frames at
   its edges that do not match it. E.g. a logo that the other version shows a little earlier, whose cuts do not
   fall in the same place in both versions (the shot matching needs them to). A shot placed with its framing
   corrected keeps that framing for the later checks (video.doubtful).
2. That offset goes on in the shots next to it (not past an edge left out in 1), one by one, while each one matches
   it (mean at the threshold) and its own offset does not beat it by more than what a wrong offset wins by chance in
   a shot of this film (the
   chance level of the global alignment): changing offset needs evidence, a cut alone is not enough (a cut that is
   only in one version, as the flash of a logo, does not change the offset). The shot taken leaves its segment.

The shots are those of the shot detection (cuts, dissolves and fades), the frames of a dissolve or a fade with the
shot after them. No new number: the threshold, the chance level and the comparisons are those of the rest of the
analysis. A source frame used twice is resolved afterwards as always (source_used_once), and the shots that are left
without picture by it (their place was another segment's) are looked for again in the free source that is left
(shotsync.main)."""

from __future__ import annotations

import copy
from collections import Counter

import numpy as np

from .. import state
from ..i18n import _t
from ..log import log
from .alignment import SEARCH_SAMPLES, _best_in_range
from .doubtful import DETAIL_PER_SHOT, _Detail, detail_level
from .reader import Video
from .rescale import _fit_around, _Frames, _Matcher, _prep
from .segments import Segment, _dense_samples, _framing_similarity, _shot_framing, _side_signature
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


def fill_unmatched_shots(segments: list, source: Video, reference: Video, ratio: float, sure=None) -> list:
    """See the module description. sure: the sure frames of this video (video.doubtful.sure_frames), for the detail
    level; without them no shot is placed by correcting its framing. Returns the segments (sorted by reference)."""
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

    def samples(k):
        s, e = units[k]
        return [x for x in _dense_samples(Shot(s, e, "cut", "cut")) if reference.valid[x]]

    def fine(k, d):
        """The careful comparison on frames spread over unit k at offset d (None if it falls outside the source)."""
        s, e = units[k]
        xs = samples(k)
        if not xs or not (0 <= a_of(s, d) and a_of(e, d) < NA):
            return None
        m = _Matcher(reference, source, tf, sf, ratio, float(d), s, 1)
        return np.array([max(m.score(x, True), 0.0) for x in xs], float)

    def framed(x, d, enc):
        """Reference frame x against its source frame at offset d with the framing enc corrected."""
        return max(_framing_similarity(source, a_of(x, d), reference, x, enc), 0.0)

    def shot_framing(k, d):
        """The corrected framing of unit k at offset d (segments._shot_framing), or None."""
        if getattr(source, "trim", None) is None or getattr(reference, "trim", None) is None:
            return None
        s, e = units[k]
        xs = samples(k)
        if not xs or not (0 <= a_of(s, d) and a_of(e, d) < NA):
            return None
        return _shot_framing(source, reference, Shot(s, e, "cut", "cut"), d, lambda i: (i - d) / ratio, xs)

    def accepted(sc):
        """The shot matches at this offset: on average at least the threshold of a frame (as always), or so does what
        is left of it without the frames at its edges that do not reach it, if that is most of the shot (frames that
        one version has at an edge of the shot and the other does not). Frames that do not match in its middle are not
        left out."""
        if sc is None or not len(sc):
            return False
        if sc.mean() >= U:
            return True
        ok = np.flatnonzero(sc >= U)
        if not len(ok):
            return False
        kept = sc[ok[0] : ok[-1] + 1]
        return 2 * len(kept) > len(sc) and kept.mean() >= U

    def framed_votes(enc, lo, hi, fs):
        """With the framing enc fixed, the free source frame (lo..hi) most alike to each frame of fs: the offsets they
        point to where it reaches the match threshold (as the votes of the normal search)."""
        which, z, fx, fy = enc[:4]
        det = len(enc) > 4 and bool(enc[4])
        win = (z, fx, fy) if z != 1 else None
        idx = np.flatnonzero(source.valid[lo : hi + 1]) + lo
        if not len(idx):
            return set()
        if (which == "n" and win is not None) or det:
            S = np.array([_side_signature(source, int(a), win if which == "n" else None, det) for a in idx])
        else:
            S = source.signatures[idx]  # the whole source frame, normal signature: the one it already has
        out = set()
        for fn in fs:
            v = S @ _side_signature(reference, int(fn), win if which == "a" else None, det)
            j = int(v.argmax())
            if v[j] >= state.run.match_threshold:
                out.add(round(float(fn - ratio * idx[j]), 3))
        return out

    def fit_confirms(d, enc, xs):
        """The size and position measured precisely around the framing found (rescale._fit_around: the fit of the
        comparison 4 of the extension, refined from that framing instead of searched over every size) make
        most of the frames that match with the framing corrected (a quarter, half and three quarters into them, as the
        search of the framing) match at least the match threshold, as that fit must to be taken: the same picture
        zoomed in or shifted, not one that only looks alike in the small picture (titles made again, with their
        lines in other places and sizes: no single zoom fits them)."""
        cand = [x for x in xs if framed(x, d, enc) >= U]
        pick = [cand[k] for k in sorted({len(cand) // 4, len(cand) // 2, 3 * len(cand) // 4})] if cand else []
        ok = 0
        for x in pick:
            ti, si = tf.get(x), sf.get(a_of(x, d))
            if ti is None or si is None or ti.std() < 1 or si.std() < 1:
                continue
            size = (ti.shape[1], ti.shape[0])
            ok += _fit_around(_prep(si, size), _prep(ti, size), enc)[0] >= state.run.match_threshold
        return 2 * ok > len(pick)

    detail = [None]

    def detail_confirms(d, enc, xs):
        """The detail of the frames that match with the framing corrected (video.doubtful: the fine picture at higher
        resolution, without the smooth light; with the size and position measured precisely around that framing on
        the frame that looks most alike through it, as the doubtful rule compares a shot placed this way) matches as
        that of the sure frames of this video: most of them reach its detail level. The same shot zoomed in keeps its
        detail; a very similar shot that is not the same one (another take, titles made again) keeps almost none. In a
        copy whose sure frames do not keep more detail than a wrong place (VHS, a weak DVD) the detail cannot tell
        them apart, and nothing is placed this way."""
        lv = detail_level(source, reference, ratio, sure) if sure is not None else None
        if lv is None or not lv[1]:
            return False
        cand = [x for x in xs if framed(x, d, enc) >= U]
        if not cand:
            return False
        if detail[0] is None:
            detail[0] = _Detail(source, reference, ratio)
        try:
            fit = detail[0].fit(max(cand, key=lambda x: framed(x, d, enc)), d, enc)
            if fit is None:
                return False
            pick = cand[:: max(1, -(-len(cand) // DETAIL_PER_SHOT))]
            vals = [v for v in (detail[0](x, d, fit) for x in pick) if v is not None]
            return 2 * sum(v >= lv[0] for v in vals) > len(vals) > 0
        finally:
            detail[0].forget()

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
        xs = samples(k)
        tried, plain = [], {}
        for d in votes:
            sc = fine(k, d)
            plain[d] = sc
            if accepted(sc):
                tried.append((float((sc - U).sum()), d, sc, None))
        # a shot that only one version shows zoomed in or shifted (this shot alone): its framing is measured at the
        # offsets of the segments next to it (the edit goes on, only the framing changes), and with that framing each
        # of its frames looks for its own frame in the free source, as in the normal search (the offset may still
        # differ from theirs: a cut a frame earlier in one version)
        fvotes = set()
        for o in dict.fromkeys(near):
            enc = shot_framing(k, o)
            if enc is not None:
                fvotes |= framed_votes(enc, lo, hi, fs)
        if fvotes:
            # every place, compared with the framing of the shot corrected at it. A place is found thanks to the
            # framing only where the shot does not match without correcting it and does with it, and only if it
            # matches clearly better than every other place (by more than what a wrong offset wins by chance in a shot
            # of this film): a nearly still picture, with the freedom of the framing, looks alike in many places
            corrected = {}
            for d in set(votes) | fvotes:
                sc = plain[d] if d in plain else fine(k, d)
                if sc is None:
                    continue
                enc = shot_framing(k, d)
                if enc is None:
                    corrected[d] = (float((sc - U).sum()), sc, None, False)
                    continue
                scf = np.maximum(sc, [framed(x, d, enc) for x in xs])
                corrected[d] = (float((scf - U).sum()), scf, enc, d in fvotes and accepted(scf) and not accepted(sc))
            for d, (g, scf, enc, by_framing) in corrected.items():
                if (
                    by_framing
                    and g - max((v[0] for o, v in corrected.items() if o != d), default=-np.inf) > chance
                    and fit_confirms(d, enc, xs)
                    and detail_confirms(d, enc, xs)
                ):
                    tried.append((g, d, scf, enc))
        if not tried:
            continue
        top_gain = max(x[0] for x in tried)
        _, d, sc, enc = min(
            (x for x in tried if x[0] >= top_gain - chance),
            key=lambda x: (min((abs(x[1] - o) for o in near), default=0.0), -x[0]),
        )
        # the frames at its edges that do not match this offset stay out (frames that one version has and the
        # other does not, where the other has already gone on to its next shot)
        s0, e0 = s, e
        for edge, step in ((s, 1), (e, -1)):
            m = _Matcher(reference, source, tf, sf, ratio, float(d), edge, step)

            def off(x, m=m):
                return (
                    reference.valid[x]
                    and m.score(x) < m.U
                    and not (enc is not None and framed(x, d, enc) >= U)
                    and not m.undecided(x)
                )

            if step == 1:
                while s0 < e0 and off(s0):
                    s0 += 1
            else:
                while e0 > s0 and off(e0):
                    e0 -= 1
        a0, a1 = max(lo, a_of(s0, d)), min(hi, a_of(e0, d))
        if a1 < a0:
            continue
        new = Segment(a0, a1, float(d), 1, float(sc.mean()))
        segs = sorted(segs + [new], key=lambda t: t.n(t.a0, ratio))
        found.append((s0, e0, d))
        if enc is not None:
            # placed thanks to correcting its framing: the later checks compare it with that framing
            state.run.reframed.add((s, e))
            state.run.shot_framings[(s, e, round(float(d), 3))] = enc
        # 2. the offset goes on in the shots next to it while they match it as well (not past an edge that has
        # just been left out: there this offset has already ended)
        for step in (1, -1):
            if (step == 1 and e0 < e) or (step == -1 and s0 > s):
                continue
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
                # the frames at its far edge that do not match at this offset (the extra ones of one version,
                # where the other has already gone on to its next shot) stay out, as when the offset changes at
                # a cut (rescale.changes_at_cuts): the shot is not filled with source frames that are not its own
                m = _Matcher(reference, source, tf, sf, ratio, float(d), sj if step == 1 else ej, step)
                while ej > sj and (lambda x: m.score(x) < m.U and not m.undecided(x))(ej if step == 1 else sj):
                    if step == 1:
                        ej -= 1
                    else:
                        sj += 1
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
        for s0, e0, d in found:
            log.info(f"    {_tc(s0, fps)} - {_tc(e0, fps)}: {d:+g}")
    return segs
