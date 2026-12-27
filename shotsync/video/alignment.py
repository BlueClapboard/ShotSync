"""Global frame-by-frame alignment of the reference against the source."""

from __future__ import annotations

import os
from collections import OrderedDict
from pathlib import Path

import numpy as np

from .. import events, state
from ..cpuuse import section
from .origin import frame_seek
from ..cuda import gpu, host, on_card
from ..i18n import _t
from ..log import log
from ..utils import CUT_THRESHOLD, cache_errors, save_npz
from .reader import Video
from .segments import (
    DETAIL_BLUR,
    DETAIL_SIZE,
    MIN_SHOT_START,
    Segment,
    _active,
    _detail_signature,
    _framed_signatures,
    _shot_framing,
)
from .shots import Shot

# GLOBAL FRAME-BY-FRAME ALIGNMENT
#
# The segments from the shot analysis are only used to know which offsets are possible in each region. The
# final decision is made frame by frame for the whole film at once:
# - The reference is divided into blocks between abrupt picture changes (a cut seen with the normal or the detail
# signature) and transitions into or out of black. Inside a block the offset does not change: a shot is not
# split. Detected dissolves also split, but changing offset at them costs much more (they may be false: a
# camera move).
# - Each block takes one of the possible offsets in its region (those of the neighbouring segments; if its
# picture matches none of them, the offsets where its frames are found in the source, a change of any size)
# or no source (covered with the reference audio). Inside the block only
# one range at the start or at the end can be left out (what is extra in one version).
# - Each frame adds how much it resembles the source above the match threshold (or subtracts if it resembles
# it less); black in both versions matches; black in only one version is neutral (a fade with a different
# length). Normal comparison and, if it does not match, with the corrected framing or the detail only.
# - Changing offset (or starting or ending an unmatched range) between blocks has a cost: the assignment with
# the most total matching and the fewest changes is chosen. The cost is not a fixed number: it is what a wrong
# offset wins by chance in a shot of this film (see _chance_level; at least one matching frame). A change is
# accepted only when the new offset wins by more than that. A block cut that falls on a source cut (the same
# cut in both versions) earns that same amount: changing offset there, where a person would, costs nothing.
# At a black or a dissolve the offset only changes where the block's picture shows the new one matching better
# than the previous one by more than chance (in a black both match the same: it goes on with the previous one).
SEARCH_SAMPLES = 9  # frames of a block searched in the source when no nearby offset matches it (see candidates)
FADE_STEP = 0.25  # minimum change in mean brightness (0-255) from one frame to the next during a fade
ALIGN_NEUTRAL = 0.001  # value of a neutral frame (only to break ties in favour of including it)


TRANSITION_CLEAR_MISMATCH = 0.30  # below the threshold by this much: clearly a different picture
TRANSITION_MIN_CONTRAST = 4.0  # standard deviation (0-255) below which a frame has nothing to compare
HIRES_WIDTH = 640  # width of the frames re-read at higher resolution
HIRES_RUN = 24  # frames read in one go around a frame that is needed (the next ones are usually needed too)
HIRES_KEEP = 1500  # frames kept in memory (the least recently used are dropped)
# Each read costs a lot before its first frame (starting ffmpeg, the decoder, seeking): runs of frames that are
# close are read as one (the frames in between are decoded too, cheaper than another read), and the frames
# already in memory are not read again. The frames are the same however they are read.
HIRES_JOIN_GAP = 24  # runs at most this many frames apart are read in one go
HIRES_JOIN_MAX = 240  # frames in one joined read at most (so that several reads still run at the same time)
_HIRES = OrderedDict()  # (path, frame) -> greyscale active area (uint8) or None


def _hires_read(v: Video, f0: int, count: int) -> None:
    """Reads frames f0 .. f0+count-1 of v at HIRES_WIDTH in one go and keeps them in _HIRES."""
    _hires_store(v, f0, count, _hires_decode(v, f0, count))


def _hires_store(v: Video, f0: int, count: int, frames: list) -> None:
    """Keeps in _HIRES the frames read from f0 (None for those that could not be read)."""
    for k in range(count):
        _HIRES[(str(v.path), f0 + k)] = frames[k] if k < len(frames) else None
    while len(_HIRES) > HIRES_KEEP:
        _HIRES.popitem(last=False)


def _hires_decode(v: Video, f0: int, count: int) -> list:
    """Frames f0 .. f0+count-1 of v at HIRES_WIDTH, decoded in one go (PGM frames: each one carries its
    size): the same decoding as one frame at a time, without opening the file for every frame. Touches
    nothing shared, so several can run at the same time."""
    import subprocess

    # ffmpeg gives the frames that start at the time asked or later: half a frame before frame f0 so that the
    # first one is f0 itself (asking for its middle gave f0 + 1); setpts: one output frame per decoded frame
    t = frame_seek(v.path, f0, v.fps)  # (from the start of the file: video.origin)
    # decoded on the processor, not the graphics card: for short runs, starting the card's decoder costs more than
    # decoding them (measured: 1.75x faster with 2 reads at once than the card with 8), and the frames are the same
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{t:.4f}", "-i", str(v.path), "-frames:v", str(count), "-vf",
           f"setpts=N/FRAME_RATE/TB,format=gray,scale='trunc(iw*sar/2)*2':ih,scale={HIRES_WIDTH}:-2:flags=area",
           "-f", "image2pipe", "-vcodec", "pgm", "-"]  # fmt: skip
    with section(_t("high-resolution frames (sum of the readings)")):
        r = subprocess.run(cmd, capture_output=True, check=False)
    data, pos, k, out = r.stdout if r.returncode == 0 else b"", 0, 0, []
    y0, y1, x0, x1 = v.trim
    while k < count and pos < len(data):
        # PGM header: "P5\n<width> <height>\n255\n"
        parts, p = [], pos
        while len(parts) < 4:
            while data[p : p + 1].isspace():
                p += 1
            q = p
            while q < len(data) and not data[q : q + 1].isspace():
                q += 1
            parts.append(data[p:q])
            p = q
        p += 1
        w, h = int(parts[1]), int(parts[2])
        img = np.frombuffer(data[p : p + w * h], np.uint8).reshape(h, w)
        sy, sx = h / v.frames.shape[1], w / v.frames.shape[2]
        out.append(img[int(y0 * sy) : int(y1 * sy), int(x0 * sx) : int(x1 * sx)].copy())
        pos, k = p + w * h, k + 1
    return out


def hires_workers() -> int:
    """ffmpeg reads at the same time: up to 8, half of the logical processors at most."""
    return max(1, min(8, (os.cpu_count() or 2) // 2))
_WANTED = None  # while collecting (see _prefetched): (video, frame) of the high-resolution frames asked for


def _prefetched(fn, *args):
    """Runs fn(*args) having read in advance, all at the same time, the high-resolution frames it will need.
    First fn runs without them only to note which ones it asks for (it gets None, as for a frame that cannot
    be read, and its result is discarded, unless it asked for none); those are read in parallel, in the same runs of HIRES_RUN frames
    as one by one, and then fn runs for real finding them already read. The frames are the same however
    they are read, so the result is identical; only the waiting changes: one ffmpeg after another becomes
    several at once."""
    global _WANTED
    if hires_workers() > 1 and _WANTED is None:
        _WANTED = []
        try:
            result = fn(*args)
            wanted = _WANTED
        finally:
            _WANTED = None
        if not wanted:
            return result  # it did not need any: that run was already the real one
        _hires_prefetch(wanted)
    return fn(*args)


def _missing_run(v: Video, f: int, count: int, covered=()) -> int:
    """How many of the frames f .. f+count-1 of v can be read from f without reading again one that is in
    memory (or already in `covered`): up to the first one that is (at least 1)."""
    path = str(v.path)
    for k in range(1, count):
        if (path, f + k) in _HIRES or (path, f + k) in covered:
            return k
    return count


def _joined(runs: list) -> list:
    """The runs (video, first frame, count), sorted by video and frame, with those close together joined into
    one read (HIRES_JOIN_GAP, HIRES_JOIN_MAX)."""
    out = []
    for v, f, count in runs:
        if out:
            pv, pf, pc = out[-1]
            if str(pv.path) == str(v.path) and f - (pf + pc) <= HIRES_JOIN_GAP and f + count - pf <= HIRES_JOIN_MAX:
                out[-1] = (pv, pf, max(pc, f + count - pf))
                continue
        out.append((v, f, count))
    return out


def _hires_prefetch(wanted: list) -> None:
    """Reads in parallel the runs of frames that cover `wanted` and are not in memory yet."""
    from concurrent.futures import ThreadPoolExecutor

    runs, covered = [], set()
    unique = {(str(v.path), f): (v, f) for v, f in wanted}
    for _, (v, f) in sorted(unique.items(), key=lambda x: x[0]):
        key = (str(v.path), f)
        if key in covered or key in _HIRES:
            continue
        count = _missing_run(v, f, min(HIRES_RUN, len(v) - f), covered)
        runs.append((v, f, count))
        covered.update((str(v.path), f + k) for k in range(count))
    runs = _joined(runs)
    budget, kept = HIRES_KEEP // 2, []  # never more frames than fit in memory
    for r in runs:
        if kept and budget - r[2] < 0:
            break
        kept.append(r)
        budget -= r[2]
    runs = kept
    if len(runs) < 2 and not (runs and runs[0][2] > HIRES_RUN):
        return  # nothing to gain: it is read when needed, as always
    with ThreadPoolExecutor(hires_workers()) as pool:
        results = list(pool.map(lambda r: _hires_decode(*r), runs))
    for (v, f0, count), frames in zip(runs, results):
        _hires_store(v, f0, count, frames)


def _hires_frame(v: Video, f: int) -> np.ndarray | None:
    """Frame f of v re-read at HIRES_WIDTH (greyscale, active area), or None if it cannot be read."""
    if getattr(v, "ivtc", False) or not (
        0 <= f < len(v)
    ):  # with IVTC the frame number does not map to a time
        return None
    if _WANTED is not None:  # only noting what will be needed (see _prefetched)
        _WANTED.append((v, f))
        return None
    key = (str(v.path), f)
    if key not in _HIRES:
        _hires_read(v, f, _missing_run(v, f, min(HIRES_RUN, len(v) - f)))
    else:
        _HIRES.move_to_end(key)
    img = _HIRES.get(key)
    return None if img is None else img.astype(np.float32)


def _hires_similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Similarity of two high-resolution frames: normalised picture and detail, the higher of both."""
    import cv2

    size = (96, 54)
    out = []
    for blur in (None, 1.0):
        pa, pb = (cv2.resize(x, size, interpolation=cv2.INTER_AREA) for x in (a, b))
        if blur:
            pa, pb = (p - cv2.GaussianBlur(p, (0, 0), 6.0) for p in (pa, pb))
        pa, pb = pa.ravel() - pa.mean(), pb.ravel() - pb.mean()
        out.append(float(pa @ pb / max(np.linalg.norm(pa) * np.linalg.norm(pb), 1e-6)))
    return max(out)




def _mostly_black(v: Video) -> np.ndarray:
    """Per frame: is most of its picture (more than half of the pixels) at the black level of this video?
    (Letters or a few elements on black, as in credits.) The black level is measured in the video itself: the
    brightest pixels (noise included) of its darkest flat frames. Without flat frames nothing counts as mostly black."""
    res = getattr(v, "_mostly_black", None)
    if res is None:
        flat = np.where(~v.valid)[0]
        if not len(flat):
            res = np.zeros(len(v), bool)
        else:
            pick = flat[:: max(1, len(flat) // 500)]
            means = v.frames[pick].mean(axis=(1, 2))
            black = pick[means <= np.median(means)]  # the darker half: flat frames can also be grey or white
            level = float(np.percentile(v.frames[black], 99))  # black plus its own noise
            res = np.zeros(len(v), bool)
            for k in range(0, len(v), 4096):  # in pieces: the whole video at once would need a copy of it
                res[k : k + 4096] = (v.frames[k : k + 4096] <= level).mean(axis=(1, 2)) > 0.5
        v._mostly_black = res
    return res

_DETAIL = OrderedDict()  # (video, frame) -> detail signature, the most recent ones (see _detail_of)
DETAIL_KEEP = 20000


def _detail_of(v: Video, f: int) -> np.ndarray:
    """Detail signature of frame f of v, kept for a while: the same frames are compared with several offsets."""
    key = (id(v), f)
    sig = _DETAIL.get(key)
    if sig is None:
        sig = _detail_signature(_active(v, f)).astype(np.float32, copy=False)
        _DETAIL[key] = sig
        if len(_DETAIL) > DETAIL_KEEP:
            _DETAIL.popitem(last=False)
    return sig


_SMALL = OrderedDict()  # (video, frame) -> frame at higher resolution already reduced to what is compared
SMALL_SIZE = (96, 54)  # the size _hires_similarity compares at
SMALL_KEEP = 16000  # frames kept (the least recently used are dropped)
SMALL_RUN = 240  # consecutive frames read in one go (credits are long runs of consecutive frames)


def _small_frames(v: Video, frames) -> dict:
    """Frames of v read at higher resolution and reduced to SMALL_SIZE (the size _hires_similarity compares at,
    so the result is the same), kept for a while: the same frames are compared with several offsets. Missing
    frames are read in long runs, several at the same time. {frame: image or None}."""
    from concurrent.futures import ThreadPoolExecutor

    import cv2

    frames = sorted({int(f) for f in frames})
    if getattr(v, "ivtc", False) or getattr(v, "trim", None) is None:
        return {f: None for f in frames}
    key = str(v.path)
    need = [f for f in frames if (key, f) not in _SMALL and 0 <= f < len(v)]
    runs = []
    for f in need:
        if runs and f < runs[-1][0] + SMALL_RUN:
            runs[-1][1] = f
        else:
            runs.append([f, f])

    def read(run):
        f0, f1 = run
        imgs = _hires_decode(v, f0, f1 - f0 + 1)
        return f0, [
            cv2.resize(img.astype(np.float32), SMALL_SIZE, interpolation=cv2.INTER_AREA).astype(np.float16)
            for img in imgs
        ], f1 - f0 + 1

    with ThreadPoolExecutor(hires_workers()) as pool:
        for f0, imgs, count in pool.map(read, runs):
            for k in range(count):
                _SMALL[(key, f0 + k)] = imgs[k] if k < len(imgs) else None
            while len(_SMALL) > SMALL_KEEP:
                _SMALL.popitem(last=False)
    out = {}
    for f in frames:
        img = _SMALL.get((key, f))
        if (key, f) in _SMALL:
            _SMALL.move_to_end((key, f))
        out[f] = None if img is None else img.astype(np.float32)
    return out


def _hires_denies(reference: Video, source: Video, frames, fa, det, U: float):
    """For the given frame pairs: the similarity at higher resolution when it does not match either (the
    higher of detail and higher resolution), or nan where it matches or cannot be told."""
    out = np.full(len(frames), np.nan, np.float32)
    tn, sa = _small_frames(reference, frames), _small_frames(source, fa)
    for k, (fn, a) in enumerate(zip(frames, fa)):
        hn, ha = tn.get(int(fn)), sa.get(int(a))
        if hn is None or ha is None or hn.std() < TRANSITION_MIN_CONTRAST or ha.std() < TRANSITION_MIN_CONTRAST:
            continue  # it cannot be confirmed either way: the normal comparison stands
        h = _hires_similarity(hn, ha)
        if h < U:
            out[k] = max(det[k], h)
    return out


def _vetoed(reference: Video, source: Video, frames: np.ndarray, fa: np.ndarray, sim: np.ndarray, U: float):
    """The normal comparison is made on a small picture: letters on black (credits with a different text in
    each version) look the same there. Frames it calls a match are checked with the detail; where the detail
    says clearly not (below U by TRANSITION_CLEAR_MISMATCH), the higher resolution decides: if it does not
    match either, the frame does not match (its similarity becomes the higher of detail and higher
    resolution). Only frames with little content are checked (mostly black, see _mostly_black: letters on
    black); elsewhere the normal comparison is reliable, and in grainy films the detail of the small picture
    is little more than noise. Returns the corrected similarities."""
    out = sim.copy()
    dark_t, dark_s = _mostly_black(reference), _mostly_black(source)
    cand = [
        k
        for k in np.where(np.isfinite(sim) & (sim >= U))[0]
        if reference.valid[int(frames[k])]
        and source.valid[int(fa[k])]
        and (dark_t[int(frames[k])] or dark_s[int(fa[k])])
    ]
    if not cand:
        return out
    det = np.array([float(_detail_of(reference, int(frames[k])) @ _detail_of(source, int(fa[k]))) for k in cand])
    doubt = det < U - TRANSITION_CLEAR_MISMATCH
    if doubt.any():
        ks = np.array(cand)[doubt]
        res = _hires_denies(reference, source, frames[ks], fa[ks], det[doubt], U)
        ok = np.isfinite(res)
        out[ks[ok]] = res[ok]
    return out


def _transition_gains(reference: Video, source: Video, frames: np.ndarray, d: int, U: float):
    """Frames that do not match with the normal comparison (fades, dark or degraded pictures...) are
    compared with the detail and, if that is not conclusive, at higher resolution. Returns (gain of each
    frame, still undecided). A clearly different picture counts against; a frame with nothing to compare
    (nearly black or flat) stays undecided."""
    gains = np.zeros(len(frames), np.float32)
    undecided = np.zeros(len(frames), bool)
    for k, fn in enumerate(frames):
        fa = int(fn - d)
        img_n, img_a = _active(reference, int(fn)), _active(source, fa)
        if img_n.std() < TRANSITION_MIN_CONTRAST or img_a.std() < TRANSITION_MIN_CONTRAST:
            undecided[k] = True
            continue
        s = float(_detail_signature(img_n) @ _detail_signature(img_a))
        if U - TRANSITION_CLEAR_MISMATCH <= s < U:  # not conclusive: higher resolution
            hn, ha = _hires_frame(reference, int(fn)), _hires_frame(source, fa)
            if (
                hn is None
                or ha is None
                or hn.std() < TRANSITION_MIN_CONTRAST
                or ha.std() < TRANSITION_MIN_CONTRAST
            ):
                undecided[k] = True
                continue
            s = _hires_similarity(hn, ha)
            if U - TRANSITION_CLEAR_MISMATCH <= s < U:
                undecided[k] = True
                continue
        gains[k] = s - U
    return gains, undecided


def _edge_matches(reference: Video, source: Video, f: int, d: int, U: float) -> bool:
    """Can reference frame f, at offset d, be the same picture as the source? Only a picture that is clearly
    different with the normal comparison, with the detail and at higher resolution says no; a frame that
    cannot be compared, or a doubtful one, does not decide (it counts as a match, as before)."""
    fa = f - d
    if not (0 <= fa < len(source)):
        return False
    if not (reference.valid[f] and source.valid[fa]):
        return True
    if reference.sim(int(f), source, int(fa)) >= U - TRANSITION_CLEAR_MISMATCH:
        return True
    c = _closer_similarity(reference, source, int(f), d)
    return c is None or c >= U - TRANSITION_CLEAR_MISMATCH


def _closer_similarity(reference: Video, source: Video, fn: int, d: int) -> float | None:
    """Similarity of reference frame fn and source frame fn-d compared more closely: the detail and, if that is
    not conclusive, at higher resolution (the higher of the two). None if there is nothing to compare (nearly
    black or flat frames)."""
    fa = int(fn - d)
    img_n, img_a = _active(reference, int(fn)), _active(source, fa)
    if img_n.std() < TRANSITION_MIN_CONTRAST or img_a.std() < TRANSITION_MIN_CONTRAST:
        return None
    s = float(_detail_signature(img_n) @ _detail_signature(img_a))
    U = state.run.match_threshold
    if U - TRANSITION_CLEAR_MISMATCH <= s < U:
        hn, ha = _hires_frame(reference, int(fn)), _hires_frame(source, fa)
        if (
            hn is None
            or ha is None
            or hn.std() < TRANSITION_MIN_CONTRAST
            or ha.std() < TRANSITION_MIN_CONTRAST
        ):
            return None
        s = max(s, _hires_similarity(hn, ha))
    return s


def _clearly_different(
    reference: Video, source: Video, s: int, e: int, d: int, U: float, sim: np.ndarray
) -> bool:
    """Is block s..e, at offset d, clearly a different picture? Up to 7 frames spread over the block that do
    not match with the normal comparison are compared more closely (detail, higher resolution); it is
    clearly different if most of the frames that can be compared are clearly below the threshold."""
    f = np.arange(s, e + 1)
    ok = np.isfinite(sim) & (f - d >= 0) & (f - d < len(source))
    if not ok.any() or np.nanmean(np.where(ok, sim, np.nan)) >= U:
        return False
    idx = f[ok]
    picks = idx[np.unique(np.linspace(0, len(idx) - 1, min(7, len(idx))).round().astype(int))]
    verdicts = []
    for fn in picks:
        if sim[fn - s] >= U:
            verdicts.append(False)
            continue
        c = _closer_similarity(reference, source, int(fn), d)
        if c is not None:
            verdicts.append(c < U - TRANSITION_CLEAR_MISMATCH)
    return len(verdicts) > 0 and sum(verdicts) > len(verdicts) / 2


def _detail_changes(v: Video) -> np.ndarray:
    """How much the detail signature changes from each frame to the previous one (0 where either is black).
    It is kept in the reference's work folder, like the signatures, for the next analyses: it is used again only if it is
    newer than the video and was computed with the same frames, active area and detail settings."""
    from .reader import cache_file, cache_write

    N, val = len(v), v.valid
    settings = np.array([*v.frames.shape, *v.trim, *DETAIL_SIZE, DETAIL_BLUR], np.float64)
    path = getattr(v, "path", None)
    cache = cache_file(Path(path), ".detail_changes.npz") if path else None
    try:
        if cache is not None and cache.stat().st_mtime > Path(path).stat().st_mtime:
            with np.load(cache) as d:
                if d["settings"].shape == settings.shape and np.array_equal(d["settings"], settings):
                    return d["cd"]
    except cache_errors():
        pass
    both = val[1:] & val[:-1]
    det = np.zeros((N, DETAIL_SIZE[0] * DETAIL_SIZE[1]), np.float32)
    for f in range(N):
        if val[f]:
            det[f] = _detail_signature(_active(v, f))
    cd = np.zeros(N, np.float32)
    cd[1:] = 1 - np.einsum("ij,ij->i", det[1:], det[:-1])
    cd[1:] = np.where(both, cd[1:], 0)
    if cache is not None:
        try:
            save_npz(cache_write(Path(path), ".detail_changes.npz"), cd=cd, settings=settings)
        except OSError:
            pass
    return cd


def _abrupt_changes(reference: Video):
    """(cuts, blacks): frames that start with an abrupt picture change (normal or detail signature) and
    frames that go into or out of black."""
    N = len(reference)
    val = reference.valid
    # abrupt changes with the normal signature
    change = np.zeros(N, np.float32)
    both = val[1:] & val[:-1]
    change[1:] = np.where(both, 1 - np.einsum("ij,ij->i", reference.signatures[1:], reference.signatures[:-1]), 0)
    # and with the detail signature (cuts between very dark images)
    if getattr(reference, "trim", None) is not None:
        cd = _detail_changes(reference)
        # the detail also changes a lot with movement: only an isolated change counts (a jump over one or two
        # frames, with a still picture before and after), not one lasting several frames
        around = np.zeros(N, np.float32)
        for k in (2, 3, 4):
            around[k:] = np.maximum(around[k:], cd[:-k])
            around[:-k] = np.maximum(around[:-k], cd[k:])
        change = np.maximum(change, np.where(cd > 2 * around, cd, 0))
    cuts = set(int(f) for f in np.where(change > CUT_THRESHOLD)[0])
    blacks = set(int(f) for f in np.where(val[1:] != val[:-1])[0] + 1)  # transitions into and out of black
    return cuts, blacks


def _global_limits(reference: Video):
    """Reference block boundaries: {frame that starts a block: 'cut' | 'dissolve'}."""
    cuts, blacks = _abrupt_changes(reference)
    # going into or out of black may be a darkening within a shot: changing there costs as much as at a
    # dissolve
    lim = {f: "black" for f in blacks}
    lim.update({f: "cut" for f in cuts})
    # detected dissolves (expensive change)
    for p in getattr(reference, "shots", []) or []:
        if p.transition_in == "dissolve" and p.start not in lim:
            lim[int(p.start)] = "dissolve"
    lim.pop(0, None)
    return lim


def _emit_live(history: list, prev: dict, fps: float, at: int) -> None:
    """Sends the interface the best alignment up to reference frame `at` (only when events are on). It is
    provisional: the final choice, made at the end of the film, may still change it."""
    if not events.enabled():
        return
    st = max(prev.items(), key=lambda x: x[1][0])[0]
    items, act = [], None
    for k in range(len(history) - 1, -1, -1):
        (b0, b1), prev_state = history[k][st]
        d = st[0]
        if d is None or b1 < b0:
            act = None
        elif act and act[0] == d and act[1] == b1 + 1:
            act[1] = b0
        else:
            act = [d, b0, b1]
            items.append(act)
        st = prev_state
    segments = [[round(b0 / fps, 3), round((b1 + 1) / fps, 3), float(d)] for d, b0, b1 in reversed(items)]
    events.emit("video_live", at=round(at / fps, 3), segments=segments)



CHANCE_SHIFTS = (-2, -1, 1, 2)  # wrong offsets tried: a frame or two away (the real confusion: still picture)


def _chance_level(T, blocks, source: Video, reference: Video, ratio: float, U: float) -> float:
    """What a wrong offset wins by chance in a shot of this film: in every block (shot) inside the segments of
    the shot analysis, the total matching (similarity above U, frame by frame) of the offsets a frame or two
    away minus that of the segment's offset. The highest of them (the 99th percentile, with enough of them, as
    the audio noise level) is the chance level; never less than one fully matching frame (a change needs at
    least that much evidence)."""
    NA = len(source)

    def total(n, d):
        a = np.round((n - d) / ratio).astype(int)
        ok = (a >= 0) & (a < NA)
        g = np.full(len(n), -U, np.float32)
        nn, aa = n[ok], a[ok]
        vt, vs = reference.valid[nn], source.valid[aa]
        sim = np.where(
            vt & vs,
            np.einsum("ij,ij->i", reference.signatures[nn], source.signatures[aa]),
            np.where(~vt & ~vs, 1.0, 0.0),
        )
        g[ok] = sim - U
        return float(g.sum())

    starts = np.array([b[0] for b in blocks])
    wins = []
    for t in T:
        d, n0, n1 = t.offset_frames, t.n(t.a0, ratio), t.n(t.a1, ratio)
        for k in range(int(np.searchsorted(starts, n0)), len(blocks)):
            s, e = blocks[k]
            if e > n1:
                break
            n = np.arange(s, e + 1)
            base = total(n, d)
            wins.extend(total(n, d + j) - base for j in CHANCE_SHIFTS)
    one = 1.0 - U
    if not wins:
        return one
    w = np.array(wins)
    return max(one, float(np.quantile(w, 0.99) if len(w) >= 100 else w.max()))



def _best_in_range(source: Video, reference: Video, lo: int, hi: int, f):
    """For each reference frame f, the most similar source frame in lo..hi (as an index from lo) and its
    similarity (invalid source frames do not count). On the graphics card if there is one (cuda)."""
    xp = gpu()
    if xp is not None and (hi - lo + 1) * len(f) > 200_000:  # small ones: uploading costs more
        try:
            S = on_card(source)[lo : hi + 1] @ on_card(reference)[xp.asarray(f)].T
            S[xp.asarray(~source.valid[lo : hi + 1])] = -1
            best = S.argmax(axis=0)
            return host(best), host(S[best, xp.arange(len(f))])
        except Exception:  # noqa: BLE001 - out of card memory...: the processor
            pass
    S = source.signatures[lo : hi + 1] @ reference.signatures[f].T  # (source frames, samples)
    S[~source.valid[lo : hi + 1]] = -1
    best = S.argmax(axis=0)
    return best, S[best, np.arange(len(f))]


def global_alignment(segments: list, source: Video, reference: Video, ratio: float):
    """Final frame-by-frame alignment of the whole film (see the explanation above). Returns the new segments."""
    if abs(ratio - 1) > 1e-6 or not segments:
        return segments
    N, NA = len(reference), len(source)
    T = sorted([t for t in segments if t.a1 >= t.a0], key=lambda t: t.n(t.a0, ratio))
    lim = _global_limits(reference)
    cuts_src_set, blacks_src = _abrupt_changes(source)
    src_limits = cuts_src_set | blacks_src
    cuts_src_sorted = np.array(sorted(cuts_src_set), int)
    edges = [0] + sorted(lim) + [N]
    segs = [(edges[k], edges[k + 1] - 1) for k in range(len(edges) - 1) if edges[k + 1] > edges[k]]
    U = state.run.match_threshold - 0.10
    start_t = np.array([t.n(t.a0, ratio) for t in T])
    end_t = np.array([t.n(t.a1, ratio) for t in T])
    ref_t = [int(round(t.offset_frames)) for t in T]
    NO_OFFSET = None
    chance = _chance_level(T, segs, source, reference, ratio, U)
    state.run.chance_level = chance  # (also used later: video.unmatched)
    log.info(
        _t("  chance level of this video (what a wrong offset wins by chance in a shot): {0:.1f} matching frames").format(
            chance / (1 - U)
        )
    )

    def candidates(s, e):
        """Offsets the block may take: those of the segments touching it and of the previous and next ones.
        Where frames of the block match at none of them (with all the comparisons, see gains), the offsets
        where those frames are found in the source are added (see searched): a change of any size is found
        the same way."""
        k0 = int(np.searchsorted(end_t, s))
        k1 = int(np.searchsorted(start_t, e, side="right"))
        return sorted({ref_t[k] for k in range(max(0, k0 - 1), min(len(T), k1 + 1))})

    def searched(s, e, f):
        """Offsets at which frames f of the block find their own picture in the source (at least the match
        threshold), searched in the part of the source that lies between the segment before the block and the
        one after it (the order of the film)."""
        prev = [k for k in range(len(T)) if end_t[k] < s]
        nxt = [k for k in range(len(T)) if start_t[k] > e]
        lo = T[prev[-1]].a1 + 1 if prev else 0
        hi = T[nxt[0]].a0 - 1 if nxt else NA - 1
        f = f[reference.valid[f]]
        if hi < lo or not len(f):
            return set()
        f = f[np.unique(np.linspace(0, len(f) - 1, min(len(f), SEARCH_SAMPLES)).round().astype(int))]
        best, top = _best_in_range(source, reference, lo, hi, f)
        ok = top >= state.run.match_threshold
        # a frame with little content (letters on black) found only with the normal comparison: the detail
        # must not clearly deny it, or it is not its picture (checking that at higher resolution for every
        # offset found would be slow, and a real match also matches in the detail)
        dark_t, dark_s = _mostly_black(reference), _mostly_black(source)
        for k, (fn, a) in enumerate(zip(f, best)):
            fa = int(lo + a)
            if ok[k] and (dark_t[int(fn)] or dark_s[fa]):
                det = float(_detail_of(reference, int(fn)) @ _detail_of(source, fa))
                ok[k] = det >= state.run.match_threshold - 0.10 - TRANSITION_CLEAR_MISMATCH
        return {int(fn - (lo + a)) for fn, a, k in zip(f, best, ok) if k}

    brightness_ref = reference.frames.reshape(N, -1).mean(axis=1).astype(np.float32)
    brightness_src = source.frames.reshape(NA, -1).mean(axis=1).astype(np.float32)

    def sims(f, d, enc=None, Fn=None):
        """Similarity of each frame f with f-d (nan where it cannot be compared) and black state."""
        fa = f - d
        inside = (fa >= 0) & (fa < NA)
        sim = np.full(len(f), np.nan, np.float32)
        neg = np.zeros(len(f), np.int8)  # 1: black in both versions; 2: black in only one version
        if not inside.any():
            return sim, neg, inside
        vn = reference.valid[f]
        va = np.zeros(len(f), bool)
        va[inside] = source.valid[fa[inside]]
        ok = inside & vn & va
        neg[inside & ~vn & ~va] = 1
        neg[inside & (vn != va)] = 2
        if ok.any():
            if enc is None:
                sim[ok] = np.einsum("ij,ij->i", reference.signatures[f[ok]], source.signatures[fa[ok]])
            else:
                sim[ok] = np.einsum("ij,ij->i", Fn[ok], _framed_signatures(source, fa[ok], enc, "a"))
        return sim, neg, inside

    def in_segment(s, e):
        """Does any segment from the shot analysis touch the block? Outside the segments (in their unmatched
        ranges) the framing is not corrected and the detail-only comparison is not used: on remade titles
        and credits that search finds false matches."""
        k0 = int(np.searchsorted(end_t, s))
        return k0 < len(T) and start_t[k0] <= e

    def gains(s, e, ds):
        """Per offset: gain of each frame (similarity - threshold; black in both versions adds, black in
        only one version is neutral; outside the source subtracts) and the similarity (to require
        evidence)."""
        f = np.arange(s, e + 1)
        S = {d: sims(f, d) for d in ds}
        # matches of the normal comparison that the detail and the higher resolution clearly deny do not count
        denied = {}  # per offset: the frames already looked at closely and denied (not compared again below)
        for d in ds:
            sim_d, neg_d, inside_d = S[d]
            denied[d] = np.zeros(len(f), bool)
            if np.isfinite(sim_d).any():
                new_d = _vetoed(reference, source, f, f - d, sim_d, U)
                denied[d] = np.isfinite(sim_d) & (new_d < sim_d)
                S[d] = (new_d, neg_d, inside_d)
        media = {d: (np.nanmean(S[d][0]) if np.isfinite(S[d][0]).any() else -1) for d in ds}
        best = max(ds, key=lambda d: media[d])
        # Frames that do not match with the normal comparison are compared again with the corrected framing or
        # the detail only (dark or degraded images, zoomed-in source...): the framing is searched with those
        # frames and the best offset, and again with whichever comes out best
        if in_segment(s, e) and getattr(source, "trim", None) is not None:
            tested = set()
            for _ in range(2):
                failing = np.where(np.isfinite(S[best][0]) & (S[best][0] < state.run.match_threshold))[0]
                if best in tested or len(failing) < 3:
                    break
                tested.add(best)
                fx = f[failing]
                p = Shot(int(fx[0]), int(fx[-1]), "cut", "cut")
                step = max(1, len(fx) // 9)
                mu = [int(i) for i in fx[::step]]
                enc = _shot_framing(source, reference, p, best, lambda i, m=best: i - m, mu)
                if enc is None:
                    break
                for d in ds:
                    mismatched = np.where(np.isfinite(S[d][0]) & (S[d][0] < state.run.match_threshold))[0]
                    if not len(mismatched):
                        continue
                    fm = f[mismatched]
                    s2 = sims(fm, d, enc, _framed_signatures(reference, fm, enc, "n"))[0]
                    new_s = S[d][0].copy()
                    new_s[mismatched] = np.fmax(new_s[mismatched], s2)
                    S[d] = (new_s, S[d][1], S[d][2])
                    media[d] = np.nanmean(S[d][0]) if np.isfinite(S[d][0]).any() else -1
                best = max(ds, key=lambda d: media[d])
        G = {}
        bn = brightness_ref[s : e + 1]
        dbn = np.full(len(f), np.nan, np.float32)
        dbn[f >= 1] = bn[f >= 1] - brightness_ref[f[f >= 1] - 1]
        for d in ds:
            sim, neg, inside = S[d]
            g = np.where(np.isfinite(sim), sim - U, 0.0).astype(np.float32)
            # both versions fading at the same time (both brightening or both darkening): the picture cannot
            # be compared frame by frame; if it does not match, it does not count against
            fa = f - d
            okf = inside & (fa >= 1)
            dba = np.full(len(f), np.nan, np.float32)
            dba[okf] = brightness_src[fa[okf]] - brightness_src[fa[okf] - 1]
            fading = ((dbn > FADE_STEP) & (dba > FADE_STEP)) | ((dbn < -FADE_STEP) & (dba < -FADE_STEP))
            # every frame that does not match with the normal comparison (in a fade, a dark or a degraded
            # picture it is not reliable) is compared more closely: with the detail and, if still unclear, at
            # higher resolution. Only a clearly different picture counts against; a frame with nothing to compare
            # (nearly black or flat) or still doubtful stays undecided: it counts neither for nor against, so the
            # offset goes on as it was (changing costs, going on does not)
            check = (g < 0) & inside & np.isfinite(sim) & ~denied.get(d, np.zeros(len(f), bool))
            if check.any():
                closer, fading[check] = _prefetched(_transition_gains, reference, source, f[check], d, U)
                # a closer look can only show that a frame does match (or that it cannot be told): it never
                # makes a frame count more against than the normal comparison did
                g[check] = np.maximum(g[check], closer)
            g = np.where(fading & (g < 0), 0.0, g).astype(np.float32)
            # on a tie the block keeps the neutral frames (black in only one version or fading in both): they
            # are worth slightly more than nothing, so they are included up to the source cut
            # black in only one version: neutral only in a real fade, where the version with picture is darkening
            # towards the black (or brightening out of it) within the same shot; otherwise (e.g. the black is one
            # frame longer in one version and the other has already cut to the next shot) it does not match
            one_black = (neg == 2) & inside
            if one_black.any():
                real_fade = _one_black_fades(f[one_black], fa[one_black])
                idx = np.where(one_black)[0]
                g[idx[~real_fade]] = -U
                neg = neg.copy()
                neg[idx[~real_fade]] = 0
            neutrals = (neg == 2) | (fading & (g == 0))
            g[neg == 1] = 1.0 - U
            g[neutrals & inside] = ALIGN_NEUTRAL
            g[~inside] = -U
            # bonus if the block cuts fall on source cuts (the reliable clue in still or dark images)
            # (only if the frame next to the cut is the same picture when the detail is compared: the same
            # cut followed by a different shot in each version is not evidence)
            if s > 0 and (s - d) in src_limits and _prefetched(_edge_matches, reference, source, s, d, U):
                g[0] += chance
            if (
                e + 1 < N
                and (e + 1 - d) in src_limits
                and _prefetched(_edge_matches, reference, source, e, d, U)
            ):
                g[-1] += chance
            # source cuts inside the block: there the source changes shot and the reference does not, so a range
            # with this offset cannot cross them
            k0 = int(np.searchsorted(cuts_src_sorted, s - d, side="right"))
            k1 = int(np.searchsorted(cuts_src_sorted, e - d, side="right"))
            internal = [int(c) + d - s for c in cuts_src_sorted[k0:k1]]
            G[d] = (
                g,
                sim,
                (s > 0 and (s - d) in src_limits),
                (e + 1 < N and (e + 1 - d) in src_limits),
                internal,
            )
        return G

    cuts_ref_set = {f for f, kind in lim.items() if kind == "cut"}

    def _fades(valid, brightness, cut_set, x):
        """Is frame x (with picture) part of a fade in its own video? Darkening from the previous frame
        (fade out) or brightening into the next one (fade in), without a cut in between."""
        n = len(valid)
        out = (x >= 1) & (x < n)
        prev_ok = out.copy()
        prev_ok[out] = valid[x[out] - 1] & (brightness[x[out]] < brightness[x[out] - 1] - FADE_STEP)
        prev_ok &= np.array([int(v) not in cut_set for v in x], bool)
        nxt = (x >= 0) & (x + 1 < n)
        next_ok = nxt.copy()
        next_ok[nxt] = valid[x[nxt] + 1] & (brightness[x[nxt] + 1] > brightness[x[nxt]] + FADE_STEP)
        next_ok &= np.array([int(v) + 1 not in cut_set for v in x], bool)
        return prev_ok | next_ok

    def _next_to_flat(valid, x):
        """Is frame x right next to a flat (black) frame of its own video?"""
        n = len(valid)
        res = np.zeros(len(x), bool)
        for step in (-1, 1):
            y = x + step
            ok = (y >= 0) & (y < n)
            res[ok] |= ~valid[y[ok]]
        return res

    def _own_black(valid, brightness, x):
        """Is frame x no brighter than a black frame right next to it in the same video (only grain)?"""
        n = len(valid)
        res = np.zeros(len(x), bool)
        for step in (-1, 1):
            y = x + step
            ok = (y >= 0) & (y < n)
            res[ok] |= ~valid[y[ok]] & (brightness[x[ok]] <= brightness[y[ok]] + FADE_STEP)
        return res

    def _one_black_fades(fn, fa):
        """For frames black in only one version: is the other one black too (no brighter than this black, or than
        the black next to it in its own video: only grain) or fading (see above)?"""
        res = brightness_ref[fn] - brightness_src[fa]
        res = np.where(~reference.valid[fn], res >= -FADE_STEP, res <= FADE_STEP)
        t_black = ~reference.valid[fn]
        # each version has its own black level: also compared with the black right next to it in its own video
        if t_black.any():
            res[t_black] |= _own_black(source.valid, brightness_src, fa[t_black])
        if (~t_black).any():
            res[~t_black] |= _own_black(reference.valid, brightness_ref, fn[~t_black])
        # only a frame right next to the black of its own video is a hard black/picture edge (the 40:15 case);
        # a flat picture in the middle of a scene (low contrast in one version) stays neutral
        if t_black.any():
            res[t_black] |= ~_next_to_flat(source.valid, fa[t_black])
        if (~t_black).any():
            res[~t_black] |= ~_next_to_flat(reference.valid, fn[~t_black])
        if t_black.any():  # the source has the picture
            res[t_black] |= _fades(source.valid, brightness_src, src_limits, fa[t_black])
        if (~t_black).any():  # the reference has the picture
            res[~t_black] |= _fades(reference.valid, brightness_ref, cuts_ref_set | set(lim), fn[~t_black])
        return res

    def proof(sim, i0, i1):
        """Does the range i0..i1 have picture evidence to start a segment (like the first shot of a segment:
        mean similarity and three quarters of the frames)? None if it has no frames with a picture."""
        v = sim[i0 : i1 + 1]
        v = v[np.isfinite(v)]
        if len(v) < 3:
            return None
        return bool(
            v.mean() >= state.run.match_threshold and np.mean(v >= state.run.match_threshold - 0.05) >= 0.75
        )

    def blocks(g, internal: bool):
        """A: whole; B: from the start; C: to the end; D: free (Kadane). Without crossing the internal
        source cuts. On a tie, the longest range (neutral frames are included)."""
        cuts = [0] + sorted(set(c for c in internal if 0 < c < len(g))) + [len(g)]
        A = float(g.sum()) if len(cuts) == 2 else -np.inf
        g0 = g[: cuts[1]]
        cs = np.cumsum(g0)
        b = len(cs) - 1 - int(np.argmax(cs[::-1]))
        g1 = g[cuts[-2] :]
        rs = np.cumsum(g1[::-1])
        c = len(rs) - 1 - int(np.argmax(rs[::-1]))
        Cc = len(g) - 1 - c
        best, bi, bj = 0.0, 0, -1
        for p0, p1 in zip(cuts[:-1], cuts[1:]):
            act, i0 = 0.0, p0
            for i in range(p0, p1):
                x = float(g[i])
                if act < 0 or i == p0:
                    act, i0 = x, i
                else:
                    act += x
                if act > best or (act == best and act > 0 and i - i0 > bj - bi):
                    best, bi, bj = act, i0, i
        return A, (float(cs[b]), b), (float(rs[c]), Cc), (best, bi, bj)

    log.info(_t("  global alignment: {0} blocks").format(len(segs)))
    prev = {(NO_OFFSET, 1): (0.0, None)}  # state (offset, reaches the end?) -> (score, previous)
    history = []
    next_live = 0
    for s, e in segs:
        cost = chance  # the same at a cut, a dissolve or a black: where both versions cut, the bonus pays it
        kind = lim.get(s)
        ds = candidates(s, e)
        G = gains(s, e, ds)

        def proven_over(d, pd):
            """At a black or a dissolve (it may be a darkening or a camera move within the same shot) the offset
            does not change just because it can: it goes on with the previous one, and changes only where the
            picture of this block shows the new offset matching better than the previous one by more than
            chance. In a black both match the same, so the offset never changes inside it."""
            if kind not in ("black", "dissolve") or pd is NO_OFFSET:
                return True
            if pd not in G:
                G.update(gains(s, e, [pd]))
            return float(G[d][0].sum()) - float(G[pd][0].sum()) > chance

        # offsets that are not those of the nearby segments: found by searching the source here (if no
        # nearby offset matches this block) or in an earlier block (to keep continuing with them)
        found = {pd for pd, _ in prev if pd is not NO_OFFSET} - set(ds)
        # frames of the block that match at none of the nearby offsets (with all the comparisons): there the
        # picture stops matching, so the source is searched for them
        stack = np.array([G[d][1] for d in ds])
        failing = np.isfinite(stack).any(axis=0) & ~(np.nan_to_num(stack, nan=-1.0) >= state.run.match_threshold).any(axis=0)
        if failing.any():
            found |= searched(s, e, np.arange(s, e + 1)[failing]) - set(ds)
        if found:
            G.update(gains(s, e, sorted(found)))
            ds = sorted(set(ds) | found)
        new, info = {}, {}
        # reference audio
        # starting an unmatched range on a black is natural: normal cost
        sc, pk = max(
            ((sc0 - (0 if pd is NO_OFFSET else cost), (pd, pf)) for (pd, pf), (sc0, _) in prev.items()),
            key=lambda x: x[0],
        )
        new[(NO_OFFSET, 1)], info[(NO_OFFSET, 1)] = (sc, pk), (s, s - 1)
        for d in ds:
            g, sim, cut_start, cut_end, internal = G[d]
            A, (Bv, Bb), (Cv, Cc), (Dv, Di, Dj) = blocks(g, internal)
            # continuing with the same offset without a gap: no evidence needed; a doubtful shot (it does not
            # match, but it cannot be seen to be different either, also when the detail is compared or at higher
            # resolution: very dark, degraded...) counts neither for nor against, so between two matching ones
            # it stays with the segment (at the edge of a segment it is taken out later, see _trim_edges); a
            # shot that is clearly a different picture closes the segment
            if np.isfinite(A) and not _prefetched(_clearly_different, reference, source, s, e, d, U, sim):
                A = max(A, 0.0)
            for reaches_end in (1, 0):
                options = []
                if (d, 1) in prev:
                    sc0 = prev[(d, 1)][0]
                    if reaches_end:
                        if np.isfinite(A):
                            options.append((sc0 + A, (d, 1), (s, e)))
                    elif Bv >= 0:  # neutral frames (fades) also continue
                        options.append((sc0 + Bv, (d, 1), (s, s + Bb)))
                # starting again (after an unmatched range, another offset or an extra range): with evidence
                if d in found:
                    # an offset found by searching the source (none of the nearby ones matched): it starts only
                    # with a complete shot, as in the shot analysis: the whole block matches and both its cuts
                    # fall on source cuts (a few similar frames, e.g. text on black, are not the same shot)
                    whole = (
                        reaches_end
                        and np.isfinite(A)
                        and A > 0
                        and proof(sim, 0, e - s)
                        and (cut_start or s == 0)
                        and (cut_end or e + 1 >= N)
                    )
                    block_, val = ((s, e), A) if whole else (None, 0.0)
                elif reaches_end and Cv > 0:
                    block_, val = (s + Cc, e), Cv
                elif not reaches_end and Dv > 0:
                    block_, val = (s + Di, s + Dj), Dv
                else:
                    block_ = None
                if block_ is not None:
                    ok = proof(sim, block_[0] - s, block_[1] - s)
                    # a new segment from a short range only if both its cuts fall on source cuts (as in the
                    # shot analysis: a single short shot is inconclusive)
                    if (
                        ok
                        and (block_[1] - block_[0] + 1) / reference.fps < MIN_SHOT_START
                        and not (block_[0] == s and block_[1] == e and cut_start and cut_end)
                    ):
                        ok = False
                    for (pd, pf), (sc0, _) in prev.items():
                        if pd == d:
                            # after a gap, even with the same offset, picture evidence is needed (without it,
                            # the source may have changed shot in between)
                            if not ok:
                                continue
                            options.append((sc0 + val, (pd, pf), block_))
                        elif ok and proven_over(d, pd):
                            options.append((sc0 - cost + val, (pd, pf), block_))
                if options:
                    sc, pk, block_ = max(options, key=lambda x: x[0])
                    new[(d, reaches_end)], info[(d, reaches_end)] = (sc, pk), block_
        history.append({st: (info[st], new[st][1]) for st in new})
        prev = new
        if s >= next_live:  # the best result so far, for the interface (every 1 % of the film)
            next_live = s + N / 100
            events.progress(_t("aligning frame by frame"), s / N, at=s / reference.fps)
            _emit_live(history, prev, reference.fps, s)
    st = max(prev.items(), key=lambda x: x[1][0])[0]
    chosen = []
    for k in range(len(segs) - 1, -1, -1):
        block_, prev_state = history[k][st]
        chosen.append((st[0], block_))
        st = prev_state
    chosen.reverse()
    new_items, act = [], None
    for d, (b0, b1) in chosen:
        if d is NO_OFFSET or b1 < b0:
            if act:
                new_items.append(act)
            act = None
            continue
        if act and act[0] == d and act[2] == b0 - 1:
            act[2] = b1
            act[3] += 1
        else:
            if act:
                new_items.append(act)
            act = [d, b0, b1, 1]
    if act:
        new_items.append(act)
    res = []
    for d, n0, n1, k in new_items:
        f = np.arange(n0, n1 + 1)
        ok = reference.valid[f] & source.valid[f - d]
        conf = (
            float(np.mean(np.einsum("ij,ij->i", reference.signatures[f[ok]], source.signatures[f[ok] - d])))
            if ok.any()
            else 1.0
        )
        res.append(Segment(int(n0 - d), int(n1 - d), float(d), shots=k, confidence=conf))
    cov_before = sum(t.n(t.a1, ratio) - t.n(t.a0, ratio) + 1 for t in T)
    cov = sum(n1 - n0 + 1 for _, n0, n1, _ in new_items)
    log.info(
        _t("  global alignment: {0} segments ({1} before); {2} frames with source ({3} before)").format(
            len(res), len(T), cov, cov_before
        )
    )
    return res


# a frame this dark (mean grey level of its active area) is also compared at higher resolution, even if the
# detail is far from the threshold
GAP_DARK_LEVEL = 40


def _gap_similarity(reference: Video, source: Video, fn: int, fa: int) -> float | None:
    """Similarity of reference frame fn and source frame fa, in the same order as the rest of the program: the
    normal comparison; if it does not reach the threshold, the detail and higher resolution
    (_closer_similarity); and if the picture is very dark, higher resolution in any case. None if there is
    nothing to compare."""
    U = state.run.match_threshold
    s = source.sim(fa, reference, fn)
    if s >= U:
        return s
    c = _closer_similarity(reference, source, fn, fn - fa)
    if (c is None or c < U) and min(_active(reference, fn).mean(), _active(source, fa).mean()) < GAP_DARK_LEVEL:
        hn, ha = _hires_frame(reference, fn), _hires_frame(source, fa)
        if hn is not None and ha is not None and min(hn.std(), ha.std()) >= TRANSITION_MIN_CONTRAST:
            h = _hires_similarity(hn, ha)
            c = h if c is None else max(c, h)
    return max(s, c) if c is not None else (s if s > 0 else None)


def confirm_gap(reference: Video, source: Video, n0: int, n1: int, offsets: tuple, ratio: float) -> str | None:
    """Does the picture confirm reference frames n0..n1, lying between two segments with (nearly) the same offset?
    offsets: the offset of the segment on each side (the change, if any, lies somewhere inside the range, so
    each frame is compared at both and the better one counts). Returns "black" if they are black (or flat) in
    both versions, "picture" if up to 7 frames spread over the range match (normal comparison first; detail
    and higher resolution when it does not reach, see _gap_similarity), or None. A frame that is flat in one version and has
    picture in the other is a mismatch; flat against very dark has nothing to compare."""
    if n1 < n0:
        return None
    U = state.run.match_threshold
    frames = np.unique(np.linspace(n0, n1, min(7, n1 - n0 + 1)).round().astype(int))
    black = matches = compared = 0
    for fn in frames:
        if fn >= len(reference):
            return None
        best, flat_both, valid = None, False, False
        for offset in dict.fromkeys(offsets):
            fa = int(round((fn - offset) / ratio))
            if fa < 0 or fa >= len(source):
                continue
            valid = True
            flat_n = reference.valid is not None and not reference.valid[fn]
            flat_a = source.valid is not None and not source.valid[fa]
            if flat_n and flat_a:
                flat_both = True
                break
            if flat_n or flat_a:
                other = _active(source, fa) if flat_n else _active(reference, int(fn))
                b_other = (source.frames[fa] if flat_n else reference.frames[int(fn)]).mean()
                b_flat = (reference.frames[int(fn)] if flat_n else source.frames[fa]).mean()
                if (
                    b_other <= b_flat + FADE_STEP
                ):  # no brighter than the black of the other: black too (grain)
                    flat_both = True
                    break
                if other.std() >= TRANSITION_MIN_CONTRAST:
                    best = -1.0 if best is None else best  # flat against picture: a mismatch
                continue
            c = _gap_similarity(reference, source, int(fn), fa)
            if c is not None:
                best = c if best is None else max(best, c)
        if not valid:
            return None
        if flat_both:
            black += 1
        elif best is not None:
            compared += 1
            matches += best >= U
    if black and not compared:
        return "black"  # black in both, the rest too dark to compare (a fade to black in both)
    if compared and matches == compared:
        return "picture"
    return None
