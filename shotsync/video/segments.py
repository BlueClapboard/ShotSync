"""Visual sync segments: complete-shot verification, reframing and shots of different length."""

from __future__ import annotations

import weakref
from collections import OrderedDict
from dataclasses import dataclass

import cv2
import numpy as np

from .. import state
from ..i18n import _t
from ..log import log
from ..utils import CUT_THRESHOLD
from .reader import Video


@dataclass
class Segment:
    """Visual sync segment: a continuous run of complete shots that match in both versions (same content,
    same length, same frames) with a single offset. Source frames a0..a1; in the reference, n(a) =
    round(ratio·a + offset)."""

    a0: int
    a1: int
    offset_frames: float  # reference_frame = round(ratio * source_frame + offset)
    shots: int = 0  # complete shots included
    confidence: float = 0.0  # mean similarity of the sample frames (0-1)

    def n(self, a: int, ratio: float = None) -> int:
        """Reference frame of source frame a."""
        r = state.run.ratio if ratio is None else ratio
        return int(round(r * a + self.offset_frames))


# VIDEO ANALYSIS: segments of matching complete shots
#
# The unit is the complete reference shot (from cut to cut). With an offset d (source frame = (reference frame - d)
# / RATIO), a reference shot corresponds to a source shot if:
# 1. it has the same content: frames spread over the whole shot (one in ~6, up to 40) resemble their source
# counterparts (normalised signature: resolution, colour, contrast, grain and compression do not matter);
# 2. it has the same length and the same frames: the source has its cuts exactly where the reference ones fall
# (to the frame; with a RATIO other than 1, IVTC or an analogue source, ±1-2), and at the edges that are a
# dissolve or a fade (no exact cut frame) the picture keeps matching up to the shot's last own frame.
# The lengths of the shots detected separately in each version are not compared: a dissolve may be detected a
# few frames earlier or later in each copy, and that is not a difference in length.
#
# The reference is walked shot by shot in order. A segment grows while the next reference shot matches with the same
# offset; when it does not, the segment is closed and the next match is searched in the whole source (shots
# added, removed, replaced or reordered). A new segment requires two consecutive matching shots, or a single
# long, sharp one with no other similar candidate: this way merely similar shots are not mistaken for the same
# shot.
MIN_SHOT_START = 1.5  # s: a single-shot segment needs at least this length
SHOT_CANDIDATES = 6  # source shots tried as a possible match for each one
MIN_CHANGE = 0.12  # picture change between two consecutive frames that already counts as a cut


def _samples(p, k: int):
    """k frames spread over the shot, including the ones at the edges."""
    if p.end - p.start + 1 <= k:
        return list(range(p.start, p.end + 1))
    return sorted(set(int(round(x)) for x in np.linspace(p.start, p.end, k)))


def _dense_samples(p):
    """Frames spread over the shot (one in ~6, between 7 and 40)."""
    long = p.end - p.start + 1
    return _samples(p, int(np.clip(long // 6, 7, 40)))


class _Cuts:
    """Source cuts, to check that they fall where the reference ones do. Besides the detected cuts, a clear
    picture change between two consecutive frames also counts as a cut even if it does not reach the
    detection threshold (in a lower-quality copy a cut may fall short)."""

    def __init__(self, v: Video) -> None:
        """Sorted source cuts."""
        self.v = v
        self.c = np.array(sorted(int(x) for x in v.cuts), int)

    def near(self, f: float, tol: float) -> bool:
        """Whether there is a source cut (or a clear picture change) within tol frames of f."""
        k = np.searchsorted(self.c, f - tol)
        if k < len(self.c) and self.c[k] <= f + tol:
            return True
        for g in range(int(np.ceil(f - tol)), int(np.floor(f + tol)) + 1):
            if not (2 <= g < len(self.v)) or not self.v.valid[g]:
                continue
            h = g - 1 if self.v.valid[g - 1] else g - 2  # if the previous one is a flash, the one before
            if self.v.valid[h] and 1 - float(self.v.signatures[g] @ self.v.signatures[h]) > MIN_CHANGE:
                return True
        return False


# Reframing: one version may be zoomed in and shifted relative to the other, differently in each shot (pan &
# scan of an old transfer). When a shot does not look alike but its cuts match, the window of one image that
# corresponds to the whole of the other is searched and compared that way.
FRAMING_ZOOMS = [round(1 + 0.05 * k, 2) for k in range(11)]  # 0 % to 50 % zoom
FRAMING_POSITIONS = np.linspace(0, 1, 7)
_FRAMINGS = {}
# Signatures of every framing window of a frame (normal and detail), kept for the last frames used: the same
# reference shot is tried with several offsets (and again in the global alignment), and its frames' windows
# are the same each time. Only avoids repeating the same computation; the values are identical.
_WINDOWS = {}
WINDOW_FRAMES_KEPT = 12  # frames kept (each one: ~3 MB)


def _window_signatures(v: Video, f: int, img: np.ndarray, mode: str) -> dict:
    """{(z, fx, fy): (normal signature, detail signature)} of every framing window of frame f of v (img: its
    active area)."""
    key = (id(v), f, mode)
    owner, got = _WINDOWS.pop(key, (None, None))
    if owner is None or owner() is not v:  # not computed yet (or for another video that had the same id)
        owner, got = weakref.ref(v), {}
        keys = [(z, fx, fy) for z in FRAMING_ZOOMS[1:] for fx in FRAMING_POSITIONS for fy in FRAMING_POSITIONS]
        wins = [_window(img, z, fx, fy) for z, fx, fy in keys]
        # four windows at a time, as the channels of one image: the same resize and blur on each channel (the
        # same values as one by one, fewer calls)
        for c0 in range(0, len(wins), 4):
            sigs = _signatures_of(wins[c0 : c0 + 4], mode)
            for k, sig in enumerate(sigs):
                got[keys[c0 + k]] = sig
        while len(_WINDOWS) >= WINDOW_FRAMES_KEPT:
            _WINDOWS.pop(next(iter(_WINDOWS)))
    _WINDOWS[key] = (owner, got)  # the most recently used, last
    return got


def _image_signature(img: np.ndarray, mode: str):
    """Signature of a single image, the same as compute_signatures (returns the normalised signature and its
    norm)."""
    if mode == "center":
        h, w = img.shape
        side = min(h, w)
        oy, ox = (h - side) // 2, (w - side) // 2
        img = img[oy : oy + side, ox : ox + side]
        size = (16, 16)
    else:
        size = (24, 14)
    p = cv2.GaussianBlur(
        cv2.resize(img.astype(np.float32, copy=False), size, interpolation=cv2.INTER_AREA), (3, 3), 0
    ).ravel()
    p = p - p.mean()
    n = float(np.linalg.norm(p))
    return p / max(n, 1e-6), n


# Detail comparison: the large, smooth light differences of the image are removed (vignetting, one side
# darker, a different grade) and only the detail remains. In a nearly black image those light differences are
# all the normal signature sees, and they hide the detail (people, objects) that does match.
DETAIL_SIZE = (48, 27)
DETAIL_BLUR = 5.0  # blur (in DETAIL_SIZE pixels) that separates the smooth light from the detail


def _detail_signature(img: np.ndarray):
    """Signature of the detail of an image (normalised)."""
    p = cv2.resize(img.astype(np.float32, copy=False), DETAIL_SIZE, interpolation=cv2.INTER_AREA)  # no copy if it already is
    p = (cv2.GaussianBlur(p, (0, 0), 0.7) - cv2.GaussianBlur(p, (0, 0), DETAIL_BLUR)).ravel()
    p = p - p.mean()
    return p / max(float(np.linalg.norm(p)), 1e-6)


def _framed_signatures(v: Video, idx, enc, side: str) -> np.ndarray:
    """Signatures of frames idx of v ("a": the source, "n": the reference) with the framing enc (as in
    _framing_similarity), so they can be compared in a single matrix multiplication."""
    if enc is None:
        return v.signatures[idx]
    which, z, fx, fy = enc[:4]
    detail = len(enc) > 4 and enc[4]
    window = z != 1 and ((which == "a" and side == "n") or (which == "n" and side == "a"))
    res = []
    for f in idx:
        img = _active(v, int(f))
        if window:
            img = _window(img, z, fx, fy)
        res.append(_detail_signature(img) if detail else _image_signature(img, v.mode)[0])
    return np.array(res, np.float32)


def _active(v: Video, f: int) -> np.ndarray:
    """Active picture area of frame f, as float."""
    y0, y1, x0, x1 = v.trim
    return v.frames[f, y0:y1, x0:x1].astype(np.float32)


def _window(img: np.ndarray, z: float, fx: float, fy: float) -> np.ndarray:
    """The part of img that is visible when it is zoomed in z times, at the relative position (fx, fy)."""
    H, W = img.shape
    h, w = H / z, W / z
    oy, ox = fy * (H - h), fx * (W - w)
    M = np.float32([[w / W, 0, ox], [0, h / H, oy]])
    return cv2.warpAffine(img, M, (W, H), flags=cv2.WARP_INVERSE_MAP | cv2.INTER_LINEAR)


def _framing_similarity(source: Video, fa: int, reference: Video, fn: int, enc) -> float:
    """Like Video.sim, but with the framing enc = (zoomed version, z, fx, fy): 'a' if the source is zoomed
    in relative to the reference (a window of the reference is taken), 'n' if it is the other way round."""
    if not (0 <= fa < len(source) and 0 <= fn < len(reference)):
        return -1.0
    if not source.valid[fa] or not reference.valid[fn]:
        return 1.0 if (not source.valid[fa] and not reference.valid[fn]) else 0.0
    which, z, fx, fy = enc[:4]
    detail = len(enc) > 4 and enc[4]
    win = (z, fx, fy) if z != 1 else None
    sa = _side_signature(source, fa, win if which == "n" else None, detail)
    sb = _side_signature(reference, fn, win if which == "a" else None, detail)
    return float(sa @ sb)


# Signatures of a frame with a framing window (or none), kept for the last ones used: a shot is compared with
# several offsets and the frames of one version are the same each time. The same values, computed once.
_SIDES = OrderedDict()
SIDES_KEPT = 8000  # signatures kept (each one ~5 KB)


def _side_signature(v: Video, f: int, win, detail: bool) -> np.ndarray:
    """The signature (normal, or of the detail) of frame f of v, seen through the window win = (z, fx, fy) or
    whole (None), as _framing_similarity compares it."""
    key = (id(v), f, win, detail)
    got = _SIDES.get(key)
    if got is not None and got[0]() is v:
        _SIDES.move_to_end(key)
        return got[1]
    img = _active(v, f)
    if win is not None:
        img = _window(img, *win)
    sig = _detail_signature(img) if detail else _image_signature(img, v.mode)[0]
    _SIDES[key] = (weakref.ref(v), sig)
    if len(_SIDES) > SIDES_KEPT:
        _SIDES.popitem(last=False)
    return sig


def _unit(p: np.ndarray) -> np.ndarray:
    """p minus its mean, normalised (as _image_signature and _detail_signature do)."""
    p = p - p.mean()
    return p / max(float(np.linalg.norm(p)), 1e-6)


def _signatures_of(wins: list, mode: str) -> list:
    """(normal signature, detail signature) of each of up to four images of the same size, computed together as
    the channels of one image: the same values as _image_signature and _detail_signature one by one."""
    blk = np.stack([w.astype(np.float32, copy=False) for w in wins], axis=-1)
    if mode == "center":
        h, w = blk.shape[:2]
        side = min(h, w)
        oy, ox = (h - side) // 2, (w - side) // 2
        sq, size = np.ascontiguousarray(blk[oy : oy + side, ox : ox + side]), (16, 16)
    else:
        sq, size = blk, (24, 14)
    a = cv2.GaussianBlur(cv2.resize(sq, size, interpolation=cv2.INTER_AREA), (3, 3), 0)
    d = cv2.resize(blk, DETAIL_SIZE, interpolation=cv2.INTER_AREA)
    d = cv2.GaussianBlur(d, (0, 0), 0.7) - cv2.GaussianBlur(d, (0, 0), DETAIL_BLUR)
    if a.ndim == 2:
        a, d = a[:, :, None], d[:, :, None]
    return [
        (_unit(np.ascontiguousarray(a[:, :, k]).ravel()), _unit(np.ascontiguousarray(d[:, :, k]).ravel()))
        for k in range(len(wins))
    ]


def _shot_framing(source: Video, reference: Video, pn, d: float, a_de, samples_):
    """The framing that best matches reference shot pn with the source (offset d), searched on three frames of
    the shot. None if none improves the normal comparison."""
    key = (id(reference), pn.start, pn.end, round(d, 3))
    if key in _FRAMINGS:
        return _FRAMINGS[key]
    chosen = [
        i for i in samples_ if 0 <= int(round(a_de(i))) < len(source) and source.valid[int(round(a_de(i)))]
    ]
    chosen = (
        [chosen[k] for k in sorted({len(chosen) // 4, len(chosen) // 2, 3 * len(chosen) // 4})]
        if chosen
        else []
    )
    best = None
    if chosen:
        src_frames = [int(round(a_de(i))) for i in chosen]
        imgs = [(_active(source, fa), _active(reference, i)) for fa, i in zip(src_frames, chosen)]
        fixed_src = [_image_signature(A, source.mode)[0] for A, _ in imgs]
        fixed_ref = [_image_signature(B, reference.mode)[0] for _, B in imgs]
        base = np.mean([fa @ fn for fa, fn in zip(fixed_src, fixed_ref)])
        best = (base, None)
        det_src = [_detail_signature(A) for A, _ in imgs]
        det_ref = [_detail_signature(B) for _, B in imgs]
        # every framing (which version is zoomed in, zoom, position) compared with the normal signature and
        # with the detail only (without the large light differences: very dark images where the lighting of
        # each version differs); each window is cut once and used for both. The best is then chosen in the
        # same order as before: first the normal signature, then the detail.
        grid = [(which, z) for which in ("a", "n") for z in FRAMING_ZOOMS[1:]]

        win_ref = [_window_signatures(reference, i, B, reference.mode) for i, (_, B) in zip(chosen, imgs)]
        win_src = [_window_signatures(source, fa, A, source.mode) for fa, (A, _) in zip(src_frames, imgs)]

        def scores(wz):
            which, z = wz
            out = []
            for fx in FRAMING_POSITIONS:
                for fy in FRAMING_POSITIONS:
                    img, det = [], []
                    for k in range(len(imgs)):
                        if which == "a":
                            ws, wd = win_ref[k][(z, fx, fy)]
                            img.append(fixed_src[k] @ ws)
                            det.append(det_src[k] @ wd)
                        else:
                            ws, wd = win_src[k][(z, fx, fy)]
                            img.append(ws @ fixed_ref[k])
                            det.append(wd @ det_ref[k])
                    out.append((float(fx), float(fy), np.mean(img), np.mean(det)))
            return out

        found = [scores(wz) for wz in grid]
        for (which, z), out in zip(grid, found):
            for fx, fy, s, _ in out:
                if s > best[0]:
                    best = (s, (which, z, fx, fy))
        s = np.mean([fa @ fn for fa, fn in zip(det_src, det_ref)])
        if s > best[0]:
            best = (s, ("a", 1.0, 0.5, 0.5, True))
        for (which, z), out in zip(grid, found):
            for fx, fy, _, s in out:
                if s > best[0]:
                    best = (s, (which, z, fx, fy, True))
    enc = best[1] if best else None
    _FRAMINGS[key] = enc
    return enc


def source_cut_near(source: Video, reference: Video, pn, d: float, ratio: float, side: str):
    """Source hard cuts near one end of reference shot pn (in reference frames, with offset d): inside the first
    or last quarter of the shot or less than 1 s outside it. Used to see whether an end that is a fade or
    a dissolve in the reference is a hard cut in the source."""
    long = pn.end - pn.start + 1
    outer_margin, inner_margin = reference.fps, max(reference.fps, 0.25 * long)
    if side == "in":
        lo, hi = pn.start - outer_margin, pn.start + inner_margin
    else:
        lo, hi = pn.end + 1 - inner_margin, pn.end + 1 + outer_margin
    pos = np.asarray(source.cuts, float) * ratio + d
    return [int(round(x)) for x in pos[(pos >= lo) & (pos <= hi)]]


def verify_shot(
    source: Video,
    reference: Video,
    pn,
    d: float,
    ratio: float,
    cuts_src: _Cuts,
    extra: int = 0,
    continuation: bool = False,
    only_side: str = None,
):
    """Is reference shot pn, with offset d, a source shot with the same content, the same length and the same
    frames? Returns the mean similarity or None.

    continuation=True: it is the next shot of an open segment, at the expected position; that context
    already rules out shots that are only "similar", so slightly less similarity is accepted (different
    overlaid titles or credits on the same picture), never a different length.

    only_side="in"/"out": when a segment is extended shot by shot, the adjacent shot only needs the cut
    that joins it to the segment to match (its in point when extending forwards, its out point when
    extending backwards) and the picture to match; the other end may differ in each version (e.g. a fade
    in one and a cut in the other)."""

    def a_de(i):
        return (i - d) / ratio

    if a_de(pn.start) < -0.5 or a_de(pn.end) > len(source) - 0.5:
        return None
    tol = (0.5 if abs(ratio - 1) < 1e-6 else 1.0) + extra
    if only_side is not None:
        # the cut that joins the shot to the segment must exist and match in both versions
        kind, edge = (pn.transition_in, pn.start) if only_side == "in" else (pn.transition_out, pn.end + 1)
        if kind != "cut" or not cuts_src.near(a_de(edge), tol):
            return None
        # the other end can only differ if it is a transition in the reference (fade or dissolve): two hard cuts
        # that do not match mean shots of different length
        if (pn.transition_out if only_side == "in" else pn.transition_in) == "cut":
            return None
    # same length: cuts in the same place
    elif pn.transition_in == "cut" and not cuts_src.near(a_de(pn.start), tol):
        return None
    elif pn.transition_out == "cut" and not cuts_src.near(a_de(pn.end + 1), tol):
        return None
    # Only frames with a picture count: two black frames "match" at any offset, so they prove nothing (a fade
    # from black would match anywhere).
    samples_ = [i for i in _dense_samples(pn) if reference.valid[i]]
    if len(samples_) < min(3, pn.end - pn.start + 1):
        return None
    sims = np.array([source.sim(int(round(a_de(i))), reference, i) for i in samples_])
    media, threshold = (
        (state.run.match_threshold - 0.10, state.run.match_threshold - 0.15)
        if continuation
        else (state.run.match_threshold, state.run.match_threshold - 0.05)
    )
    enc = None
    if sims.mean() < media or np.mean(sims >= threshold) < 0.75:
        # It does not look alike, but its cuts match: it may be the same picture with another framing (a
        # zoomed-in or shifted version). The shot's framing is searched and it is compared again.
        if (
            not (only_side is not None or pn.transition_in == "cut" or pn.transition_out == "cut")
            or getattr(source, "trim", None) is None
        ):
            return None
        enc = _shot_framing(source, reference, pn, d, a_de, samples_)
        if enc is None:
            return None
        sims = np.array([_framing_similarity(source, int(round(a_de(i))), reference, i, enc) for i in samples_])
        if sims.mean() < media or np.mean(sims >= threshold) < 0.75:
            return None
    # dissolve edges: the picture must match up to the end of the shot. In a fade the edge frame is nearly
    # black and its signature says nothing: 3 frames further in are checked.
    for edge, kind, inwards in ((pn.start, pn.transition_in, 1), (pn.end, pn.transition_out, -1)):
        if only_side is not None:
            continue  # the segment side is a cut already checked; the other one may differ
        if kind in ("dissolve", "fade") and source_cut_near(
            source, reference, pn, d, ratio, "in" if inwards == 1 else "out"
        ):
            continue  # fade in the reference and hard cut in the source: that end is not compared
        if kind == "fade":
            edge = min(max(edge + 3 * inwards, pn.start), pn.end)
        if kind in ("dissolve", "fade") and reference.valid[edge]:
            fa = int(round(a_de(edge)))
            s_b = _framing_similarity(source, fa, reference, edge, enc) if enc else source.sim(fa, reference, edge)
            if s_b < threshold:
                return None
    if enc is None:
        # the normal comparison is made on a small picture (letters on black look alike there): the frames it
        # calls a match are confirmed with the detail and, if that clearly denies it, at higher resolution
        from .alignment import _vetoed

        idx = np.array(samples_)
        fa = np.array([int(round(a_de(i))) for i in samples_])
        sims = _vetoed(reference, source, idx, fa, sims, state.run.match_threshold - 0.10)
        if sims.mean() < media or np.mean(sims >= threshold) < 0.75:
            return None
    if enc is not None:
        state.run.reframed.add((pn.start, pn.end))
    return float(sims.mean())


def different_length_shots(
    segments: list, source: Video, reference: Video, ratio: float, shots_src: list, shots_ref: list, rules=None
):
    """Shots of different length: a reference shot between two segments that are already synced (with different
    offsets: if it is the same, it is an unverified range) that is clearly the same picture as a part of
    the source lying between those two segments (the part the segments do not use), even if its length
    differs or the detector did not find the same shot in the source.

    It goes whole with ONE offset (one video segment and its single audio segment): the extra frames can
    only be at the ends, split between the start and the end. Every possible split is tried, comparing
    the common frames one by one, and the one with the most matches is kept, if it matches with the same
    picture criterion as the first shot of a segment. The extra frames are left out. Whatever the
    neighbouring segments had extended into the shot is removed from them."""
    if abs(ratio - 1) > 1e-6 or not shots_src or not shots_ref:
        return segments
    T = sorted(segments, key=lambda t: t.n(t.a0, ratio))
    covered = np.zeros(len(reference), bool)
    for t in T:
        covered[max(0, t.n(t.a0, ratio)) : t.n(t.a1, ratio) + 1] = True
    matched = set().union(*[getattr(t, "matched_shots", set()) for t in T]) if T else set()
    new_items, used = [], set()
    for pn in shots_ref:
        # already matched as a whole shot by a segment, or fully covered: not a shot of different length
        if (pn.start, pn.end) in matched or covered[pn.start : pn.end + 1].all():
            continue
        prev = [t for t in T if t.n(t.a0, ratio) < pn.start]
        nxt = [t for t in T if t.n(t.a1, ratio) > pn.end]
        prev = max(prev, key=lambda t: t.n(t.a0, ratio)) if prev else None
        nxt = min(nxt, key=lambda t: t.n(t.a1, ratio)) if nxt else None
        # only between two synced segments: its source counterpart must lie between them
        if prev is None or nxt is None:
            continue
        if prev.n(prev.a1, ratio) > pn.end or nxt.n(nxt.a0, ratio) < pn.start:
            continue  # a segment crosses it completely
        # between two segments with the same offset (the same frame mapping: less than half a frame apart):
        # unverified range
        if abs(prev.offset_frames - nxt.offset_frames) < 0.5:
            continue
        g0 = min(prev.a1, pn.start - 1 - int(prev.offset_frames)) + 1
        g1 = max(nxt.a0, pn.end + 1 - int(nxt.offset_frames))
        # after a dissolve or fade, the transition frames may belong to both shots: the source shot may start
        # (or end) inside what the neighbouring segment uses
        K = max(3, int(round(reference.fps * 0.25)))
        if pn.transition_in in ("dissolve", "fade"):
            g0 -= 2 * K
        if pn.transition_out in ("dissolve", "fade"):
            g1 += 2 * K
        L_n = pn.end - pn.start + 1
        best = None
        for ia, pa in enumerate(shots_src):
            if ia in used or pa.start < g0 or pa.end >= g1:
                continue
            L_a = pa.end - pa.start + 1
            if L_a == L_n or abs(L_n - L_a) > max(2, round(0.1 * min(L_n, L_a))):
                continue  # same length: decided by the complete-shot analysis
            k = abs(L_n - L_a)
            for s_ in range(k + 1):  # s_ extra frames at the start, k - s_ at the end
                if L_n > L_a:
                    d, n0 = pn.start + s_ - pa.start, pn.start + s_
                else:
                    d, n0 = pn.start - (pa.start + s_), pn.start
                common = range(n0, n0 + min(L_n, L_a))
                for enc in (None, "search"):
                    if enc == "search":
                        mu = [i for i in _dense_samples(pn) if reference.valid[i]]
                        enc = _shot_framing(source, reference, pn, d, lambda i, d=d: i - d, mu) if mu else None
                        if enc is None:
                            break
                    vals = np.array(
                        [
                            (
                                _framing_similarity(source, f - d, reference, f, enc)
                                if enc
                                else source.sim(f - d, reference, f)
                            )
                            for f in common
                            if reference.valid[f] and source.valid[f - d]
                        ]
                    )
                    if (
                        len(vals) >= 3
                        and vals.mean() >= state.run.match_threshold
                        and np.mean(vals >= state.run.match_threshold - 0.05) >= 0.75
                    ):
                        if best is None or vals.mean() > best[0]:
                            best = (float(vals.mean()), ia, d, common[0], common[-1], k)
                        break
        if best is None and not covered[pn.start : pn.end + 1].any():
            # Last resort: a whole shot inside an unmatched range, and the detector has not found a similar
            # shot in the source (or none matches). It is searched frame by frame through the whole free part
            # of the source between the two segments, with every offset that places it, fully or partly,
            # inside it; the one with the most matches in total is kept, if it matches with the usual picture
            # criterion.
            g0, g1 = max(0, g0), min(len(source), g1)
            if g1 - g0 < 3:
                continue
            rows = np.arange(pn.start, pn.end + 1)
            cols = np.arange(g0, g1)
            val = reference.valid[rows][:, None] & source.valid[cols][None, :]

            def evaluate(enc):
                Fn = _framed_signatures(reference, rows, enc, "n")
                Fa = _framed_signatures(source, cols, enc, "a")
                M = Fn @ Fa.T
                res = []
                for d in range(pn.start - (g1 - 1), pn.end - g0 + 1):
                    r0, r1 = max(pn.start, g0 + d), min(pn.end, g1 - 1 + d)
                    if r1 - r0 + 1 < 3:
                        continue
                    rr = np.arange(r0, r1 + 1) - pn.start
                    cc = np.arange(r0, r1 + 1) - d - g0
                    ok = val[rr, cc]
                    vals = M[rr, cc][ok]
                    if (
                        len(vals) >= 3
                        and vals.mean() >= state.run.match_threshold
                        and np.mean(vals >= state.run.match_threshold - 0.05) >= 0.75
                    ):
                        res.append((float(vals.sum()), float(vals.mean()), d, r0, r1))
                return res, M

            candidates, M = evaluate(None)
            if not candidates:
                # with another framing (or comparing only the detail): the framing is searched with the offset
                # that looks most alike without correcting it
                best_d, best_s = None, -1.0
                for d in range(pn.start - (g1 - 1), pn.end - g0 + 1):
                    r0, r1 = max(pn.start, g0 + d), min(pn.end, g1 - 1 + d)
                    if r1 - r0 + 1 < 3:
                        continue
                    rr = np.arange(r0, r1 + 1) - pn.start
                    cc = np.arange(r0, r1 + 1) - d - g0
                    ok = val[rr, cc]
                    if ok.sum() >= 3 and M[rr, cc][ok].sum() > best_s:
                        best_d, best_s = d, float(M[rr, cc][ok].sum())
                mu = [i for i in _dense_samples(pn) if reference.valid[i] and g0 <= i - (best_d or 0) < g1]
                enc = (
                    _shot_framing(source, reference, pn, best_d, lambda i, d=best_d: i - d, mu)
                    if best_d is not None and mu
                    else None
                )
                if enc is None:
                    continue
                candidates, _ = evaluate(enc)
                if not candidates:
                    continue
            _, media, d, n0, n1 = max(candidates)
            best = (media, None, d, n0, n1, 0)
        if best is None:
            continue
        media, ia, d, n0, n1, _ = best
        if ia is not None:
            used.add(ia)
        k = L_n - (n1 - n0 + 1)  # reference frames left out
        excess_in = "reference"
        if k == 0 and best[1] is not None:  # the reference shot fits whole: the extra frames are in the source
            k, excess_in = best[5], "source"
        for t in T:  # remove from the neighbours whatever they had extended into the shot
            t0, t1 = t.n(t.a0, ratio), t.n(t.a1, ratio)
            if t0 < pn.start <= t1:
                t.a1 = int(pn.start - 1 - t.offset_frames)
            elif t0 <= pn.end < t1:
                t.a0 = int(pn.end + 1 - t.offset_frames)
            elif pn.start <= t0 and t1 <= pn.end:
                t.a1 = t.a0 - 1
        # Extend its ends frame by frame with the same rules as the other segments (the picture matches or
        # follows the fade, without crossing a reference cut that is not in the source), without overlapping the
        # neighbouring segments (neither their reference nor their source frames)
        if rules is not None:
            matches, in_fade, crosses = rules
            before = [u for u in T if u.a1 >= u.a0 and u.n(u.a1, ratio) < n0]
            after = [u for u in T if u.a1 >= u.a0 and u.n(u.a0, ratio) > n1]
            lim0 = max([u.n(u.a1, ratio) + 1 for u in before], default=0)
            lim1 = min([u.n(u.a0, ratio) - 1 for u in after], default=len(reference) - 1)
            o_lim0 = max([u.a1 + 1 for u in before], default=0)
            o_lim1 = min([u.a0 - 1 for u in after], default=len(source) - 1)
            f = n0 - 1
            while (
                f >= lim0 and f - d >= o_lim0 and crosses(f + 1, d) and (matches(f, d) or in_fade(f, d, -1))
            ):
                f -= 1
            g = n1 + 1
            while g <= lim1 and g - d <= o_lim1 and crosses(g, d) and (matches(g, d) or in_fade(g, d, +1)):
                g += 1
            n0, n1 = f + 1, g - 1
        t = Segment(int(n0 - d), int(n1 - d), float(d), shots=1, confidence=media)
        # (start and end of the shot in the reference, extra frames, the version they are extra in)
        t.different_length = [(pn.start, pn.end, k, excess_in)]
        new_items.append(t)
        covered[min(pn.start, n0) : max(pn.end, n1) + 1] = True
        T = sorted([u for u in T if u.a1 >= u.a0] + [t], key=lambda u: u.n(u.a0, ratio))
    if new_items:
        log.info(_t("  {0} shots of different length synced with a single offset").format(len(new_items)))
    segments = [t for t in segments if t.a1 >= t.a0]
    return sorted(segments + new_items, key=lambda t: t.n(t.a0, ratio))


def trim_segment_starts(segments: list, source: Video, reference: Video, ratio: float, shots_ref: list):
    """The start of each segment is checked frame by frame, with the normal comparison and, if it does not
    match, with the corrected framing or only the detail (as in very dark images). If the first frames do
    not match and there is an abrupt picture change in the source (a cut, seen with the normal or the
    detail comparison), whatever comes before that cut is removed."""
    if abs(ratio - 1) > 1e-6:
        return segments
    starts_list = np.array([p.start for p in shots_ref], int)
    threshold = state.run.match_threshold - 0.10

    def matches(f, d):
        fa = f - int(d)
        if not (0 <= fa < len(source)):
            return False
        if source.sim(fa, reference, f) >= threshold:
            return True
        pn = shots_ref[max(0, int(np.searchsorted(starts_list, f, side="right")) - 1)]
        mu = [i for i in _dense_samples(pn) if reference.valid[i] and 0 <= i - int(d) < len(source)]
        enc = _shot_framing(source, reference, pn, d, lambda i: i - d, mu) if mu else None
        return enc is not None and _framing_similarity(source, fa, reference, f, enc) >= threshold

    total = 0
    for t in segments:
        n0, n1 = t.n(t.a0, ratio), t.n(t.a1, ratio)
        f, new0 = n0, n0
        while f <= n1:
            fa = f - int(t.offset_frames)
            if not reference.valid[f]:
                if 0 <= fa < len(source) and not source.valid[fa]:
                    break  # black in both versions: it matches
                f += 1  # black only in the reference: undecided
                continue
            if matches(f, t.offset_frames):
                break
            f += 1
            new0 = f
        if new0 > n0 and new0 <= n1:
            # It is only removed up to an abrupt picture change in the source (a cut, seen with the normal or
            # the detail comparison): before it, the source shows other content. Without an abrupt change the
            # difference is only the fade and nothing is removed.
            d = int(t.offset_frames)
            cut = None
            for fa in range(max(1, n0 - d), min(len(source), new0 - d + 1)):
                if not (source.valid[fa] and source.valid[fa - 1]):
                    continue
                c = max(
                    1 - float(source.signatures[fa] @ source.signatures[fa - 1]),
                    1
                    - float(
                        _detail_signature(_active(source, fa)) @ _detail_signature(_active(source, fa - 1))
                    ),
                )
                if c > CUT_THRESHOLD:
                    cut = fa
            if cut is None:
                continue
            new0 = cut + d
            total += new0 - n0
            t.a0 = int(round(new0 - t.offset_frames))
    if total:
        log.info(
            _t("  {0} frames removed from the start of segments (the picture does not match)").format(total)
        )
    return segments
