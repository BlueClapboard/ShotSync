"""Video engine: shot matching in target order, segment extension, merging and differences."""

from __future__ import annotations

import argparse

import numpy as np

from .. import events, state
from ..i18n import _t
from ..log import log
from ..utils import progress_bar
from .reader import Video
from .segments import (
    MIN_SHOT_START,
    SHOT_CANDIDATES,
    Segment,
    _Cuts,
    _dense_samples,
    _framing_similarity,
    _samples,
    _shot_framing,
    source_cut_near,
    verify_shot,
)
from .shots import detect_shots, shot_summary


def _shot_signature(v: Video, p) -> np.ndarray:
    """Representative signature of the shot: the mean of its valid samples (normalised)."""
    m = [i for i in _samples(p, 5) if v.valid[i]]
    if not m:
        return np.zeros(v.signatures.shape[1], np.float32)
    f = v.signatures[m].mean(axis=0)
    return f / max(np.linalg.norm(f), 1e-6)


def _candidate_offset(source: Video, target: Video, pn, pa, ratio: float, cuts_src: _Cuts, extra: int):
    """Offset at which target shot pn would land on source shot pa: the source frame (inside pa) most
    similar to the centre of pn, snapped to the nearest source cut if the target shot starts at a cut."""
    medium = (pn.start + pn.end) // 2
    if not target.valid[medium]:
        return None
    s = source.signatures[pa.start : pa.end + 1] @ target.signatures[medium]
    a = pa.start + int(np.argmax(s))
    d = medium - ratio * a
    if pn.transition_in == "cut":
        target_value = (pn.start - d) / ratio
        k = np.searchsorted(cuts_src.c, target_value)
        near = [c for c in cuts_src.c[max(0, k - 1) : k + 1] if abs(c - target_value) <= 4 + extra]
        if near:
            d = pn.start - ratio * min(near, key=lambda c: abs(c - target_value))
    return float(round(d) if abs(ratio - 1) < 1e-6 else d)


def video_engine(source: Video, target: Video, ratio: float, args: argparse.Namespace):
    """Visual sync segments, in target order."""
    extra = (2 if args.analog else 0) + (1 if (source.ivtc or target.ivtc) else 0)
    shots_src, _ = detect_shots(source)
    shots_dst, _ = detect_shots(target)
    target.shots = shots_dst  # the audio analysis uses them to place the edges precisely
    log.info(_t("  source: {0}").format(shot_summary(shots_src)))
    log.info(_t("  target: {0}").format(shot_summary(shots_dst)))
    if not shots_src or not shots_dst:
        return []
    cuts_src = _Cuts(source)
    Fa = np.stack([_shot_signature(source, p) for p in shots_src])

    def trim_by_transition(pn, d, side):
        """If the end of the shot is a fade or dissolve in the target and a hard cut in the source, the
        segment starts (or ends) where that cut is in the source: before (or after) it the source shows
        another shot."""
        if (pn.transition_in if side == "in" else pn.transition_out) == "cut":
            return None
        c = [x for x in source_cut_near(source, target, pn, d, ratio, side) if pn.start < x <= pn.end]
        if not c:
            return None
        return max(c) if side == "in" else min(c) - 1

    def close(current):
        if "n1" not in current and current.get("n0", -1) > shots_dst[current["pairs"][-1][0]].end:
            return None  # the previous segment kept its whole shot: empty segment
        if "n1" not in current:
            n1 = trim_by_transition(shots_dst[current["pairs"][-1][0]], current["d"], "out")
            if n1 is not None:
                current["n1"] = n1
        return _close_segment(current, shots_dst, ratio, matched)

    def verify(i, d, container=False, side=None):
        return verify_shot(source, target, shots_dst[i], d, ratio, cuts_src, extra, container, side)

    def consecutive(i, d, maximum=3):
        """How many following target shots match with the same offset."""
        k = 0
        while k < maximum and i + k + 1 < len(shots_dst) and verify(i + k + 1, d, True) is not None:
            k += 1
        return k

    segments, current = [], None  # current: dict(d, pairs=[(i, sim)])
    matched = set()  # target shots already in a segment
    shot_starts = {p.start for p in shots_dst} | {p.end + 1 for p in shots_dst}
    real_cuts_src = set(int(c) for c in source.cuts)

    def in_fade(f, d, step):
        """Target fade to black (or from black, walked backwards): target frame f is already too dark to
        compare, but it keeps darkening in the walking direction and the source stays in the same shot
        (it does not cross one of its cuts). The picture continues: the target only darkens earlier or
        faster than the source."""
        if not (0 <= f < len(target)) or target.valid[f]:
            return False
        a = int(round((f - d) / ratio))
        a_prev = int(round((f - step - d) / ratio))
        if not (0 <= a < len(source)):
            return False
        if (a if step > 0 else a_prev) in real_cuts_src:
            return False  # the source changes shot
        if not (0 <= f - step < len(target)):
            return False
        return float(target.frames[f].mean()) <= float(target.frames[f - step].mean()) + 1.0

    covered_list = [0]
    frame_threshold = state.run.match_threshold - 0.10

    def similarity_at(f, d):
        a = int(round((f - d) / ratio))
        return source.sim(a, target, f) if 0 <= a < len(source) and 0 <= f < len(target) else -1.0

    def similar(i, d):
        """Mean similarity of target shot i with the source, at offset d (picture only, cuts are not
        checked)."""
        m = [f for f in _dense_samples(shots_dst[i]) if target.valid[f]]
        return float(np.mean([similarity_at(f, d) for f in m])) if m else None

    def matches(f, d):
        """Is target frame f, at offset d, the source frame? Only used to extend an existing segment (with
        its offset already fixed): there a target black against a source black does match (Video.sim
        treats them as equal), so the segment continues through a fade to black even if it has a
        different length in each version. When searching for new segments and checking shots, blacks
        still do not count."""
        if not (0 <= f < len(target)):
            return False
        if similarity_at(f, d) >= frame_threshold:
            return True
        # with the shot framing corrected (one version zoomed in or shifted relative to the other)
        enc = framing_at(f, d)
        return (
            enc is not None
            and _framing_similarity(source, int(round((f - d) / ratio)), target, f, enc) >= frame_threshold
        )

    starts_dst = np.array([p.start for p in shots_dst], int)

    def framing_at(f, d):
        """Corrected framing of the target shot that contains frame f, at offset d."""
        if getattr(source, "trim", None) is None or not len(starts_dst):
            return None
        pn = shots_dst[max(0, int(np.searchsorted(starts_dst, f, side="right")) - 1)]
        samples_ = [i for i in _dense_samples(pn) if target.valid[i]]
        if not samples_:
            return None
        return _shot_framing(source, target, pn, d, lambda i: (i - d) / ratio, samples_)

    cuts_dst = set(int(c) for c in target.cuts)
    # safe shot boundaries: hard cuts and fades (a detected dissolve may be false)
    real_limits = (
        set(cuts_dst)
        | {p.start for p in shots_dst if p.transition_in == "fade"}
        | {p.end + 1 for p in shots_dst if p.transition_out == "fade"}
    )
    limits_sorted = np.array(sorted(real_limits), int)
    cuts_src_set = np.array(sorted(int(c) for c in source.cuts), int)

    def source_cut_inside(pn, d):
        """Target frames where the source has a cut inside shot pn (not counting its edges), at offset d:
        that is where the shot ends (or starts) in the source."""
        a_start, a_end = (pn.start - d) / ratio, (pn.end + 1 - d) / ratio
        c = cuts_src_set[(cuts_src_set > a_start + tol_c) & (cuts_src_set < a_end - tol_c)]
        return [int(round(x * ratio + d)) for x in c]

    tol_c = (0.5 if abs(ratio - 1) < 1e-6 else 1.0) + extra

    def crosses(b, d):
        """Can frame-by-frame extension go past boundary b (frame b starts a shot)? If there is a cut in the
        target, only if the source also has a cut there at that offset: otherwise the offset is different
        on the other side of the cut."""
        return b not in cuts_dst or cuts_src.near((b - d) / ratio, tol_c)

    last_offset = None
    import time

    begin_t = time.time()

    def cover_gap(current) -> None:
        # Before starting the new segment, a frame-by-frame match with the previous segment is searched,
        # whether or not there is a gap between them: the new segment backwards, with its offset, while the
        # picture matches, and the previous one forwards with its own, even into the shots of the new segment.
        # Where both match, the change goes where the total similarity is highest (and to a real cut if there
        # is one and it is almost as similar, rather than to a dissolve). This covers shots with a dropped or
        # repeated frame in the source (half matches with one offset and half with the other); whatever
        # matches neither stays as a gap.
        d = current["d"]
        if segments:
            prev = segments[-1]
            prev_end = prev.n(prev.a1, ratio)
            new_start = current.get("n0", shots_dst[current["pairs"][0][0]].start)
            new_end = current.get("n1", shots_dst[current["pairs"][-1][0]].end)
            if new_start - prev_end > 1 or abs(prev.offset_frames - d) > 1e-6:
                h0, h1 = prev_end + 1, new_start  # gap: frames h0..h1-1
                f = h1 - 1
                while f >= h0 and crosses(f + 1, d) and (matches(f, d) or in_fade(f, d, -1)):
                    f -= 1
                new_from = f + 1  # the new one can start here at the earliest
                g = h0
                while (
                    g <= new_end
                    and crosses(g, prev.offset_frames)
                    and (matches(g, prev.offset_frames) or in_fade(g, prev.offset_frames, +1))
                ):
                    g += 1
                prev_until = g  # the previous one can reach up to here (exclusive)
                if prev_until >= new_from:
                    # The two matches overlap (a shot with a dropped frame: almost equal with both offsets):
                    # the split with the highest total similarity, frame by frame. On a tie, the new segment
                    # covers more.
                    candidates_ = range(new_from, prev_until + 1)
                    sp = np.array([similarity_at(x, prev.offset_frames) for x in range(new_from, prev_until)])
                    sn = np.array([similarity_at(x, d) for x in range(new_from, prev_until)])
                    totals = [sp[: k - new_from].sum() + sn[k - new_from :].sum() for k in candidates_]
                    cut = candidates_[int(np.argmax(totals))]
                    # if there is a target shot change in the region and splitting there is almost as similar,
                    # the change goes to the cut: this way a shot is not split in half
                    tolerated = max(totals) - 0.01 * max(1, len(candidates_))
                    at_cut = [k for k in candidates_ if k in cuts_dst and totals[k - new_from] >= tolerated]
                    if not at_cut:
                        at_cut = [
                            k for k in candidates_ if k in shot_starts and totals[k - new_from] >= tolerated
                        ]
                    if at_cut:
                        cut = max(at_cut, key=lambda k: totals[k - new_from])
                    best_new, best_prev = cut, cut
                    if cut not in real_limits:
                        # The change would fall in the middle of a shot: a shot is not split. The whole shot
                        # goes with one of the two offsets (the one with the highest total similarity) and the
                        # change is made at one of its cuts; the shot frames that do not match that offset
                        # (the extra frames in one version) are left out, at its end. The shot goes from safe
                        # boundary to safe boundary (hard cut or fade): a detected dissolve may be false (a
                        # camera move).
                        k_c = int(np.searchsorted(limits_sorted, cut, side="right"))
                        start_p = int(limits_sorted[k_c - 1]) if k_c > 0 else 0
                        end_p1 = int(limits_sorted[k_c]) if k_c < len(limits_sorted) else len(target)
                        shot_options = []
                        # the whole shot with the previous segment (if the new segment is left without frames,
                        # it is not kept)
                        if True:
                            hp = min(prev_until, end_p1)
                            shot_options.append(
                                (
                                    sum(similarity_at(x, prev.offset_frames) for x in range(start_p, hp)),
                                    1,
                                    hp,
                                    end_p1,
                                )
                            )
                        if start_p >= h0:  # the whole shot with the new segment
                            dn = max(new_from, start_p)
                            shot_options.append(
                                (sum(similarity_at(x, d) for x in range(dn, end_p1)), 0, start_p, dn)
                            )
                        if shot_options:
                            _, _, best_prev, best_new = max(shot_options)
                    prev_until, new_from = best_prev, best_new
                if new_from != new_start:
                    current["n0"] = new_from
                if prev_until > h0:
                    prev.a1 = int(round((prev_until - 1 - prev.offset_frames) / ratio))
                covered_list[0] += max(0, h1 - new_from) + max(0, prev_until - h0)

    for i, pn in enumerate(shots_dst):
        if i % 50 == 0:
            progress_bar(_t("matching shots (target in order)"), i, len(shots_dst), begin_t)
            opened = (
                shots_dst[current["pairs"][0][0]].start / target.fps if current and current["pairs"] else None
            )
            events.emit(
                "video_position",
                at=round(pn.start / target.fps, 3),
                open=None if opened is None else round(opened, 3),
            )
        if current is not None:
            s = verify(i, current["d"], True)
            trim = None
            if s is None:
                # extend forwards: its in cut (the one joining it to the segment) and the picture only need to
                # match; its end may differ in each version, so the shot is included only up to where the shot
                # ends in the source
                s = verify(i, current["d"], True, "in")
                if s is not None:
                    inside = source_cut_inside(pn, current["d"])
                    trim = min(inside) - 1 if inside else None
            if s is not None:
                current["pairs"].append((i, s))
                if trim is not None:
                    current["n1"] = trim
                else:
                    current.pop("n1", None)
                continue
            # Inside a segment, a shot that does not match changes nothing if the next shot matches the
            # segment offset again: the segment stays whole, without gaps, and that shot stays inside with the
            # same offset (noted in the report).
            if i + 1 < len(shots_dst) and verify(i + 1, current["d"], True) is not None:
                current["pairs"].append((i, similar(i, current["d"]) or 0.0))
                current.pop("n1", None)
                current.setdefault("interleaved", []).append(i)
                continue
            # The shot and the next one do not match: the segment is closed and a new one starts. First the
            # same offset moved by 1-2 frames is tried (a dropped or repeated frame in the copy); the first
            # shot of a new segment must match perfectly.
            alternative = None
            for dd in (1, -1, 2, -2):
                s = verify(i, current["d"] + dd)
                if s is not None:
                    alternative = (current["d"] + dd, s)
                    break
            t_c = close(current)
            if t_c is not None:
                segments.append(t_c)
                events.emit("video_segment", segment=events.segments_payload([t_c], ratio, target.fps)[0])
            last_offset = current["d"]
            current = None
            if alternative is not None:
                # a new segment starts with that offset, without having to search for it
                current = dict(d=alternative[0], pairs=[(i, alternative[1])])
                cover_gap(current)
                continue
        # Search where there is a match again, in the whole source: first the offset of the previous segment
        # (most likely after an added or replaced shot of the same length), then the most similar source
        # shots.
        options, tested = [], set()
        frame_offsets = [] if last_offset is None else [last_offset]
        signature = _shot_signature(target, pn)
        if np.any(signature):
            shot_similarity = Fa @ signature
            for j in np.argsort(shot_similarity)[::-1][:SHOT_CANDIDATES]:
                if shot_similarity[j] < state.run.match_threshold - 0.1:
                    break
                d = _candidate_offset(source, target, pn, shots_src[j], ratio, cuts_src, extra)
                if d is not None:
                    frame_offsets.append(d)
                # and those that make a cut of the target shot match the same cut of the source shot (in slow
                # scenes the most similar frame may be far away)
                pa_j = shots_src[j]
                for edge_dst, edge_src, ok in (
                    (pn.start, pa_j.start, pn.transition_in == "cut" and pa_j.transition_in == "cut"),
                    (pn.end + 1, pa_j.end + 1, pn.transition_out == "cut" and pa_j.transition_out == "cut"),
                ):
                    if ok:
                        d_c = edge_dst - ratio * edge_src
                        frame_offsets.append(float(round(d_c)) if abs(ratio - 1) < 1e-6 else float(d_c))
        for d in frame_offsets:
            if any(abs(d - x) < 0.5 for x in tested):
                continue
            tested.add(d)
            s = verify(i, d)
            if s is not None:
                options.append((consecutive(i, d), s, d))
        if not options:
            continue
        # more consecutive shots first; on a tie, the most similar; on a tie, the one that keeps the previous
        # segment offset (continuity)
        options.sort(
            key=lambda o: (o[0], round(o[1], 2), 0 if last_offset is None else -abs(o[2] - last_offset)),
            reverse=True,
        )
        k, s, d = options[0]
        dur = (pn.end - pn.start + 1) / target.fps
        others = [o for o in options[1:] if o[0] == k and o[1] > s - 0.03 and abs(o[2] - d) > 2]
        if k == 0 and (others or dur < MIN_SHOT_START or s < state.run.match_threshold + 0.1):
            continue  # a single shot, inconclusive or with another equally good candidate
        current = dict(d=d, pairs=[(i, s)])
        n0_start = trim_by_transition(pn, d, "in")
        # the new segment may start earlier: the earlier still-unmatched shots that match at this same offset
        # (the search is not limited to what comes after)
        k = i - 1
        while k >= 0 and k not in matched:
            s_k = verify(k, d, True)
            if s_k is None:
                # extend backwards: its out cut (the one joining it to the segment) and the picture only need
                # to match; its start may differ in each version, so the segment does not go further back than
                # this shot (then it continues frame by frame)
                s_k = verify(k, d, True, "out")
                if s_k is not None:
                    current["pairs"].insert(0, (k, s_k))
                    # included only from where the shot starts in the source
                    inside = source_cut_inside(shots_dst[k], d)
                    if inside:
                        current["n0"] = max(inside)
                break
            current["pairs"].insert(0, (k, s_k))
            k -= 1
        if n0_start is not None and current["pairs"][0][0] == i and "n0" not in current:
            current["n0"] = n0_start
        cover_gap(current)
    if current is not None and close(current) is not None:
        segments.append(close(current))
        events.emit("video_segment", segment=events.segments_payload([segments[-1]], ratio, target.fps)[0])
    # Both ends of the film: the first segment backwards to the start and the last one forwards to the end,
    # frame by frame, while the picture matches at its offset.
    if segments:
        t = segments[0]
        f = t.n(t.a0, ratio) - 1
        while (
            f >= 0
            and crosses(f + 1, t.offset_frames)
            and (matches(f, t.offset_frames) or in_fade(f, t.offset_frames, -1))
        ):
            f -= 1
        if f + 1 < t.n(t.a0, ratio):
            covered_list[0] += t.n(t.a0, ratio) - (f + 1)
            t.a0 = max(0, int(round((f + 1 - t.offset_frames) / ratio)))
        t = segments[-1]
        f = t.n(t.a1, ratio) + 1
        while (
            f < len(target)
            and crosses(f, t.offset_frames)
            and (matches(f, t.offset_frames) or in_fade(f, t.offset_frames, +1))
        ):
            f += 1
        if f - 1 > t.n(t.a1, ratio):
            covered_list[0] += f - 1 - t.n(t.a1, ratio)
            t.a1 = min(len(source) - 1, int(round((f - 1 - t.offset_frames) / ratio)))
    progress_bar(_t("matching shots (target in order)"), 1, 1)
    log.info("")
    if covered_list[0]:
        log.info(
            _t(
                "  {0} frames in the ranges between segments and at the ends of the film covered frame by frame (shots with a dropped or repeated frame in the source)"
            ).format(covered_list[0])
        )
    # the same frame-by-frame extension rules, to extend the shots of different length
    video_engine.extend_rules = (matches, in_fade, crosses)
    return segments


def _close_segment(current, shots_dst: list, ratio: float, matched=None) -> Segment:
    """Segment with the matched target shots, expressed in source frames."""
    pairs, d = current["pairs"], current["d"]
    if matched is not None:
        matched.update(p[0] for p in pairs)
    a0 = int(round((current.get("n0", shots_dst[pairs[0][0]].start) - d) / ratio))
    a1 = int(round((current.get("n1", shots_dst[pairs[-1][0]].end) - d) / ratio))
    t = Segment(a0, a1, d, shots=len(pairs), confidence=float(np.mean([p[1] for p in pairs])))
    # shots that did not match, included because the next one does: (start, end frame) in the target
    t.interleaved = [(shots_dst[k].start, shots_dst[k].end) for k in current.get("interleaved", [])]
    t.matched_shots = {(shots_dst[k].start, shots_dst[k].end) for k, _ in pairs}  # whole shots matched
    return t


def merge_segments(segments: list, ratio: float):
    """Merges consecutive segments with the same offset: what lies between them is a low-match range, not an
    edit change. This is what the report and the project show (one source clip per segment); the audio
    has already been decided earlier, with the unmerged segments, and the ranges are flagged as
    UNVERIFIED.

    They are only merged with the SAME offset: a one-frame change is a segment change. The offset of the
    merged segment is that of its longest part."""
    tol = 0.5 if abs(ratio - 1) < 1e-6 else 1.0
    # a segment of half a second or less between two with the same offset (a flash, a 2-frame shot) is not an
    # edit change: it stays inside the unverified range
    segments = [
        t
        for k, t in enumerate(segments)
        if not (
            0 < k < len(segments) - 1
            and t.a1 - t.a0 + 1 <= 12
            and abs(segments[k - 1].offset_frames - segments[k + 1].offset_frames) <= tol
        )
    ]
    res = []
    for t in segments:
        u = res[-1] if res else None
        if u is not None and abs(u.offset_frames - t.offset_frames) <= tol and t.a0 > u.a1:
            longs = getattr(u, "_parts", [(u.a1 - u.a0 + 1, u.offset_frames)]) + [
                (t.a1 - t.a0 + 1, t.offset_frames)
            ]
            n_u, n_t = u.a1 - u.a0 + 1, t.a1 - t.a0 + 1
            u.confidence = (u.confidence * n_u + t.confidence * n_t) / (n_u + n_t)
            u.shots += t.shots
            u.a1 = t.a1
            u.interleaved = getattr(u, "interleaved", []) + getattr(t, "interleaved", [])
            u.different_length = getattr(u, "different_length", []) + getattr(t, "different_length", [])
            u.offset_frames = max(longs)[1]
            u._parts = longs
        else:
            res.append(t)
    return res


def sort_segments(segments: list, ratio: float):
    """Target order and no overlaps in the target (a target shot can only be in one segment; walking in
    order already guarantees it, this only trims the frame of a soft edge)."""
    segments = sorted(segments, key=lambda t: t.n(t.a0, ratio))
    for left, right in zip(segments, segments[1:]):
        while right.a0 <= right.a1 and right.n(right.a0, ratio) <= left.n(left.a1, ratio):
            right.a0 += 1
    return [t for t in segments if t.a1 >= t.a0]


def source_used_once(segments: list, source: Video, target: Video, ratio: float) -> list:
    """A source frame can only be used once in the whole film. If two segments use the same source frames
    (e.g. a logo that is at the start and at the end of both versions: the target start matched with the
    source end, because the picture is the same), the one that is out of the order of the film loses them: the
    one whose source position does not fit between the segments next to it in the target. On a tie, the
    shorter one. The loser is tried at the offset of the segments next to it (the order of the film): if its
    picture matches there, it keeps its frames with that offset; otherwise it is removed (a gap)."""
    segs = sorted(segments, key=lambda t: t.n(t.a0, ratio))
    frame_threshold = state.run.match_threshold - 0.10

    def in_order(k):
        t = segs[k]
        prev = segs[k - 1] if k > 0 else None
        nxt = segs[k + 1] if k + 1 < len(segs) else None
        return (prev is None or prev.a1 <= t.a0 + 2) and (nxt is None or t.a1 <= nxt.a0 + 2)

    def matches_at(t, d):
        """Source range of segment t at offset d, if its picture matches there (most of its comparable frames
        at least as similar as frame by frame), or None."""
        n0, n1 = t.n(t.a0, ratio), t.n(t.a1, ratio)
        a0, a1 = max(0, int(np.ceil((n0 - d) / ratio))), min(len(source) - 1, int((n1 - d) / ratio))
        if a1 < a0:
            return None
        sims = [
            source.sim(a, target, int(round(ratio * a + d)))
            for a in range(a0, a1 + 1)
            if source.valid[a] and target.valid[int(round(ratio * a + d))]
        ]
        if len(sims) < 5 or np.mean(np.array(sims) >= frame_threshold) < 0.8:
            return None
        return a0, a1

    changed, moved, removed = True, 0, 0
    while changed:
        changed = False
        for i in range(len(segs)):
            for j in range(i + 1, len(segs)):
                p, q = segs[i], segs[j]
                if p.a1 < q.a0 or q.a1 < p.a0:
                    continue  # they do not share source frames
                if j == i + 1 and p.a0 < q.a0 <= p.a1 < q.a1:
                    continue  # a few frames at the join of two segments in a row: split frame by frame later
                    # (extend_segments), not by moving a whole segment
                oi, oj = in_order(i), in_order(j)
                if oi != oj:
                    k = j if oi else i
                else:
                    k = i if (p.a1 - p.a0) < (q.a1 - q.a0) else j
                loser = segs[k]
                new = None
                for nb in [segs[x] for x in (k - 1, k + 1) if 0 <= x < len(segs)]:
                    if nb is loser or abs(nb.offset_frames - loser.offset_frames) < 0.5:
                        continue
                    r = matches_at(loser, nb.offset_frames)
                    if r is not None and not any(
                        t is not loser and not (r[1] < t.a0 or t.a1 < r[0]) for t in segs
                    ):
                        new = (nb.offset_frames, r)
                        break
                if new is not None:
                    loser.offset_frames, (loser.a0, loser.a1) = new[0], new[1]
                    moved += 1
                else:
                    segs.pop(k)
                    removed += 1
                changed = True
                break
            if changed:
                break
        segs = sorted(segs, key=lambda t: t.n(t.a0, ratio))
    if moved or removed:
        log.info(
            _t(
                "  {0} segments used source frames already used by another one: {1} moved to the offset of the segments next to them, {2} removed"
            ).format(moved + removed, moved, removed)
        )
    return sort_segments(segs, ratio)


def differences(segments: list, source: Video, target: Video, ratio: float):
    """Classifies what lies between consecutive common segments."""
    diffs = []
    edges = [None] + segments + [None]
    for left, right in zip(edges, edges[1:]):
        a_start = left.a1 + 1 if left else 0
        a_end = right.a0 - 1 if right else len(source) - 1
        n_start = left.n(left.a1, ratio) + 1 if left else 0
        n_end = right.n(right.a0, ratio) - 1 if right else len(target) - 1
        fa, fn = a_end - a_start + 1, n_end - n_start + 1
        if fa <= 0 and fn == 0:
            continue
        black = lambda v, x0, x1: (
            x1 >= x0
            and v.valid is not None
            and len(v.valid) > x1
            and float(np.mean(~v.valid[x0 : x1 + 1])) >= 0.8
        )
        if fa > 0 and fn > 0 and black(source, a_start, a_end) and black(target, n_start, n_end):
            # black (or a fade to black) in both versions, with different lengths: it is not replaced
            # material, it is the same transition, longer or shorter
            diffs.append(
                dict(
                    kind="black_longer" if fn > fa else "black_shorter",
                    a0=a_start,
                    a1=a_end,
                    n0=n_start,
                    n1=n_end,
                    frames_src=fa,
                    frames_dst=fn,
                )
            )
            continue
        if fn < 0:
            # The source shows frames it had already shown: they are extra.
            kind = "repeated_in_source"
            a_start, a_end = right.a0, right.a0 - fn - 1
            fa = a_end - a_start + 1
            right.a0 = a_end + 1
            n_start, n_end, fn = right.n(right.a0, ratio), right.n(right.a0, ratio) - 1, 0
        elif fa <= 0:
            kind = "missing_from_source"
        elif fn <= 0:
            kind = "extra_in_source"
        else:
            kind = "replaced"
        diffs.append(
            dict(kind=kind, a0=a_start, a1=a_end, n0=n_start, n1=n_end, frames_src=max(fa, 0), frames_dst=fn)
        )
    return diffs
