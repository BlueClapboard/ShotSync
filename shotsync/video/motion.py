"""Fine adjustment of the segments by the motion of the picture.

The picture comparison cannot tell an offset from the one next to it when the picture changes little from one
frame to the next: both frames look the same. The motion (how much the picture changes from each frame to the
next) can: a camera move, a gesture or a flicker happen on one exact frame in each version. So every segment is
walked in windows, comparing the motion of both versions (correlation of their frame-to-frame changes) at its
offset and at the offsets a frame or two away:
- a window changes to a nearby offset only when that one's motion matches (above the chance level of this
  film: what the motion of a wrong place reaches) and the segment's own does not (at chance level), and the same
  holds with the frames read at higher resolution;
- where the offset changes, the exact frame is where the frame-to-frame changes of each side agree best;
- and the stretch that would move is checked once more on its own: at higher resolution its motion must match
  better at the new offset than at the segment's.
Elsewhere (still picture, or both match the same) the segment stays as it is."""

from __future__ import annotations

import numpy as np

from .. import events
from ..i18n import _t
from ..log import log
from .reader import Video
from .segments import Segment

WINDOW_SECONDS = 10.0  # length of the windows the motion is compared in
NEAR = 2  # offsets tried at each side of the segment's own (a frame or two: what the picture cannot tell)
FAR = 300  # minimum shift of the wrong places used to measure the chance level (frames)


def _motion(v: Video) -> np.ndarray:
    """Per frame: how much the picture changes from the previous frame (mean absolute difference)."""
    f = v.frames
    m = np.zeros(len(f), np.float32)
    for k in range(1, len(f), 4096):
        e = min(len(f), k + 4096)
        m[k:e] = np.abs(f[k:e].astype(np.float32) - f[k - 1 : e - 1].astype(np.float32)).mean(axis=(1, 2))
    return m


def _corr(a: np.ndarray, b: np.ndarray) -> float | None:
    """Correlation of two motion runs, or None if one of them does not move at all."""
    sa, sb = a.std(), b.std()
    if sa <= 1e-6 or sb <= 1e-6:
        return None
    return float(((a - a.mean()) * (b - b.mean())).mean() / (sa * sb))



def _confirmed(source: Video, reference: Video, n: int, W: int, d0: int, d: int, chance: float) -> bool:
    """The small frames of the analysis say that window n matches at offset d and not at d0: the same is checked
    with the frames read at higher resolution (the small ones can miss or invent a small movement). Only if it
    holds there too does the window change."""
    from .alignment import _small_frames

    tn = _small_frames(reference, range(n - 1, n + W))
    if any(tn.get(f) is None for f in range(n - 1, n + W)):
        return False
    mt = np.array([np.abs(tn[f] - tn[f - 1]).mean() for f in range(n, n + W)], np.float32)
    res = {}
    for x in (d0, d):
        sn = _small_frames(source, range(n - 1 - x, n + W - x))
        if any(sn.get(f) is None for f in range(n - 1 - x, n + W - x)):
            return False
        ms = np.array([np.abs(sn[f] - sn[f - 1]).mean() for f in range(n - x, n + W - x)], np.float32)
        res[x] = _corr(mt, ms)
    return res[d] is not None and res[d] > chance and (res[d0] is None or res[d0] <= chance)

def _chance_for(mt: np.ndarray, ms: np.ndarray, b0: int, b1: int, d0: int) -> float:
    """Chance level for a stretch of this length: a short stretch can match a wrong place more easily than a
    whole window. The motion of reference frames b0..b1 compared with wrong places of the source (99th percentile,
    as the other chance levels)."""
    L = b1 - b0 + 1
    a = mt[b0 : b1 + 1]
    rng = np.random.default_rng(b0)
    vals = []
    for _ in range(300):
        x = d0 + int(rng.integers(FAR, 20 * FAR)) * int(rng.choice([-1, 1]))
        if b0 - x >= 1 and b1 - x < len(ms):
            c = _corr(a, ms[b0 - x : b0 - x + L])
            if c is not None:
                vals.append(c)
    return float(np.quantile(vals, 0.99)) if len(vals) >= 100 else 1.0


def _better(source: Video, reference: Video, b0: int, b1: int, d0: int, d: int, chance: float) -> bool:
    """On reference frames b0..b1, read at higher resolution: does the motion match better at offset d than at d0,
    and above the chance level of a stretch this long?"""
    from .alignment import _small_frames

    frames = range(b0 - 1, b1 + 1)
    tn = _small_frames(reference, frames)
    if len(frames) < 4 or any(tn.get(f) is None for f in frames):
        return False
    mt = np.array([np.abs(tn[f] - tn[f - 1]).mean() for f in range(b0, b1 + 1)], np.float32)
    res = {}
    for x in (d0, d):
        sn = _small_frames(source, range(b0 - 1 - x, b1 + 1 - x))
        if any(sn.get(f) is None for f in range(b0 - 1 - x, b1 + 1 - x)):
            return False
        ms = np.array([np.abs(sn[f] - sn[f - 1]).mean() for f in range(b0 - x, b1 + 1 - x)], np.float32)
        res[x] = _corr(mt, ms)
    return res[d] is not None and res[d] > chance and (res[d0] is None or res[d] > res[d0])


def _frame_evidence(v: Video, m: np.ndarray, f: int) -> bool:
    """Is there, within 2 frames of frame f of video v, something that lets the offset change inside a
    segment? A cut (a new shot), a repeated frame (it hardly changes from the one before, compared with its
    neighbours) or a skipped one (it changes twice as much as its neighbours). Without one of them both versions
    run frame by frame together, and the offset cannot change."""
    cuts = getattr(v, "cuts", None)
    if cuts is not None and len(cuts) and np.any(np.abs(np.asarray(cuts) - f) <= 2):
        return True
    for j in range(f - 2, f + 3):
        if j < 1 or j >= len(m):
            continue
        around = np.concatenate([m[max(1, j - 12) : j], m[j + 1 : j + 13]])
        if len(around) < 6:
            continue
        typical = float(np.median(around))
        if typical <= 1e-6:
            continue
        if m[j] < 0.35 * typical or m[j] > 1.8 * typical:
            return True
    return False


def refine_by_motion(segments: list, source: Video, reference: Video, ratio: float) -> list:
    """See the module description. Returns the segments, split where a stretch is a frame or two off."""
    if abs(ratio - 1) > 1e-6 or not segments:
        return segments
    mt, ms = _motion(reference), _motion(source)
    # each version on its own scale (a brighter or more contrasted copy changes more from frame to frame)
    mt_n = mt / max(float(np.median(mt[mt > 0])) if (mt > 0).any() else 1.0, 1e-6)
    ms_n = ms / max(float(np.median(ms[ms > 0])) if (ms > 0).any() else 1.0, 1e-6)
    N, NA = len(mt), len(ms)
    W = max(24, int(round(WINDOW_SECONDS * reference.fps)))
    step = W // 2
    segs = sorted([t for t in segments if t.a1 >= t.a0], key=lambda t: t.n(t.a0, ratio))

    def window(n, d):
        if n < 1 or n + W > N or n - d < 1 or n - d + W > NA:
            return None
        return _corr(mt[n : n + W], ms[n - d : n - d + W])

    # chance level: the motion of the reference compared with wrong places of the source
    rng = np.random.default_rng(0)
    wrong = []
    for t in segs:
        d = int(round(t.offset_frames))
        for n in range(t.n(t.a0, ratio), t.n(t.a1, ratio) - W, W):
            c = window(n, d + int(rng.integers(FAR, 20 * FAR)) * int(rng.choice([-1, 1])))
            if c is not None:
                wrong.append(c)
    if len(wrong) < 20:
        return segments
    w = np.array(wrong)
    chance = float(np.quantile(w, 0.99) if len(w) >= 100 else w.max())
    log.info(_t("  chance level of the motion in this video (what a wrong place reaches): {0:.2f}").format(chance))

    out, fixed, unproven = [], 0, 0

    def proven(b: int, dl: int, dr: int) -> bool:
        """A change of offset (dl -> dr) at reference frame b: one of the two versions must show where it
        happens (see _frame_evidence)."""
        return (
            _frame_evidence(reference, mt, b)
            or _frame_evidence(source, ms, b - dl)
            or _frame_evidence(source, ms, b - dr)
        )

    for k_, t in enumerate(segs):
        events.progress(_t("checking the motion of the picture"), k_ / max(len(segs), 1))
        d0 = int(round(t.offset_frames))
        n_start, n_end = t.n(t.a0, ratio), t.n(t.a1, ratio)
        # decision per window: the segment's offset, or a nearby one whose motion matches while its own does not
        marks = []  # (first frame of the window's middle half, offset)
        # from the segment's second frame: the motion of its first one is the change from the frame before
        # the segment, which in the source may be across an edit
        for n in range(n_start + 1, n_end - W + 2, step):
            own = window(n, d0)
            best = None
            if own is not None and own <= chance:
                for d in range(d0 - NEAR, d0 + NEAR + 1):
                    c = window(n, d) if d != d0 else None
                    if c is not None and c > chance and (best is None or c > best[0]):
                        best = (c, d)
            if best is not None and not _confirmed(source, reference, n, W, d0, best[1], chance):
                best = None
            marks.append((n + W // 4, d0 if best is None else best[1]))
        if all(d == d0 for _, d in marks):
            out.append(t)
            continue
        # runs of windows with the same offset; each change placed on the frame where both sides agree best
        runs = []
        for m, d in marks:
            if runs and runs[-1][1] == d:
                continue
            runs.append([m, d])
        bounds = [n_start]
        for k in range(1, len(runs)):
            dl, dr = runs[k - 1][1], runs[k][1]
            z0, z1 = max(bounds[-1] + 1, runs[k][0] - step), min(n_end, runs[k][0] + step)
            best = None
            for b in range(z0, z1 + 1):
                lo, hi = max(n_start + 2, b - step), min(n_end, b + step)
                if not (lo - dl >= 1 and hi - dr < NA and lo - dr >= 1 and hi - dl < NA):
                    continue
                err = np.abs(mt_n[lo:b] - ms_n[lo - dl : b - dl]).sum() + np.abs(
                    mt_n[b:hi] - ms_n[b - dr : hi - dr]
                ).sum()
                if best is None or err < best[0]:
                    best = (err, b)
            bounds.append(runs[k][0] if best is None else best[1])
        bounds.append(n_end + 1)
        # each stretch to be moved is checked on its own, at higher resolution: its motion must match better at
        # the new offset than at the segment's (and above chance); otherwise it stays
        parts = []
        for k, (_, d) in enumerate(runs):
            b0, b1 = bounds[k], bounds[k + 1] - 1
            if b1 < b0:
                continue
            if d != d0 and not _better(source, reference, b0, b1, d0, d, max(chance, _chance_for(mt, ms, b0, b1, d0))):
                d = d0
            # inside the segment, each edge of the stretch must be visible in one of the versions (a cut, a
            # repeated or a skipped frame): otherwise the motion matched by chance (e.g. only film grain moves)
            if d != d0 and (
                (b0 > n_start and not proven(b0, d0, d)) or (b1 < n_end and not proven(b1 + 1, d, d0))
            ):
                d = d0
                unproven += 1
            if parts and parts[-1][2] == d:
                parts[-1][1] = b1
            else:
                parts.append([b0, b1, d])
        for b0, b1, d in parts:
            a0, a1 = int(round((b0 - d) / ratio)), int(round((b1 - d) / ratio))
            if a1 < a0:
                continue
            out.append(Segment(a0, a1, float(d), t.shots if d == d0 else 0, t.confidence))
            if d != d0:
                fixed += 1
    if unproven:
        log.info(
            _t("  {0} stretches not moved: nothing in either version shows the frame where their offset would change").format(
                unproven
            )
        )
    if fixed:
        log.info(
            _t("  {0} stretches moved a frame or two: the motion of the picture matches there and not at the offset of their segment").format(
                fixed
            )
        )
    return sorted(out, key=lambda t: t.n(t.a0, ratio))
