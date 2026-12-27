"""Frames added frame by frame that are doubtful for this video: they are checked with the detail.

The segments are stretched frame by frame past their whole shots (the gaps between segments, the shots of different
length, the ends of the film...) while each frame looks like its source frame at least as much as the threshold of a
frame. That threshold is the same for every video, and the small picture it looks at mostly sees where the light is:
in a good copy, a frame of the same set and lighting at another moment (another pose, another shot of the same
scene) can reach it although it is not the same frame.

What is normal depends on each video, so it is learnt from the frames the analysis is sure of: those of the shots
matched as whole shots (the same content, both cuts in their place; video.engine). A frame added frame by frame is
DOUBTFUL when it looks like its source frame less than almost all of those (below their lowest 1 %, the chance the
analysis does not take as luck: rescale.SIGNIFICANCE). It is decided shot by shot (a shot is or is not the same
shot): a reference shot reached by the stretching whose frames are mostly doubtful has a few of them compared with
the detail (the fine picture at higher resolution, without the smooth light), which must match as the detail of
the sure frames of this same video does (not below their lowest 1 %). If most of the shot is doubtful and does not
match in the detail, the shot and what was added past it go out of the segment (a gap, a difference of the edit);
otherwise the whole shot stays. A segment with no whole shot of its own (all its shots added by the other rules) has
each of its shots checked the same way, on its own. Frames with nothing to compare (black in one version) are not
doubtful. In a copy whose sure frames look alike less (VHS, a weak DVD),
the threshold of this video is lower, and nothing that already reached the threshold of a frame is doubtful.
A doubtful frame matches in the detail when its detail reaches that of the sure frames (1 %, SIGNIFICANCE), or when it
is closer to it than to what the same sure frames reach against a source frame from elsewhere in the film (a wrong
place: the highest 1 %): halfway between both. The same shot with a different grade in each version (a fire burnt
white in one) keeps most of its detail, a different shot of the same set keeps almost none. In a copy whose sure
frames do not keep more detail than a wrong place (VHS, a weak DVD) the detail decides nothing, as before.
The same rule decides whether the range between two segments with the same offset may be filled with that offset
when they are merged at the end (video.engine.merge_segments): not if a shot there is mostly doubtful at that offset
and does not match in the detail (what has nothing to compare, black or a flat picture, does not stop it).
A shot placed with its framing corrected (video.unmatched: one version shows that shot zoomed in or shifted) is
compared through that framing: the normal comparison with the window of the framing, and the detail with the size and
position of the picture measured precisely on the shot around that framing (rescale._fit_around: the fit of the
comparison 4 of the extension, refined from the framing instead of searched over every size), only where both versions
show the picture. Such a shot is only placed when its detail matches this way (video.unmatched), with the same detail
level, and never in a copy whose sure frames do not keep more detail than a wrong place.
"""

from __future__ import annotations

import copy

import numpy as np

from .. import events, state
from ..i18n import _t
from ..log import log

DETAIL_WIDTH = (
    160  # width at which the detail is compared (the frames re-read at higher resolution, active area)
)
DETAIL_BLUR = 2.0  # blur (in DETAIL_WIDTH pixels) taken away: what is left is the detail, not the light
DETAIL_SAMPLE = 100  # sure frames, spread over the film, whose detail gives the detail level of this video
DETAIL_PER_SHOT = 8  # doubtful frames of a shot, spread over it, compared with the detail


def sure_frames(segments: list, reference, ratio: float) -> np.ndarray:
    """For each reference frame, the offset at which a shot matched as a whole shot covers it (NaN: none). Taken
    right after the shot matching (video.engine), before the steps that stretch the segments."""
    sure = np.full(len(reference), np.nan)
    for t in segments:
        inter = set(map(tuple, getattr(t, "interleaved", [])))
        n0, n1 = t.n(t.a0, ratio), t.n(t.a1, ratio)
        for s, e in getattr(t, "matched_shots", set()):
            if (s, e) not in inter:
                sure[max(s, n0, 0) : min(e, n1, len(reference) - 1) + 1] = t.offset_frames
    return sure


def _similarity(source, reference, n: int, d: float, ratio: float, enc=None):
    """The normal comparison of reference frame n with its source frame at offset d (with the framing enc corrected
    too, if given: the best of both). None if there is nothing to compare."""
    a = int(round((n - d) / ratio))
    if not (0 <= n < len(reference) and 0 <= a < len(source)) or not (reference.valid[n] and source.valid[a]):
        return None  # nothing to compare: not doubtful
    v = float(reference.signatures[n] @ source.signatures[a])
    if enc is not None:
        from .segments import _framing_similarity

        v = max(v, _framing_similarity(source, a, reference, n, enc))
    return v


class _Detail:
    """The detail comparison: higher-resolution frames of both videos (rescale._Frames)."""

    def __init__(self, source, reference, ratio: float):
        from .rescale import _Frames

        self.S, self.T, self.ratio = source, reference, ratio
        self.sf, self.tf = _Frames(source), _Frames(reference)

    def fit(self, n: int, d: float, enc=None):
        """The size and position of the source picture that fit reference frame n at offset d (rescale._fit, as the
        comparison 4 of the extension; around the framing enc if given: rescale._fit_around), or None if none fits it
        well (at least the match threshold)."""
        from .rescale import _fit, _fit_around, _prep

        a = int(round((n - d) / self.ratio))
        ti, si = self.tf.get(n), self.sf.get(a)
        if ti is None or si is None or ti.std() < 1 or si.std() < 1:
            return None
        size = (ti.shape[1], ti.shape[0])
        f = _fit(_prep(si, size), _prep(ti, size)) if enc is None else _fit_around(_prep(si, size), _prep(ti, size), enc)
        return f if f[0] >= state.run.match_threshold else None

    def __call__(self, n: int, d: float, fit=None):
        import cv2

        a = int(round((n - d) / self.ratio))
        ti, si = self.tf.get(n), self.sf.get(a)
        if ti is None or si is None or ti.std() < 1 or si.std() < 1:
            return None
        w = DETAIL_WIDTH
        h = max(2, int(round(ti.shape[0] * w / ti.shape[1])))
        shown = None
        if fit is not None:
            # the source picture with the size and position that fit the reference; only what both show is compared
            # (away from the border of the source picture, which the blur of the detail would turn into an edge)
            from .rescale import _shown, _warp

            size = (ti.shape[1], ti.shape[0])
            si = _warp(cv2.resize(si, size, interpolation=cv2.INTER_AREA), fit[1], fit[2], fit[3])
            mask = cv2.resize(_shown(ti.shape, fit[1], fit[2], fit[3]).astype(np.float32), (w, h), interpolation=cv2.INTER_AREA)
            k = int(np.ceil(3 * DETAIL_BLUR))
            shown = cv2.erode((mask >= 0.999).astype(np.uint8), np.ones((2 * k + 1, 2 * k + 1), np.uint8)) > 0
            if shown.mean() < 0.25:
                return -2.0  # too little in common to compare (as rescale._ncc)
        pa = cv2.resize(ti, (w, h), interpolation=cv2.INTER_AREA)
        pb = cv2.resize(si, (w, h), interpolation=cv2.INTER_AREA)
        pa = pa - cv2.GaussianBlur(pa, (0, 0), DETAIL_BLUR)
        pb = pb - cv2.GaussianBlur(pb, (0, 0), DETAIL_BLUR)
        if shown is not None:
            pa, pb = pa[shown], pb[shown]
        pa, pb = pa - pa.mean(), pb - pb.mean()
        den = float(np.sqrt((pa * pa).sum() * (pb * pb).sum()))
        return float((pa * pb).sum() / den) if den > 1e-6 else None

    def forget(self):
        self.sf.forget()
        self.tf.forget()


def _sure_pairs(source, reference, ratio: float, sure: np.ndarray):
    """The sure frames of this video with something to compare (reference frames, their source frames)."""
    ns = np.flatnonzero(np.isfinite(sure))
    a = np.rint((ns - sure[ns]) / ratio).astype(int)
    keep = (a >= 0) & (a < len(source))
    ns, a = ns[keep], a[keep]
    keep = reference.valid[ns] & source.valid[a]
    return ns[keep], a[keep]


def detail_level(source, reference, ratio: float, sure: np.ndarray):
    """The detail level of this video (see the module description): (level, separates), where separates says whether
    its sure frames keep more detail than a wrong place (their lowest 1 % above its highest 1 %; not in a VHS or a weak
    DVD), or None without sure frames. Measured once (the same sure frames give the same level)."""
    from .rescale import SIGNIFICANCE

    ns, _ = _sure_pairs(source, reference, ratio, sure)
    if not len(ns):
        return None
    key = (id(source), id(reference), float(ratio), hash(sure.tobytes()))
    cached = state.run.detail_level
    if cached is not None and cached[0] == key:
        return cached[1]
    # sure frames spread over the film, at their place; and what the same frames reach against a source frame from
    # elsewhere in the film (a wrong place)
    detail = _Detail(source, reference, ratio)
    vals, wrong = [], []
    for k in np.linspace(0, len(ns) - 1, min(DETAIL_SAMPLE, len(ns))).astype(int):
        n, d = int(ns[k]), float(sure[ns[k]])
        v = detail(n, d)
        far = (int(round((n - d) / ratio)) + len(source) // 2) % len(source)
        w = detail(n, n - ratio * far)
        detail.forget()
        if v is not None:
            vals.append(v)
        if w is not None:
            wrong.append(w)
    right = float(np.percentile(vals, 100 * SIGNIFICANCE)) if vals else -1.0
    separates = False
    if wrong:
        # a doubtful frame matches in the detail if it is closer to the sure frames than to a wrong place (never
        # stricter than the level of the sure frames)
        high = float(np.percentile(wrong, 100 * (1 - SIGNIFICANCE)))
        separates = bool(vals) and right > high
        right = min(right, (right + high) / 2)
    state.run.detail_level = (key, (right, separates))
    return right, separates


def trim_doubtful(segments: list, source, reference, ratio: float, sure: np.ndarray) -> list:
    """Each segment, from its outermost sure frame towards each of its edges, keeps the shots added frame by frame
    up to the first one that is mostly doubtful and does not match in the detail (see the module description). In a
    segment without any whole shot of its own offset (all its shots added by the other rules: the shots without
    picture searched in the free source, the global alignment...) each shot is checked on its own, and the ones that
    are mostly doubtful and do not match in the detail go out (the segment may be left in pieces, or without frames).
    """
    from .rescale import SIGNIFICANCE

    state.run.doubtful_gap = None  # (set below, once the levels of this video are known)
    known = np.isfinite(sure)
    if not known.any():
        return segments
    # the level of the normal comparison: the sure frames of this video
    ns, a = _sure_pairs(source, reference, ratio, sure)
    if not len(ns):
        return segments
    sims = np.einsum("ij,ij->i", reference.signatures[ns], source.signatures[a])
    level = float(np.percentile(sims, 100 * SIGNIFICANCE))
    detail = None

    def detail_ok(n, d, fit=None):
        nonlocal detail
        if detail is None:
            detail = _Detail(source, reference, ratio)
        v = detail(n, d, fit)
        return v is None or v >= detail_level(source, reference, ratio, sure)[0]

    starts = np.array([p.start for p in getattr(reference, "shots", [])], int)

    def shot_end(n, step):
        """The last frame, in direction step, of the reference shot of frame n."""
        if not len(starts):
            return n
        k = int(np.searchsorted(starts, n, side="right")) - 1
        if step > 0:
            return int(starts[k + 1]) - 1 if k + 1 < len(starts) else len(reference) - 1
        return int(starts[k]) if k >= 0 else 0

    counts = {"checked": 0}

    framings = state.run.shot_framings
    fits = {}  # the size and position measured once for each shot placed with its framing corrected

    def framing_of(frames, d):
        """(key, framing) of the shot placed with its framing corrected that these frames belong to, or None."""
        if not framings or not len(frames):
            return None
        mid = frames[len(frames) // 2]
        for (s, e, dd), enc in framings.items():
            if s <= mid <= e and abs(dd - d) < 0.5:
                return (s, e, dd), enc
        return None

    def shot_out(frames, d) -> bool:
        """Are most of these frames (a reference shot, or its part in the segment) doubtful and without matching in
        the detail?"""
        nonlocal detail
        placed = framing_of(frames, d)
        enc = placed[1] if placed else None
        sims = [(f, _similarity(source, reference, f, d, ratio, enc)) for f in frames]
        comparable = [(f, v) for f, v in sims if v is not None]
        weak = [f for f, v in comparable if v < level]
        if not comparable or 2 * len(weak) <= len(comparable):
            return False
        # most of its frames are doubtful: their detail decides (a few, spread over the shot)
        fit = None
        if placed is not None:
            # with the framing it was placed with: the size and position of the picture measured on its frame that
            # looks most alike through that framing
            if placed[0] not in fits:
                if detail is None:
                    detail = _Detail(source, reference, ratio)
                fits[placed[0]] = detail.fit(max(comparable, key=lambda x: x[1])[0], d, enc)
            fit = fits[placed[0]]
        pick = weak[:: max(1, -(-len(weak) // DETAIL_PER_SHOT))]
        failed = sum(not detail_ok(f, d, fit) for f in pick)
        counts["checked"] += len(pick)
        return 2 * len(weak) * failed > len(comparable) * len(pick)

    def gap_out(n0: int, n1: int, d: float) -> bool:
        """Does the range n0..n1 of the reference (between two segments with offset d) hold a shot that, at that
        offset, is mostly doubtful and does not match in the detail? Such a range is not filled with that offset
        when the two segments are merged (video.engine.merge_segments)."""
        n = n0
        try:
            while n <= n1:
                e = min(shot_end(n, 1), n1)
                if shot_out(range(n, e + 1), d):
                    return True
                n = e + 1
            return False
        finally:
            if detail is not None:
                detail.forget()

    state.run.doubtful_gap = gap_out
    removed = shots_out = 0
    total = max(len(segments), 1)
    result = []
    for k, t in enumerate(segments):
        events.progress(_t("checking the doubtful frames added frame by frame"), k / total)
        d = t.offset_frames
        n0, n1 = t.n(t.a0, ratio), t.n(t.a1, ratio)
        own = [n for n in np.flatnonzero(known[max(n0, 0) : n1 + 1]) + max(n0, 0) if abs(sure[n] - d) < 0.5]
        if not own:
            # no whole shot of its own (all its shots were added by the other rules): each shot on its own
            kept, cur, n = [], None, n0
            while n <= n1:
                e = min(shot_end(n, 1), n1)
                if shot_out(range(n, e + 1), d):
                    shots_out += 1
                    removed += e - n + 1
                    if cur:
                        kept.append(cur)
                    cur = None
                else:
                    cur = (cur[0], e) if cur else (n, e)
                n = e + 1
            if cur:
                kept.append(cur)
            if kept == [(n0, n1)]:
                result.append(t)
            for b0, b1 in kept if kept != [(n0, n1)] else []:
                piece = copy.copy(t)
                piece.a0, piece.a1 = int(round((b0 - d) / ratio)), int(round((b1 - d) / ratio))
                result.append(piece)
            if detail is not None:
                detail.forget()
            continue
        for n, edge, step in ((own[-1] + 1, n1, 1), (own[0] - 1, n0, -1)):
            # shot by shot (the part of each reference shot added past the sure frames), from the sure frames out
            while (n - edge) * step <= 0:
                e = shot_end(n, step)
                e = min(e, edge) if step > 0 else max(e, edge)
                if shot_out(range(n, e + step, step), d):
                    # most of the shot is doubtful and does not match in the detail: the shot and what was added
                    # past it go out
                    shots_out += 1
                    if step > 0:
                        removed += n1 - n + 1
                        t.a1 = int(round((n - 1 - d) / ratio))
                    else:
                        removed += n - n0 + 1
                        t.a0 = int(round((n + 1 - d) / ratio))
                    break
                n = e + step
        result.append(t)
        if detail is not None:
            detail.forget()
    checked = counts["checked"]
    events.progress(_t("checking the doubtful frames added frame by frame"), 1.0)
    if checked:
        log.info(
            _t(
                "  shots added frame by frame with most of their frames doubtful for this video (they look like their source frame less than its sure frames, {0:.3f}): {1} doubtful frames compared with the detail; {2} shots left out ({3} frames)"
            ).format(level, checked, shots_out, removed)
        )
    return [t for t in result if t.a1 >= t.a0]
