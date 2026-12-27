"""Extension of the segments frame by frame into the gaps next to them.

Every frame next to the edge of a segment is compared with the source frame its offset gives, in this order,
stopping at the first comparison that matches:
  1. the normal comparison;
  2. the detail (edges and texture: dark or low-contrast picture);
  3. higher resolution;
  4. higher resolution correcting the size and position of the picture, in case one version is cropped or
     enlarged (e.g. the end credits of a DVD), comparing only the part of the picture both versions show. The
     size is measured once per segment edge, with a frame of the segment itself that matches, and it is only
     used when it is not the same size.
The segment grows while its frames match and stops at the first one that does not (frames that cannot be seen
to be different, black in one version or doubtful with all the comparisons, do not stop it if the picture
matches again after them). Between two segments, the
frames both could take go to the one that matches them better, and a source frame is never used twice."""

from __future__ import annotations

import functools
import subprocess

import numpy as np

from .. import state
from ..cpuuse import section
from .. import events
from ..i18n import _t
from ..log import log
from .alignment import (
    FADE_STEP,
    TRANSITION_CLEAR_MISMATCH,
    TRANSITION_MIN_CONTRAST,
    _hires_similarity,
    _mostly_black,
    hires_workers,
)
from .origin import frame_seek
from .reader import Video
from .segments import _active, _detail_signature

WIDTH = 320  # width of the frames re-read for the comparisons 3 and 4 (active area)
MIN_SCALE, MAX_SCALE = 0.5, 2.0  # sizes tried in the comparison 4: from half to double
SCALE_STEP = 1.02  # 2 % between one size and the next (then refined)
RUN = 24  # frames read in one go when one is needed (see _Frames.get)
RUN_MAX = 192  # frames read in one go at most when the frames are walked one after another (see _Frames.get)


class _Frames:
    """Frames of a video re-read at WIDTH (greyscale, active area), read in ranges and kept while needed."""

    def __init__(self, v: Video):
        self.v, self.cache, self.missing, self.last = v, {}, set(), None

    def read(self, f0: int, count: int) -> None:
        v = self.v
        f0, count = max(f0, 0), min(count, len(v) - max(f0, 0))
        # the frames already read are not read again: from the first missing one to the last missing one
        while count > 0 and (f0 in self.cache or f0 in self.missing):
            f0, count = f0 + 1, count - 1
        while count > 0 and (f0 + count - 1 in self.cache or f0 + count - 1 in self.missing):
            count -= 1
        if count <= 0 or getattr(v, "ivtc", False) or not hasattr(v, "trim"):
            return
        self.last = (f0, f0 + count)
        # half a frame before f0: ffmpeg gives the frames that start at that time or later (see _hires_read)
        # decoded on the processor, not the graphics card: for short runs, starting the card's decoder costs more than
        # decoding them (measured: 1.75x faster with 2 reads at once than the card with 8), and the frames are the same
        cmd = ["ffmpeg", "-v", "error", "-ss", f"{frame_seek(v.path, f0, v.fps):.4f}", "-i", str(v.path), "-map",
               "0:v:0", "-an", "-sn", "-frames:v", str(count), "-vf",
               f"setpts=N/FRAME_RATE/TB,format=gray,scale='trunc(iw*sar/2)*2':ih,scale={WIDTH}:-2:flags=area",
               "-f", "rawvideo", "-"]  # fmt: skip
        with section(_t("high-resolution frames (sum of the readings)")):
            r = subprocess.run(cmd, capture_output=True, check=False)
        if r.returncode != 0 or not r.stdout:
            return
        aspect = (
            v.frames.shape[1] / v.frames.shape[2]
        )  # height of the decoded frames, from the program's frames
        h = len(r.stdout) // WIDTH
        for k in range(count, 0, -1):
            if len(r.stdout) % (k * WIDTH) == 0 and abs(len(r.stdout) // (k * WIDTH) / WIDTH - aspect) < 0.2:
                h = len(r.stdout) // (k * WIDTH)
                break
        frames = np.frombuffer(r.stdout[: len(r.stdout) // (h * WIDTH) * h * WIDTH], np.uint8).reshape(
            -1, h, WIDTH
        )
        y0, y1, x0, x1 = v.trim
        sy, sx = h / v.frames.shape[1], WIDTH / v.frames.shape[2]
        for k in range(min(count, len(frames))):
            self.cache[f0 + k] = frames[k, int(y0 * sy) : int(y1 * sy), int(x0 * sx) : int(x1 * sx)].astype(
                np.float32
            )

    def get(self, f: int) -> np.ndarray | None:
        if f not in self.cache and f not in self.missing:
            # the frames next to it are usually needed too (the edges are walked frame by frame): a whole
            # block of RUN frames in one go, instead of opening and seeking the file for every frame (on a
            # hard disk, each seek in a large file costs a lot); the frames are the same either way
            # when the frames are walked one after another (the block right after or right before the last
            # one read), each read takes twice as many frames as the last one, up to RUN_MAX: fewer reads, each
            # one costs a lot before its first frame
            f0, count = f - f % RUN, RUN
            if self.last:
                a, b = self.last
                if f0 == b:  # forwards
                    count = min(2 * (b - a), RUN_MAX)
                elif f0 + RUN == a:  # backwards
                    count = min(2 * (b - a), RUN_MAX)
                    f0 = max(0, a - count)
                    count = a - f0
            self.read(f0, count)
            self.missing.update(k for k in range(f0, f0 + count) if k not in self.cache)
        return self.cache.get(f)

    def forget(self) -> None:
        self.cache, self.missing, self.last = {}, set(), None


def _prep(img: np.ndarray, size: tuple) -> np.ndarray:
    import cv2

    return cv2.GaussianBlur(cv2.resize(img, size, interpolation=cv2.INTER_AREA), (0, 0), 2.0)


def _ncc(a: np.ndarray, b: np.ndarray, mask: np.ndarray | None = None) -> float:
    """Normalised correlation of a and b (only where mask is true, if given)."""
    if mask is not None:
        if mask.mean() < 0.25:  # too little in common to compare
            return -2.0
        a, b = a[mask], b[mask]
    a, b = a - a.mean(), b - b.mean()
    return float((a * b).sum() / max(np.sqrt((a * a).sum() * (b * b).sum()), 1e-6))


@functools.lru_cache(maxsize=64)
def _shown(shape: tuple, scale: float, dx: float, dy: float) -> np.ndarray:
    """Part of the reference picture that the corrected source picture covers (what both versions show). The same
    for every frame of a gap (same size and correction): worked out once and kept (read only)."""
    m = _warp(np.ones(shape, np.float32), scale, dx, dy) > 0.99
    m.flags.writeable = False
    return m


def _warp(img: np.ndarray, scale: float, dx: float, dy: float) -> np.ndarray:
    import cv2

    h, w = img.shape
    m = np.float32([[scale, 0, (1 - scale) * w / 2 + dx], [0, scale, (1 - scale) * h / 2 + dy]])
    return cv2.warpAffine(img, m, (w, h))


def _fit(src: np.ndarray, ref: np.ndarray) -> tuple:
    """Size and position of the source picture that fit the reference best: (similarity, scale, dx, dy)."""
    import cv2

    window = cv2.createHanningWindow(ref.shape[::-1], cv2.CV_32F)

    def score(s):
        (dx, dy), _ = cv2.phaseCorrelate(_warp(src, s, 0, 0), ref, window)
        return _ncc(_warp(src, s, dx, dy), ref, _shown(ref.shape, s, dx, dy)), s, dx, dy

    best, s = (-2.0, 1.0, 0.0, 0.0), MIN_SCALE
    while s <= MAX_SCALE:
        best = max(best, score(s))
        s *= SCALE_STEP
    for s in np.linspace(best[1] / SCALE_STEP, best[1] * SCALE_STEP, 9):  # refined around the best one
        best = max(best, score(float(s)))
    return best


def _fit_around(src: np.ndarray, ref: np.ndarray, enc) -> tuple:
    """_fit, only around a framing already found (segments._shot_framing: which version is zoomed in, how much and
    where, measured on the small picture in steps): the size within two steps of the size search either side, the
    position within half a step of the framing search either side (then to the pixel). For a shot that one version
    shows zoomed in, where the search over every size and position can miss on a picture with little to hold on to
    (a fire, a smooth wall). (similarity, scale, dx, dy), as _fit."""
    from .segments import FRAMING_POSITIONS

    which, z, fx, fy = enc[:4]
    h, w = ref.shape
    if which == "a":  # the source shows a window of the reference: the source gets smaller, onto that window
        s0, mx, my = 1.0 / z, w - w / z, h - h / z
        dx0, dy0 = (fx - 0.5) * mx, (fy - 0.5) * my
    else:  # the reference shows a window of the source: the source gets bigger, that window onto the reference
        s0, mx, my = z, w * (z - 1), h * (z - 1)
        dx0, dy0 = -(fx - 0.5) * mx, -(fy - 0.5) * my
    half = 0.5 / max(len(FRAMING_POSITIONS) - 1, 1)
    rx, ry = half * mx + 1.0, half * my + 1.0

    def score(sc, dx, dy):
        return _ncc(_warp(src, sc, dx, dy), ref, _shown(ref.shape, sc, dx, dy)), sc, dx, dy

    best = score(float(s0), float(dx0), float(dy0))
    for sc in np.linspace(s0 / SCALE_STEP**2, s0 * SCALE_STEP**2, 9):
        for dx in np.arange(dx0 - rx, dx0 + rx + 1e-9, 2.0):
            for dy in np.arange(dy0 - ry, dy0 + ry + 1e-9, 2.0):
                best = max(best, score(float(sc), float(dx), float(dy)))
    _, sc, bx, by = best
    for dx in (bx - 1.0, bx, bx + 1.0):
        for dy in (by - 1.0, by, by + 1.0):
            best = max(best, score(sc, dx, dy))
    return best


class _Matcher:
    """The comparisons 1-4 (see the module description) for one segment edge, at one offset."""

    def __init__(self, reference, source, tf: _Frames, sf: _Frames, ratio, d, edge, inward):
        self.T, self.S, self.tf, self.sf, self.ratio, self.d = reference, source, tf, sf, ratio, d
        self.U = state.run.match_threshold - 0.10  # threshold of a frame (as in the frame-by-frame alignment)
        self.fit = None
        self.zone = None  # (lo, hi): the free source frames where the frame could be (see matches_nothing)
        self._nothing = {}  # (frame, zone) -> matches_nothing, computed once
        self._scores = {}  # (frame, full) -> score, and (frame, zone) -> undecided: the same comparison is not
        self._undecided = {}  # repeated (matches_beyond looks ahead again from each frame)
        self.edge, self.inward = (
            edge,
            inward,
        )  # the edge frame of the segment, and the direction of its inside

    def a(self, n: int) -> int:
        return int(round((n - self.d) / self.ratio))

    def _match_frame(self) -> int | None:
        """A frame of the segment near its edge, with picture in both versions, that matches (to measure the
        size): the closest one within 2 seconds."""
        T, S = self.T, self.S
        for k in range(int(2 * T.fps)):
            n = self.edge + self.inward * k
            a = self.a(n)
            if 0 <= n < len(T) and 0 <= a < len(S) and T.valid[n] and S.valid[a] and S.sim(a, T, n) >= self.U:
                return n
        return None

    def _scale(self):
        if self.fit is None:
            self.fit = False
            n = self._match_frame()
            if n is None:
                return self.fit
            ti, si = self.tf.get(n), self.sf.get(self.a(n))
            if ti is not None and si is not None:
                size = (ti.shape[1], ti.shape[0])
                f = _fit(_prep(si, size), _prep(ti, size))
                if f[0] >= state.run.match_threshold and abs(np.log(f[1])) >= np.log(SCALE_STEP):
                    self.fit = f  # another size fits that frame well
        return self.fit

    def undecided(self, n: int) -> bool:
        """Reference frame n does not match, but it cannot be seen to be different either: black in one version
        and a picture in the other (see score), a picture with nothing to compare (nearly flat), or one that
        even with all the comparisons stays doubtful (not clearly below the threshold, as in the frame-by-frame
        alignment: very dark, degraded...), or one that looks like no source frame of the free zone, while its own
        source frame at this offset looks like it more than chance would give (matches_nothing: e.g. an empty
        title frame, thin lines that the other version shows blurred). It neither proves nor disproves the
        offset."""
        key = (n, self.zone)
        if key not in self._undecided:
            self._undecided[key] = self._undecided_now(n)
        return self._undecided[key]

    def _undecided_now(self, n: int) -> bool:
        T, S, a = self.T, self.S, self.a(n)
        if not (0 <= a < len(S) and 0 <= n < len(T)):
            return False
        if T.valid[n] != S.valid[a]:
            return self.score(n) < self.U
        if not T.valid[n]:
            return False  # black in both: it matches
        if _active(T, n).std() < TRANSITION_MIN_CONTRAST or _active(S, a).std() < TRANSITION_MIN_CONTRAST:
            return self.score(n) < self.U
        s = self.score(n, True)
        return self.U - TRANSITION_CLEAR_MISMATCH <= s < self.U or (s < self.U and self.matches_nothing(n))

    def matches_nothing(self, n: int) -> bool:
        """Reference frame n looks like no source frame of the free zone (the normal comparison), but its own
        source frame at this offset looks like it more than chance would give: among the most alike of the whole
        source (no more than SIGNIFICANCE of its frames, CHANCE_SAMPLE of them spread over the film, look like it
        more) with the normal comparison or with the detail one (each against chance in its own comparison: the
        detail tells thin lines apart where the normal one sees only the background). It is no proof
        against this offset, nor for any other. A replaced picture (another shot, same length) is not: its own
        source frame looks like it no more than any frame taken at random. Without a zone: False."""
        if self.zone is None:
            return False
        key = (n, self.zone)
        if key not in self._nothing:
            lo, hi = max(self.zone[0], 0), min(self.zone[1], len(self.S) - 1)
            S, T = self.S, self.T
            ok = S.valid[lo : hi + 1] if hi >= lo else np.zeros(0, bool)
            sims = S.signatures[lo : hi + 1][ok] @ T.signatures[n] if ok.any() else np.zeros(0, np.float32)
            a = self.a(n)
            if not (len(sims) and 0 <= a < len(S) and S.valid[a] and T.valid[n]):
                self._nothing[key] = False
            else:
                every, sig, det = _chance_sample(S)
                dn = _detail_signature(_active(T, n))
                own_n, own_d = float(S.signatures[a] @ T.signatures[n]), float(_detail_signature(_active(S, a)) @ dn)
                limit = SIGNIFICANCE * len(every)
                beyond_chance = (np.count_nonzero(sig @ T.signatures[n] > own_n) <= limit
                                 or np.count_nonzero(det @ dn > own_d) <= limit)  # fmt: skip
                self._nothing[key] = float(sims.max()) < self.U and bool(beyond_chance)
        return self._nothing[key]

    def matches_beyond(self, n: int, step: int) -> bool:
        """Going from frame n in direction step, past the frames with nothing to compare: does the first frame
        that can be compared match at this offset? (The picture goes on at this offset after a black in one
        version, so those frames belong to the segment: a person would keep the same offset through them.)"""
        k = n + step
        while self.undecided(k):
            k += step
        a = self.a(k)
        return 0 <= a < len(self.S) and 0 <= k < len(self.T) and self.score(k) >= self.U

    def score(self, n: int, full: bool = False) -> float:
        """Similarity of reference frame n with its source frame (-2 if there is none): the first comparison that
        matches, or with full=True the best of all of them (to compare two offsets on equal terms). Computed
        once per frame (the same result: it only depends on the frame and this offset)."""
        key = (n, full)
        if key not in self._scores:
            self._scores[key] = self._score(n, full)
        return self._scores[key]

    def _score(self, n: int, full: bool = False) -> float:
        T, S, a = self.T, self.S, self.a(n)
        if not (0 <= a < len(S) and 0 <= n < len(T)):
            return -2.0
        s = S.sim(a, T, n)  # 1. normal (black in both: 1; black in only one: 0)
        if T.valid[n] != S.valid[a]:
            # black in only one version: it matches only if the other is black too (only grain: no brighter than
            # this black, or than the black right next to it in its own video); a picture against black, even
            # one fading out, is no proof that it is the same frame
            v, x = (T, n) if T.valid[n] else (S, a)  # the version with picture, and its frame
            flat = (
                T.frames[n].mean() if v is S else S.frames[a].mean()
            )  # brightness of the black of the other
            own = [
                y for y in (x - 1, x + 1) if 0 <= y < len(v) and not v.valid[y]
            ]  # its own black next to it
            bright = v.frames[x].mean()
            black_too = bright <= flat + FADE_STEP or any(
                bright <= v.frames[y].mean() + FADE_STEP for y in own
            )
            return self.U if black_too else s
        if not T.valid[n]:
            return s
        det = float(_detail_signature(_active(T, n)) @ _detail_signature(_active(S, a)))
        if (
            s >= self.U
            and det < self.U - TRANSITION_CLEAR_MISMATCH
            and (_mostly_black(T)[n] or _mostly_black(S)[a])
        ):
            # the normal comparison (small picture: letters on black look alike) says it matches but the detail
            # clearly denies it, in a frame with little content (mostly black): the higher resolution decides
            ti, si = self.tf.get(n), self.sf.get(a)
            if (
                ti is not None
                and si is not None
                and ti.std() >= TRANSITION_MIN_CONTRAST
                and si.std() >= TRANSITION_MIN_CONTRAST
                and _hires_similarity(ti, si) < self.U
            ):
                s = max(det, _hires_similarity(ti, si))
        if s >= self.U and not full:
            return s
        s = max(s, det)  # 2. detail
        if s >= self.U and not full:
            return s
        ti, si = self.tf.get(n), self.sf.get(a)
        if ti is None or si is None:
            return s
        s = max(s, _hires_similarity(ti, si))  # 3. higher resolution
        if s >= self.U and not full:
            return s
        fit = self._scale()
        if fit:  # 4. correcting the size and position
            size = (ti.shape[1], ti.shape[0])
            shown = _shown((size[1], size[0]), fit[1], fit[2], fit[3])  # only what both versions show
            s = max(s, _ncc(_warp(_prep(si, size), fit[1], fit[2], fit[3]), _prep(ti, size), shown))
        return s


GAP_PARALLEL_MAX = 500  # gaps up to this many frames are extended several at a time (bigger ones, one by one)


def extend_segments(segments: list, source: Video, reference: Video, ratio: float) -> list:
    """See the module description. Returns the segments, extended where their frames match.

    Each gap only moves the end of the segment on its left and the start of the one on its right, which no
    other gap touches, so the gaps are independent: several are extended at the same time (each reading
    its frames with its own ffmpeg), with the same result as one after another."""
    if not segments:
        return segments
    from concurrent.futures import ThreadPoolExecutor



    segs = sorted([t for t in segments if t.a1 >= t.a0], key=lambda t: t.n(t.a0, ratio))
    gaps = range(len(segs) + 1)
    size = {}
    for k in gaps:
        L = segs[k - 1] if k > 0 else None
        R = segs[k] if k < len(segs) else None
        size[k] = (R.n(R.a0, ratio) if R else len(reference)) - (L.n(L.a1, ratio) + 1 if L else 0)
    # how far each segment may be trimmed from each side (half of it): the two gaps next to a segment are
    # processed at the same time, each one trimming one side
    mid = {id(t): (t.a0 + t.a1) // 2 for t in segs}
    small = [k for k in gaps if size[k] <= GAP_PARALLEL_MAX]
    big = [k for k in gaps if size[k] > GAP_PARALLEL_MAX]  # one at a time: their frames take more memory
    import threading

    done, lock, total = [0], threading.Lock(), max(len(small) + len(big), 1)

    def work(k):
        r = _extend_gap(k, segs, source, reference, ratio, mid)
        with lock:
            done[0] += 1
            events.progress(_t("extending the segments"), done[0] / total)
        return r

    with ThreadPoolExecutor(hires_workers()) as pool:
        results = list(pool.map(work, small))
    results += [work(k) for k in big]
    added, trimmed = sum(r[0] for r in results), sum(r[1] for r in results)
    if trimmed:
        log.info(
            _t(
                "  {0} frames removed from the edges of the segments: they do not match frame by frame"
            ).format(trimmed)
        )
    if added:
        log.info(_t("  {0} frames added to the edges of the segments comparing frame by frame").format(added))
    return [t for t in segs if t.a1 >= t.a0]


def _trim_edges(L, R, source: Video, reference: Video, ratio: float, mid: dict, tf, sf) -> int:
    """A segment starts and ends on a frame that really matches (the same comparisons 1-4 as the
    extension): frames at its edges that do not (e.g. black in one version against a picture fading in in
    the other: neutral inside a segment, but no evidence at its edge) are taken out, up to half the segment.
    Then, if the end of L and the start of R use the same source frames, each one goes to the segment where it
    matches better and none is used twice; what is left without source is a gap. Returns the frames taken
    out."""
    removed = 0
    # frames with nothing to compare (black in one version) stay when, past them, the picture matches again at
    # the same offset: the segment goes on through them
    if L:
        m = _Matcher(reference, source, tf, sf, ratio, L.offset_frames, L.n(L.a1, ratio), -1)
        while L.a1 > mid[id(L)] and m.score(L.n(L.a1, ratio)) < m.U:
            n = L.n(L.a1, ratio)
            if m.undecided(n) and m.matches_beyond(n, 1):
                break
            L.a1 -= 1
            removed += 1
    if R:
        m = _Matcher(reference, source, tf, sf, ratio, R.offset_frames, R.n(R.a0, ratio), 1)
        while R.a0 <= mid[id(R)] and m.score(R.n(R.a0, ratio)) < m.U:
            n = R.n(R.a0, ratio)
            if m.undecided(n) and m.matches_beyond(n, -1):
                break
            R.a0 += 1
            removed += 1
    if L and R and L.a0 < R.a0 <= L.a1 < R.a1:  # the same source frames at the end of L and the start of R
        mL = _Matcher(reference, source, tf, sf, ratio, L.offset_frames, L.n(L.a1, ratio), -1)
        mR = _Matcher(reference, source, tf, sf, ratio, R.offset_frames, R.n(R.a0, ratio), 1)
        shared = range(R.a0, L.a1 + 1)
        sL = {a: mL.score(L.n(a, ratio), True) for a in shared}
        sR = {a: mR.score(R.n(a, ratio), True) for a in shared}
        best = None
        for cut in range(R.a0 - 1, L.a1 + 1):  # L keeps up to cut, R from cut + 1
            total = sum(sL[a] for a in shared if a <= cut) + sum(sR[a] for a in shared if a > cut)
            if best is None or total > best[0]:
                best = (total, cut)
        cut = best[1]
        before = L.a1 - R.a0
        L.a1, R.a0 = max(cut, mid[id(L)]), min(cut + 1, mid[id(R)] + 1)
        removed += before - (L.a1 - R.a0)
    return removed


def _extend_gap(k: int, segs: list, source: Video, reference: Video, ratio: float, mid: dict) -> int:
    """Extends into gap k (between segs[k-1] and segs[k]) the segments on both sides, after taking out of
    their edges the frames that do not match (_trim_edges). Returns (frames added, frames taken out)."""
    from concurrent.futures import ThreadPoolExecutor

    L = segs[k - 1] if k > 0 else None
    R = segs[k] if k < len(segs) else None
    removed = _trim_edges(L, R, source, reference, ratio, mid, _Frames(reference), _Frames(source))
    g0 = L.n(L.a1, ratio) + 1 if L else 0  # reference frames of the gap: g0 .. g1
    g1 = R.n(R.a0, ratio) - 1 if R else len(reference) - 1
    if g1 < g0:
        return 0, removed
    a_lo = L.a1 + 1 if L else 0  # source frames free for the gap: a_lo .. a_hi
    a_hi = R.a0 - 1 if R else len(source) - 1
    if a_hi < a_lo:
        return 0, removed
    tf, sf = _Frames(reference), _Frames(source)
    mL = _Matcher(reference, source, tf, sf, ratio, L.offset_frames, g0 - 1, -1) if L else None
    mR = _Matcher(reference, source, tf, sf, ratio, R.offset_frames, g1 + 1, 1) if R else None
    for m in (mL, mR):
        if m is not None:
            m.zone = (a_lo, a_hi)  # the free source frames of the gap
    loaded = [False]

    def load():  # the gap continues past its first frames: all its frames are read in one go (both at once)
        if not loaded[0]:
            loaded[0] = True
            with ThreadPoolExecutor(2) as pool:
                list(
                    pool.map(
                        lambda x: x[0].read(*x[1:]), ((tf, g0, g1 - g0 + 1), (sf, a_lo, a_hi - a_lo + 1))
                    )
                )

    # each side: its run of matching frames from its edge (with a free source frame)
    # (frames with nothing to compare do not stop it: they are taken only if the picture matches again after
    # them)
    sL, sR = {}, {}
    if mL:
        n, pending = g0, []
        while n <= g1 and a_lo <= mL.a(n) <= a_hi:
            if n - g0 == 2:
                load()
            s = mL.score(n)
            if s < mL.U:
                if not mL.undecided(n):
                    break
                pending.append(n)
            else:
                sL.update({p: 0.0 for p in pending})
                pending = []
                sL[n] = s
            n += 1
        # stopped by the gap's end (the source frames after it are the other segment's): the frames with
        # nothing to compare are still taken if the picture matches at this offset right after them
        if pending and mL.matches_beyond(pending[-1], 1):
            sL.update({p: 0.0 for p in pending})
    if mR:
        n, pending = g1, []
        while n >= g0 and a_lo <= mR.a(n) <= a_hi:
            if g1 - n == 2:
                load()
            s = mR.score(n)
            if s < mR.U:
                if not mR.undecided(n):
                    break
                pending.append(n)
            else:
                sR.update({p: 0.0 for p in pending})
                pending = []
                sR[n] = s
            n -= 1
        if pending and mR.matches_beyond(pending[-1], -1):
            sR.update({p: 0.0 for p in pending})
    # where both could take the same frames: the split that gives each frame to the better one
    endL = max(sL) if sL else g0 - 1
    startR = min(sR) if sR else g1 + 1
    if endL >= startR:
        load()
        for n in range(startR, endL + 1):  # the frames both could take: all the comparisons, for both
            sL[n], sR[n] = mL.score(n, True), mR.score(n, True)
        best = None
        for m in range(startR - 1, endL + 1):  # left up to m, right from m + 1
            total = sum(sL.get(n, 0) for n in range(startR, m + 1)) + sum(
                sR.get(n, 0) for n in range(m + 1, endL + 1)
            )
            if best is None or total > best[0]:
                best = (total, m)
        endL, startR = best[1], best[1] + 1
    # never the same source frame twice
    while L and R and endL >= g0 and startR <= g1 and mL.a(endL) >= mR.a(startR):
        if sL.get(endL, 0) <= sR.get(startR, 0):
            endL -= 1
        else:
            startR += 1
    added = 0
    if L and endL >= g0:
        L.a1 = mL.a(endL)
        added += endL - g0 + 1
    if R and startR <= g1:
        R.a0 = mR.a(startR)
        added += g1 - startR + 1
    return added, removed


def continue_offsets(segments: list, source: Video, reference: Video, ratio: float) -> list:
    """A segment keeps its offset while its picture keeps matching, as a person comparing the two versions
    would do: the offset only changes where the picture stops matching at the current one.

    Walking the film from the start, each segment is continued frame by frame (the comparisons 1-4 of this
    module) past its end, over the gap and over the next segments, while its frames keep matching at ITS
    offset. A next segment with another offset whose picture also matches at the current offset is not a
    change (e.g. slowly scrolling credits, where a frame looks almost the same as the next one and another
    offset can score a little higher by chance): the current segment takes its frames. The next segment only
    starts where the current offset stops matching. A source frame is never used twice.

    Then the same backwards (_continue_back): each segment goes on before its start while its picture matches,
    and a frame that another segment has is taken only where it looks more like the reference at this offset:
    each source frame goes where it looks most like the reference (e.g. titles with the same frame and
    background, where a short segment took the frames of another title that the right segment needs)."""
    segs = sorted([t for t in segments if t.a1 >= t.a0], key=lambda t: t.n(t.a0, ratio))
    out, joined, moved = [], 0, 0
    total = max(len(segs), 1)
    while segs:
        events.progress(_t("continuing the offsets of the segments"), 1 - len(segs) / total)
        L = segs.pop(0)
        if not segs or all(abs(t.offset_frames - L.offset_frames) < 1e-6 for t in segs[:1]):
            out.append(L)
            continue
        tf, sf = _Frames(reference), _Frames(source)
        m = _Matcher(reference, source, tf, sf, ratio, L.offset_frames, L.n(L.a1, ratio), -1)
        # source frames that the continuation must not take: those of the segments already decided and of the
        # ones it has not reached
        used = [(t.a0, t.a1) for t in out]

        def free(a, n):
            if any(a0 <= a <= a1 for a0, a1 in used):
                return False
            return not any(a0 <= a <= a1 for t in segs if t.n(t.a0, ratio) > n for a0, a1 in [(t.a0, t.a1)])

        end_before = L.n(L.a1, ratio)
        n = end_before + 1
        last = None
        # the free source zone after L: up to the next segment in the source
        m.zone = (L.a1 + 1, min([t.a0 for t in segs + out if t.a0 > L.a1], default=len(source)) - 1)
        while n < len(reference):
            a = m.a(n)
            if not (L.a1 < a < len(source)) or not free(a, n):
                break
            if m.score(n) < m.U and not (m.undecided(n) and m.matches_beyond(n, 1)):
                break  # it does not match (a frame with nothing to compare is passed if the picture matches past it)
            last = n
            n += 1
        if last is None or last < segs[0].n(segs[0].a0, ratio):
            out.append(L)  # it stops before the next segment: that one is a real change
            continue
        L.a1 = m.a(last)
        while segs and segs[0].n(segs[0].a1, ratio) <= last:  # completely inside the continuation
            joined += 1
            L.shots += segs.pop(0).shots
        if segs and segs[0].n(segs[0].a0, ratio) <= last:
            # partly: from the start of R up to where L stops matching, both offsets match (e.g. a nearly still
            # shot); where the change really is, is decided by looking closer (see _change_point)
            R = segs[0]
            z0 = max(R.n(R.a0, ratio), end_before + 1)
            mR = _Matcher(reference, source, tf, sf, ratio, R.offset_frames, R.n(R.a0, ratio), 1)
            cut = _change_point(m, mR, z0, last)
            L.a1 = m.a(max(cut - 1, end_before))  # it never ends before where it already ended
            if cut <= last:
                moved += 1
            while R.a0 <= R.a1 and (R.n(R.a0, ratio) < cut or L.a0 <= R.a0 <= L.a1):
                R.a0 += 1
            if R.a0 > R.a1:
                segs.pop(0)
                joined += 1
            else:
                out.append(L)  # the change is decided: L ends here and R goes on
                tf.forget()
                sf.forget()
                continue
        segs.insert(0, L)  # L may still continue over the following ones
        tf.forget()
        sf.forget()
    if joined:
        log.info(
            _t(
                "  {0} segments joined to the previous one: their picture keeps matching at its offset"
            ).format(joined)
        )
    if moved:
        log.info(
            _t(
                "  {0} offset changes placed by looking closer where both offsets matched (nearly still picture)"
            ).format(moved)
        )
    return _continue_back(out, source, reference, ratio)


def _continue_back(segments: list, source: Video, reference: Video, ratio: float) -> list:
    """Walking the film from the end, each segment is continued frame by frame before its start (the comparisons
    1-4 of this module) while its frames match at its offset. Over a frame that a segment before it has (its
    reference frame, or its source frame placed elsewhere), it goes on only where that frame looks MORE like the
    reference at its offset than where the other one puts it (all the comparisons, on equal terms); the other
    one loses it from its edge, and disappears if it loses all. It stops at the first frame that does not
    match, or that the other one places better: each source frame goes where it looks most like the reference.
    A source frame is never used twice."""
    segs = sorted([t for t in segments if t.a1 >= t.a0], key=lambda t: t.n(t.a0, ratio))
    if len(segs) < 2:
        return segs
    taken = removed = 0
    k = len(segs) - 1
    while k >= 0:
        events.progress(_t("continuing the offsets of the segments"), 1 - k / len(segs))
        R = segs[k]
        tf, sf = _Frames(reference), _Frames(source)
        mR = _Matcher(reference, source, tf, sf, ratio, R.offset_frames, R.n(R.a0, ratio), 1)
        others = {}  # matcher of a segment before, made when needed

        def matcher(L):
            if id(L) not in others:
                others[id(L)] = _Matcher(reference, source, tf, sf, ratio, L.offset_frames, L.n(L.a1, ratio), -1)
            return others[id(L)]

        after = segs[k + 1 :]
        n = R.n(R.a0, ratio) - 1
        checked = set()  # (the reference shots already judged as a whole)
        while n >= 0:
            a = mR.a(n)
            if not (0 <= a < R.a0) or any(t.a0 <= a <= t.a1 for t in after):
                break
            # the free source zone before R: down to the segment before it in the source
            mR.zone = (max([t.a1 for t in segs[:k] if t.a0 <= t.a1 < R.a0], default=-1) + 1, R.a0 - 1)
            shot = _shot_of(reference, n)
            if shot not in checked:
                checked.add(shot)
                if _shot_elsewhere(mR, shot, n):
                    break  # the reference shot it reaches goes better with another offset of the free zone
            s = mR.score(n)
            if s < mR.U and not (mR.undecided(n) and mR.matches_beyond(n, -1)):
                break  # it does not match (a frame with nothing to compare is passed if the picture matches past it)
            # the segments before that have this reference frame or this source frame: only from their edge
            # (the end), and only where this offset places the frame better
            rivals = [L for L in segs[:k]
                      if L.a1 >= L.a0 and (L.n(L.a0, ratio) <= n <= L.n(L.a1, ratio) or L.a0 <= a <= L.a1)]  # fmt: skip
            if rivals:
                if len(rivals) > 1 or not (rivals[0].n(rivals[0].a1, ratio) == n or rivals[0].a1 == a):
                    break  # inside another segment, not at its edge: it would have to be cut in two
                won = _takes_shot(R, rivals[0], mR, matcher(rivals[0]), n, reference, ratio)
                if won is None:
                    break  # the other offset is as good or better on its whole shot: it keeps it
                new_a0, L_a1 = won
                others_ = [t for t in segs if t is not R and t is not rivals[0]]
                if any(t.a0 <= x <= t.a1 or t.n(t.a0, ratio) <= R.n(x, ratio) <= t.n(t.a1, ratio)
                       for x in range(new_a0, R.a0) for t in others_):  # fmt: skip
                    break  # those frames are also another segment's
                taken += rivals[0].a1 - L_a1
                rivals[0].a1 = L_a1
                R.a0 = new_a0
                n = R.n(R.a0, ratio) - 1
                continue
            R.a0 = a
            n = R.n(R.a0, ratio) - 1
        tf.forget()
        sf.forget()
        before = len(segs)
        segs = [t for t in segs if t.a1 >= t.a0]
        removed += before - len(segs)
        k = next(i for i, t in enumerate(segs) if t is R) - 1  # (R only grows: it is still there)
    if taken:
        log.info(
            _t(
                "  {0} frames taken by the segment after them going backwards: they look more like the reference at its offset ({1} segments left without frames)"
            ).format(taken, removed)
        )
    return sort_segments_ref(segs, ratio)


def _shot_of(reference: Video, n: int) -> tuple:
    """The reference shot of frame n, from cut to cut (first and last frame)."""
    cuts = np.asarray(reference.cuts if reference.cuts is not None else [], int)
    i = int(np.searchsorted(cuts, n, side="right"))
    return (int(cuts[i - 1]) if i > 0 else 0), (int(cuts[i]) if i < len(cuts) else len(reference)) - 1


def _shot_elsewhere(m: _Matcher, shot: tuple, n: int) -> bool:
    """Going backwards, the segment of matcher m reaches the reference shot `shot` (up to frame n, the part it
    would take): does that part go better with another offset of the free zone (m.zone), as the matching of
    shots judges a shot (a shot is not split)? The other offset is the one most of its frames point to (each
    frame with picture: the offset of the free source frame most alike to it); it goes there if its frames
    look more like the reference at that offset than at this one, with a mean at the threshold (all the
    comparisons). E.g. a logo that the other version shows a little earlier: the segment does not take it.
    A shot whose frames point everywhere (empty title cards, stills alike all over) has no other place."""
    T, S = m.T, m.S
    if m.zone is None:
        return False
    lo, hi = max(m.zone[0], 0), min(m.zone[1], len(S) - 1)
    xs = [x for x in range(shot[0], n + 1) if T.valid[x]]
    if hi < lo or not xs:
        return False
    zs = np.arange(lo, hi + 1)
    zs = zs[S.valid[lo : hi + 1]]
    if not len(zs):
        return False
    best = zs[np.argmax(S.signatures[zs] @ T.signatures[xs].T, axis=0)]
    offsets, votes = np.unique(np.round(np.asarray(xs) - m.ratio * best).astype(int), return_counts=True)
    d = float(offsets[np.argmax(votes)])
    if abs(d - m.d) < 0.5:
        return False  # most of them point to this offset
    other = _Matcher(T, S, m.tf, m.sf, m.ratio, d, m.edge, m.inward)
    other.fit = m._scale()  # (the same size difference of the film: compared on equal terms)
    inside = [x for x in xs if 0 <= other.a(x) < len(S) and lo <= other.a(x) <= hi]
    if not inside:
        return False
    so = [other.score(x, True) for x in inside]
    mine = [m.score(x, True) for x in inside]
    return sum(so) > sum(mine) and sum(so) / len(so) >= m.U


def _takes_shot(R, L, mR: _Matcher, mL: _Matcher, n: int, reference: Video, ratio: float):
    """Going backwards, segment R reaches the last shot of segment L (a shot is not split): the frames of that
    shot (inside L) are compared with all the comparisons at both offsets, and the whole shot goes to R only if
    its total similarity is higher there and its picture matches at R's offset (mean at the threshold). L has
    either reference frame n (R would put another source frame there) or the source frame R needs next (L puts
    it elsewhere). Returns (R's new first source frame, L's new last source frame) or None: L keeps it."""
    cuts = np.asarray(reference.cuts if reference.cuts is not None else [], int)
    e, lo = L.n(L.a1, ratio), L.n(L.a0, ratio)
    k = int(np.searchsorted(cuts, e, side="right"))
    s0 = max(int(cuts[k - 1]) if k > 0 else 0, lo)  # the first reference frame of L's last shot
    a_first = mL.a(s0)
    if e == n:  # L has this reference frame: each frame of the shot, with L's source frame or R's
        xs = range(s0, e + 1)
        sR = [mR.score(x, True) for x in xs]
        sL = [mL.score(x, True) for x in xs]
        new_a0 = mR.a(s0)
    else:  # L has the source frame: each source frame of the shot, where L puts it or where R would
        frames = range(a_first, L.a1 + 1)
        sR = [mR.score(R.n(x, ratio), True) for x in frames]
        sL = [mL.score(L.n(x, ratio), True) for x in frames]
        new_a0 = a_first
    if not sR or sum(sR) <= sum(sL) or sum(sR) / len(sR) < mR.U or new_a0 >= R.a0:
        return None
    return new_a0, a_first - 1


def sort_segments_ref(segments: list, ratio: float) -> list:
    """In reference order, without empty ones."""
    return sorted([t for t in segments if t.a1 >= t.a0], key=lambda t: t.n(t.a0, ratio))


CHANCE_SAMPLE = 4000  # source frames spread over the film to see what a frame looks like by chance


def _chance_sample(v: Video):
    """CHANCE_SAMPLE frames of v with picture, spread over the film, with their normal and detail signatures
    (made once per video): what a frame looks like by chance."""
    if getattr(v, "_chance", None) is None:
        every = np.flatnonzero(v.valid)
        every = every[:: max(1, len(every) // CHANCE_SAMPLE)]
        det = np.array([_detail_signature(_active(v, int(a))) for a in every], np.float32)
        v._chance = (every, v.signatures[every], det)
    return v._chance
SIGNIFICANCE = 0.01  # chance below which a difference between two offsets is not taken as luck (see _change_point)


def _change_point(mL: _Matcher, mR: _Matcher, z0: int, z1: int) -> int:
    """Where the offset changes inside reference frames z0..z1, where the picture matches at both the offset of
    the segment before (mL) and that of the segment after (mR). Returns the first frame of the segment after.

    Every frame is compared closer with both (all the comparisons, also at higher resolution: in a nearly
    still shot small movements, blinks or lips, tell them apart). If one of them is better in clearly more
    frames than chance would give (a sign test: with no real difference, each frame is better at one or the
    other like a coin toss), it wins: if it is the later offset, the change goes where it starts to win (or at
    the start, if before that point the earlier one is not clearly better either); if it is the earlier one,
    the earlier segment keeps the whole range. If there is no clear difference, the change
    goes at the start of the range: there both versions stop going with the earlier offset and start going with
    the later one (usually a cut or a reel change), and the audio is in its place from the first moment."""
    from scipy.stats import binomtest

    frames = np.arange(z0, z1 + 1)
    sL = np.array([mL.score(int(n), True) for n in frames])
    sR = np.array([mR.score(int(n), True) for n in frames])
    d = np.where((sL > -2) & (sR > -2), sR - sL, 0.0)
    nonzero = d[d != 0]
    k, N = int((nonzero > 0).sum()), len(nonzero)
    if N:
        if binomtest(k, N, 0.5, alternative="greater").pvalue < SIGNIFICANCE:
            after = np.cumsum(d[::-1])[::-1]  # how much better the later offset is from each frame on
            c = int(np.argmax(after))
            # before that point the earlier offset keeps the frames only if it is clearly better there too;
            # without a clear difference they go with the later one (see rule 2 below)
            before = d[:c][d[:c] != 0]
            if len(before) and binomtest(int((before < 0).sum()), len(before), 0.5, alternative="greater").pvalue < SIGNIFICANCE:
                return int(frames[c])
            return z0
        if binomtest(k, N, 0.5, alternative="less").pvalue < SIGNIFICANCE:
            return z1 + 1
    return z0


def changes_at_cuts(segments: list, source: Video, reference: Video, ratio: float) -> list:
    """The offset changes only at a cut of the reference: where two segments in a row change offset inside a
    shot (e.g. the tape lost a frame in the middle of a nearly still shot, or a stretch moved by the motion),
    the whole shot goes with the offset whose frames look more like the reference in total (all the
    comparisons), as in the matching of shots (video.engine): a shot is not split. The frame that is left over
    in one version stays out, at the edge of the shot where it does not match. A source frame is never used
    twice."""
    cuts = np.asarray(reference.cuts if reference.cuts is not None else [], int)
    segs = sorted([t for t in segments if t.a1 >= t.a0], key=lambda t: t.n(t.a0, ratio))
    moved = 0
    for k in range(len(segs) - 1):
        L, R = segs[k], segs[k + 1]
        if L.a1 < L.a0 or R.a1 < R.a0 or abs(L.offset_frames - R.offset_frames) < 1e-6:
            continue
        b = R.n(R.a0, ratio)  # the first reference frame of R
        if b - L.n(L.a1, ratio) > 3:
            continue  # a gap between them: not a change inside a shot
        if len(cuts) and np.any(np.abs(cuts - b) <= 2):
            continue  # already at a cut (a frame left out at the edge counts as the cut)
        i = int(np.searchsorted(cuts, b, side="right"))
        s0 = max(int(cuts[i - 1]) if i > 0 else 0, L.n(L.a0, ratio))  # the shot: s0 .. e
        e = min((int(cuts[i]) if i < len(cuts) else len(reference)) - 1, R.n(R.a1, ratio))
        tf, sf = _Frames(reference), _Frames(source)
        mL = _Matcher(reference, source, tf, sf, ratio, L.offset_frames, L.n(L.a1, ratio), -1)
        mR = _Matcher(reference, source, tf, sf, ratio, R.offset_frames, R.n(R.a0, ratio), 1)
        end_before, start_before = L.n(L.a1, ratio), b
        tL = sum(mL.score(n, True) for n in range(s0, e + 1))
        tR = sum(mR.score(n, True) for n in range(s0, e + 1))
        def split_shared():
            """The source frames both would take at the cut: each side keeps them up to where the sum of the
            similarities is highest (each frame where it looks more like the reference), as at any join."""
            if R.a0 > L.a1:
                return
            shared = range(R.a0, L.a1 + 1)
            sL = {x: mL.score(L.n(x, ratio), True) for x in shared}
            sR = {x: mR.score(R.n(x, ratio), True) for x in shared}
            c = max(range(R.a0 - 1, L.a1 + 1),
                    key=lambda c: sum(sL[x] for x in shared if x <= c) + sum(sR[x] for x in shared if x > c))  # fmt: skip
            L.a1, R.a0 = c, c + 1

        if tL >= tR:  # the whole shot with L; R starts at the next cut
            L.a1 = min(mL.a(e), R.a1)
            R.a0 = mR.a(e + 1)
            split_shared()
            while (L.a1 > L.a0 and L.n(L.a1, ratio) > end_before and mL.score(L.n(L.a1, ratio)) < mL.U
                   and not mL.undecided(L.n(L.a1, ratio))):  # fmt: skip
                L.a1 -= 1  # (its last frames that do not match: the frame left over, out)
            R.a0 = max(R.a0, L.a1 + 1)
        else:  # the whole shot with R; L ends at the cut before
            R.a0 = max(mR.a(s0), L.a0)
            L.a1 = mL.a(s0 - 1)
            split_shared()
            while (R.a0 < R.a1 and R.n(R.a0, ratio) < start_before and mR.score(R.n(R.a0, ratio)) < mR.U
                   and not mR.undecided(R.n(R.a0, ratio))):  # fmt: skip
                R.a0 += 1  # (its first frames that do not match: the frame left over, out)
            L.a1 = min(L.a1, R.a0 - 1)
        tf.forget()
        sf.forget()
        moved += 1
    if moved:
        log.info(
            _t("  {0} offset changes moved to a cut: the whole shot goes with the offset that matches it better").format(moved)
        )
    return sort_segments_ref(segs, ratio)
