"""Building the synced audio: splices at silence and loudness matching (ITU-R BS.1770) of the reference audio."""

from __future__ import annotations

import argparse
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from .. import state
from ..i18n import _t
from ..log import log
from ..utils import OUTPUT_SR, progress_bar, timecode
from ..video.reader import Video
from .extraction import (
    DITHER_16,
    analyse_mix,
    audio_info,
    extract_audio,
    output_codec_args,
)

CLIP_CEILING_DB = -1.0  # the loudest a sample may get when a level is raised (see build_audio)


def audio_level(x_src: np.ndarray, sr: int = 8000):
    """Level (dB) of the source audio in 10 ms frames, to look for silences."""
    n = sr // 100
    m = len(x_src) // n
    e = (x_src[: m * n].astype(np.float64).reshape(m, n) ** 2).mean(axis=1)
    return 10 * np.log10(e + 1e-12)


DIGITAL_SILENCE = -119.0  # dB: frames at or below this are exact zeros (see audio_level), not noise


SCENE_AROUND = 3.0  # s at each side of a join: the scene whose ambient sound it is compared with


def quiet_level(level: np.ndarray) -> float:
    """Level (dB) of the quiet moments of the film (its quietest 10 %: pauses and ambient sound), without
    exact digital silence."""
    x = level[level > DIGITAL_SILENCE]
    return float(np.percentile(x, 10)) if len(x) else DIGITAL_SILENCE


def _in_silence(level: np.ndarray, i0: int, i1: int, nv: float, quiet: float) -> bool:
    """Is the stretch i0..i1 (10 ms frames) of the source audio, whose loudest moment is nv dB, silence?
    Exact digital silence always is. Otherwise both: nothing in it stands out from the ambient sound of its
    scene (it is no louder than the quiet tenth of the stretches of the same length around it) and that
    ambient sound is quiet for this film (pauses, room tone; not music or continuous dialogue)."""
    if nv <= DIGITAL_SILENCE:
        return True
    if nv > quiet:
        return False
    from numpy.lib.stride_tricks import sliding_window_view

    n = max(1, i1 - i0)
    k = int(SCENE_AROUND * 100)
    around = level[max(0, i0 - k) : i1 + k]
    if len(around) <= n:
        return False
    return nv <= float(np.percentile(sliding_window_view(around, n).max(axis=1), 10))


def splice_at_silence(
    left, right, level, args: argparse.Namespace, left_limit, right_limit, fps: float | None = None,
    quiet: float | None = None,
):
    """Small gap between two segments: instead of using the reference audio, the source audio is spliced at the
    nearby point where the stretch that has to be repeated (if the source is missing frames) or skipped
    (if it has extra frames) is as quiet as possible. Returns (point, level in dB, is_silence)."""

    e, b = left.end, right.start
    W = args.splice_search
    a0, a1 = max(left_limit, e - W), min(right_limit, b + W)
    if a1 <= a0:
        return None
    best = None
    # with fps, only on frame boundaries: so the project cut (which is frame-based) falls on the same point
    candidates = (
        np.arange(np.ceil(a0 * fps - 1e-9), np.floor(a1 * fps + 1e-9) + 1) / fps
        if fps
        else np.arange(a0, a1, 0.01)
    )
    for P in candidates:
        # source audio stretch that is repeated or skipped when splicing at P (+15 ms margin)
        o0, o1 = sorted((P - left.A, P - right.A))
        i0, i1 = int((o0 - 0.015) * 100), int(np.ceil((o1 + 0.015) * 100))
        if i0 < 0 or i1 > len(level) or i1 <= i0:
            continue
        nv = float(level[i0:i1].max())
        far = max(0.0, e - P, P - b)  # how far it is from the gap
        points = nv + 3.0 * far  # prefer quiet, and on a tie, near
        if best is None or points < best[0]:
            best = (points, float(P), nv, i0, i1)
    if best is None:
        return None
    _, P, nv, i0, i1 = best
    if quiet is None:
        quiet = quiet_level(level)
    return P, nv, _in_silence(level, i0, i1, nv, quiet)


def splice_joins(segs: list, args: argparse.Namespace, x_src: np.ndarray, fps: float):
    """Final pass, with the definitive delay of each range (after syncing it with the reference audio):
    - gaps of up to --splice-max seconds (0.5 by default) are always spliced with the source audio on both sides: they never get the reference audio;
    - each join between two source audio ranges with different delays is moved to the nearest quietest point (within --splice-search), on a frame boundary.
    Returns the adjusted ranges and leaves each join made in state.run.splices."""
    if x_src is None:
        return segs
    level = audio_level(x_src)
    quiet = quiet_level(level)
    log.info(_t("  quiet moments of the source audio (its quietest 10 %): {0:.0f} dB").format(quiet))
    segs = sorted(segs, key=lambda g: g.start)
    MAX = args.splice_max + 0.5 / fps
    state.run.splices.clear()
    for i in range(len(segs) - 1):
        left, right = segs[i], segs[i + 1]
        gap_item = right.start - left.end
        D = right.A - left.A
        if gap_item > MAX + 1e-9:
            continue  # a real gap: covered with reference audio
        if gap_item <= 1e-6 and abs(D) < 0.0005:
            continue  # continuous audio: nothing to splice
        r = splice_at_silence(left, right, level, args, left.start + 0.05, right.end - 0.05, fps, quiet)
        if r:
            P, nv, silence = r
            left.end = right.start = P
            state.run.splices.append(dict(t=P, D=D, level=nv, silence=silence))
    return [g for g in segs if g.end > g.start]


def _k_weighting(sr: int):
    """K-weighting filter (ITU-R BS.1770, like LUFS meters): it weights frequencies as the ear does, to
    compare perceived loudness rather than raw amplitude."""
    # high shelf (+4 dB above ~1.7 kHz) and high-pass (~38 Hz)
    f0, G, Q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    K = np.tan(np.pi * f0 / sr)
    Vh = 10 ** (G / 20)
    Vb = Vh**0.4996667741545416
    a0 = 1 + K / Q + K * K
    b1 = [(Vh + Vb * K / Q + K * K) / a0, 2 * (K * K - Vh) / a0, (Vh - Vb * K / Q + K * K) / a0]
    a1 = [1, 2 * (K * K - 1) / a0, (1 - K / Q + K * K) / a0]
    f0, Q = 38.13547087602444, 0.5003270373238773
    K = np.tan(np.pi * f0 / sr)
    a0 = 1 + K / Q + K * K
    b2 = [1, -2, 1]
    a2 = [1, 2 * (K * K - 1) / a0, (1 - K / Q + K * K) / a0]
    return (b1, a1), (b2, a2)


def _frame_loudness(x: np.ndarray, sr: int, k):
    """Loudness (dB) in 400 ms frames, K-weighted."""
    from scipy.signal import lfilter

    (b1, a1), (b2, a2) = k
    y = lfilter(b2, a2, lfilter(b1, a1, x))
    n = int(0.4 * sr)
    m = len(y) // n
    if m == 0:
        return np.array([])
    e = (y[: m * n].reshape(m, n) ** 2).mean(axis=1)
    return 10 * np.log10(e + 1e-12)


def _bs1770_weights(channels: int) -> np.ndarray:
    """Weight of each channel in the loudness (ITU-R BS.1770): the LFE does not count and the surrounds
    weigh 1.41. ffmpeg order: FL FR FC LFE SL SR (BL BR)."""
    if channels == 6:
        return np.array([1, 1, 1, 0, 1.41, 1.41])
    if channels == 8:
        return np.array([1, 1, 1, 0, 1.41, 1.41, 1.41, 1.41])
    return np.ones(channels)


def _multichannel_loudness(x: np.ndarray, sr: int, k):
    """Loudness (dB) in 400 ms frames of MULTICHANNEL audio, like a LUFS meter: the (K-weighted) energy of
    each channel is added with its weight. This way a 5.1 and a stereo mix compare correctly (averaging
    the channels distorts the loudness of the mix with fewer active channels, e.g. stereo reference audio
    inside a 5.1)."""
    from scipy.signal import lfilter

    if x.ndim == 1:
        x = x[:, None]
    (b1, a1), (b2, a2) = k
    n = int(0.4 * sr)
    m = len(x) // n
    if m == 0:
        return np.array([])
    e = np.zeros(m)
    for c, w in enumerate(_bs1770_weights(x.shape[1])):
        if w == 0 or not np.any(x[:, c]):
            continue
        y = lfilter(b2, a2, lfilter(b1, a1, x[:, c]))
        e += w * (y[: m * n].reshape(m, n) ** 2).mean(axis=1)
    return 10 * np.log10(e + 1e-12)


def quick_global_gain(
    segs: list, args: argparse.Namespace, speed_factor: float, sr: int = 16000, windows=30, long=20.0
):
    """Gain (dB) that matches the overall loudness of the reference audio to that of the source audio (BS.1770
    loudness of the complete mixes, with their channels), measured in a few windows spread over the
    common material: seconds instead of preparing the whole audio. For the project when the audio is not
    built."""
    k = _k_weighting(sr)
    usable = [g for g in segs if g.end - g.start >= long + 2]
    free_total = sum(g.end - g.start - long - 2 for g in usable)
    if not usable or free_total <= 0:
        return None
    from .extraction import trim_of

    trim = trim_of(state.run.loudness)  # (the source audio that clips, lowered as a whole)
    ca = audio_info(args.source, args.source_track)[1]
    cv = audio_info(args.reference, args.reference_track)[1]
    l_src_t, l_ref_t = [], []
    for i in range(windows):
        pos = free_total * (i + 0.5) / windows
        for g in usable:
            free = g.end - g.start - long - 2
            if pos <= free:
                t0 = g.start + 1 + pos
                break
            pos -= free
        try:
            a = np.frombuffer(
                extract_audio(
                    args.source,
                    args.source_track,
                    sr,
                    None,
                    speed_factor,
                    "f32le",
                    begin=max(0.0, (t0 - g.A) / speed_factor),
                    chunk_duration=long / speed_factor,
                    gain_db=trim,
                ),
                np.float32,
            )
            v = np.frombuffer(
                extract_audio(
                    args.reference, args.reference_track, sr, None, 1.0, "f32le", begin=t0, chunk_duration=long
                ),
                np.float32,
            )
        except subprocess.CalledProcessError:
            continue
        a, v = a[: len(a) // ca * ca].reshape(-1, ca), v[: len(v) // cv * cv].reshape(-1, cv)
        n = min(len(a), len(v))
        l_src_t.append(_multichannel_loudness(a[:n], sr, k))
        l_ref_t.append(_multichannel_loudness(v[:n], sr, k))
    if not l_src_t:
        return None
    return _integrated_difference(np.concatenate(l_src_t), np.concatenate(l_ref_t))


def _short_term(loud: np.ndarray) -> np.ndarray:
    """Short-term loudness (3.2 s windows, like the 'short-term' reading of LUFS meters) from the 400 ms
    frames."""
    if len(loud) < 8:
        return loud
    e = np.convolve(10 ** (loud / 10), np.ones(8) / 8, mode="valid")
    return 10 * np.log10(e + 1e-12)


def _integrated(loud: np.ndarray):
    """Integrated loudness (approx. LUFS) of a set of 400 ms frames, with the BS.1770 gates."""
    loud = loud[loud > -70]
    if len(loud) < 3:
        return None
    rel = 10 * np.log10(np.mean(10 ** (loud / 10))) - 10
    m = loud[loud > rel]
    return float(10 * np.log10(np.mean(10 ** ((m if len(m) else loud) / 10))))


def _integrated_difference(l_src: np.ndarray, l_ref: np.ndarray, minimum=10):
    """Integrated loudness difference (dB) between two signals measured on the same 400 ms frames, with the
    ITU-R BS.1770 gates (absolute -70, relative -10 LU). Only the frames where both are audible count.
    None if there are fewer than `minimum` usable frames."""
    n = min(len(l_src), len(l_ref))
    if n == 0:
        return None
    l_src, l_ref = l_src[:n], l_ref[:n]
    ok = (l_src > -70) & (l_ref > -70)
    if ok.sum() < minimum:
        return None

    def integrated(loud, m):
        g = 10 * np.log10(np.mean(10 ** (loud[m] / 10)))
        return g - 10

    m = ok & (l_src > integrated(l_src, ok)) & (l_ref > integrated(l_ref, ok))
    if m.sum() < minimum:
        m = ok
    return float(
        10 * np.log10(np.mean(10 ** (l_src[m] / 10))) - 10 * np.log10(np.mean(10 ** (l_ref[m] / 10)))
    )


# overall gain of the reference audio (dB) measured while building the audio: the one used in the project


def build_audio(
    segs: list, reference: Video, args: argparse.Namespace, speed_factor: float, reference_gain: float, out: Path
):
    """Builds the source audio over the reference duration following the plan.
    - Crossfaded joins: 10 ms between source audio clips (--crossfade) and 80 ms with the reference audio (--reference-fade); with 0, a hard cut.
    - In the gaps, the reference audio converted to the same channel layout, MATCHED IN EACH GAP to the surrounding source audio (up to 10 s before and after):
        perceived loudness (K-weighting, like LUFS meters), with crossfades at its joins (--reference-fade).
    out None: only the loudness of each unmatched range is computed (for the project), nothing is written.
    Returns the seconds covered and the list of ranges with the applied gain."""
    sr_orig, channels, layout = audio_info(args.source, args.source_track)
    # the audio is always built and exported at 48 kHz (ffmpeg resamples with soxr if available)
    sr = OUTPUT_SR
    mix = analyse_mix(args.source, args.source_track)
    cover_gaps = not args.silent_gaps
    log.info(_t("  source audio channel layout: {0}").format(mix.description))
    k = _k_weighting(sr)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True, dir=state.run.temp_dir) as tmp:  # (in the run's one)
        f_src, f_peak = Path(tmp) / "source.raw", Path(tmp) / "peak.txt"
        # the source audio that clips, lowered as a whole (measured in the analysis: reference_level), and extracted in
        # floating point, so that nothing is cut off at 0 dBFS; its loudest sample is checked again on the way (the
        # speed and pitch correction at this rate can give a slightly different one)
        from .extraction import read_peak, source_trim, trim_of

        trim = trim_of(state.run.loudness)
        extract_audio(
            args.source,
            args.source_track,
            sr,
            channels,
            speed_factor,
            "f32le",
            str(f_src),
            progress_label=_t("preparing the source audio at full quality"),
            keep_pitch=args.pitch == "keep",
            gain_db=trim,
            peak_file=f_peak,
        )
        x = np.memmap(f_src, np.float32, "r").reshape(-1, channels)
        peak = read_peak(f_peak)
        if trim:
            log.info(_t("  the source audio clips (peak {0:+.1f} dBFS): lowered {1:.1f} dB").format(
                float(state.run.loudness.get("source_peak_db") or 0.0), -trim))
        more = source_trim(peak)
        src_scale = 2**31 * 10 ** (more / 20)  # (in the scale of the 32-bit samples)
        if more:
            log.info((_t("  the source audio still clips here (peak {0:+.1f} dBFS): lowered {1:.1f} dB more") if trim else
                      _t("  the source audio clips (peak {0:+.1f} dBFS): lowered {1:.1f} dB")).format(peak, -more))  # fmt: skip
        ref_audio = None
        if cover_gaps:
            from .reference_level import heard_channels, spread

            # brought to the channels of the source audio as it is heard, in floating point: brought to integers,
            # ffmpeg would lower a mix of several channels so that it cannot clip (a 5.1 to stereo about 7.7 dB),
            # and it would not sound as the editor plays it nor as its level is measured (audio/reference_level)
            n_ref = heard_channels(mix)
            f_ref = Path(tmp) / "vo.raw"
            extract_audio(
                args.reference,
                args.reference_track,
                sr,
                n_ref,
                1.0,
                "f32le",
                str(f_ref),
                progress_label=_t("preparing the reference audio"),
            )
            ref_audio = np.memmap(f_ref, np.float32, "r").reshape(-1, n_ref)

        # the polarity of the source audio (audio/polarity: the option, or the one the analysis detected)
        from .polarity import effective

        sign = effective(getattr(args, "source_polarity", "auto"), state.run.source_polarity)
        if sign < 0:
            log.info(_t("  the source audio is inverted (its phase, against the reference audio)"))

        def read_source(start, end, A):
            out = np.zeros((end - start, channels), np.float64)
            start_from = start - int(round(A * sr))
            a, b = max(start_from, 0), min(start_from + (end - start), len(x))
            if b > a:
                out[a - start_from : b - start_from] = x[a:b]
            out = np.rint(out * src_scale)  # (to 32-bit samples, rounded as ffmpeg does)
            return -out if sign < 0 else out

        def read_reference(start, end):
            out = np.zeros((end - start, channels), np.float64)
            if ref_audio is None:
                return out
            a, b = max(0, min(start, len(ref_audio))), max(0, min(end, len(ref_audio)))
            if b <= a:
                return out
            out[a - start : b - start] = spread(np.rint(ref_audio[a:b].astype(np.float64) * 2**31), mix)  # (32-bit samples)
            return out

        # blocks covering the whole reference
        total = int(round(len(reference) / reference.fps * sr))
        blocks, pos = [], 0
        gains, clip_of = [], []  # level of each block (set in the editor) and its clip
        for s in segs:
            i0, i1 = max(int(round(s.start * sr)), pos), min(int(round(s.end * sr)), total)
            if i1 <= i0:
                continue
            if i0 > pos:
                blocks.append([pos, i0, None])
                gains.append(1.0)
                clip_of.append(None)
            blocks.append([i0, i1, s.A])
            gains.append(10 ** (float(getattr(s, "gain_db", 0.0) or 0.0) / 20))
            clip_of.append(s)
            pos = i1
        if total > pos:
            blocks.append([pos, total, None])
            gains.append(1.0)
            clip_of.append(None)
        # the ranges left silent in the editor: inside the ranges without source audio, blocks of silence
        # (no reference audio there; the crossfades with them are fades to and from silence)
        blank = [False] * len(blocks)
        silent = sorted((int(round(float(a) * sr)), int(round(float(b) * sr))) for a, b in state.run.blank_ranges)
        if silent:
            nb, ng, nc, nk = [], [], [], []
            for (start, end, A), g, c in zip(blocks, gains, clip_of):
                if A is not None:
                    nb.append([start, end, A]), ng.append(g), nc.append(c), nk.append(False)
                    continue
                p = start
                for s0, s1 in silent:
                    s0, s1 = max(s0, p), min(s1, end)
                    if s1 <= s0:
                        continue
                    if s0 > p:
                        nb.append([p, s0, None]), ng.append(1.0), nc.append(None), nk.append(False)
                    nb.append([s0, s1, None]), ng.append(0.0), nc.append(None), nk.append(True)
                    p = s1
                if end > p:
                    nb.append([p, end, None]), ng.append(1.0), nc.append(None), nk.append(False)
            blocks, gains, clip_of, blank = nb, ng, nc, nk
        # the reference audio clips moved in the editor (audio/refpieces): cut where it cut them, each one plays the
        # reference audio shifted by its offset (in samples)
        from . import refpieces

        offs = [0] * len(blocks)
        if state.run.gap_offsets or state.run.ref_cuts:
            cuts = [float(c) * sr for c in state.run.ref_cuts]
            ofs = [{"a": float(e["a"]) * sr, "b": float(e["b"]) * sr, "D": float(e["D"])} for e in state.run.gap_offsets]
            nb, ng, nc, nk, no = [], [], [], [], []
            for (start, end, A), g, c, bk in zip(blocks, gains, clip_of, blank):
                if A is not None or bk:
                    nb.append([start, end, A]), ng.append(g), nc.append(c), nk.append(bk), no.append(0)
                    continue
                for p, q, D in refpieces.split([(start, end)], cuts, ofs):
                    p, q = int(round(p)), int(round(q))
                    if q > p:
                        nb.append([p, q, None]), ng.append(g), nc.append(None), nk.append(False), no.append(int(round(D * sr)))
            blocks, gains, clip_of, blank, offs = nb, ng, nc, nk, no

        def gap_override(start, end):
            """Level over the automatic one set in the editor for the reference audio range [start, end)."""
            return sum(float(e["gain_db"]) for e in state.run.gap_gains if start <= float(e["t"]) * sr < end)

        # baseline loudness: INTEGRATED loudness (like a LUFS meter) of the source audio versus the reference
        # audio over all the common material. The integrated value is used rather than the frame-by-frame
        # median because modern reference audio usually has much more dynamic range than older source audio:
        # matching the median left the loud passages of the reference audio (music, distributor logos) 3-6 dB
        # above the source audio.
        g_overall = 20 * np.log10(max(reference_gain, 1e-6))
        ceiling = None
        ref = state.run.loudness  # (measured in the analysis: the level of each range is reference_level's)
        if cover_gaps and ref:
            g_overall = float(ref["gain_db"])
            state.run.reference_gain_db = g_overall
        if cover_gaps and not ref:  # (an analysis from before: measured here, as then)
            l_src_t, l_ref_t, short_t = [], [], []
            n_common = sum(b[1] - b[0] for b in blocks if b[2] is not None)
            done = 0
            for start, end, A in blocks:
                if A is None:
                    continue
                for t0 in range(start, end, 60 * sr):
                    t1 = min(end, t0 + 60 * sr)
                    progress_bar(_t("measuring the loudness of the source and reference audio"), done, n_common)
                    done += t1 - t0
                    x_src_, xv_ = read_source(t0, t1, A) / 2**31, read_reference(t0, t1) / 2**31
                    l_src_t.append(_multichannel_loudness(x_src_, sr, k))
                    l_ref_t.append(_multichannel_loudness(xv_, sr, k))
                    short_t.append(_short_term(l_src_t[-1]))
            progress_bar(_t("measuring the loudness of the source and reference audio"), 1, 1)
            log.info("")
            empty = np.array([])
            g_mix = _integrated_difference(
                np.concatenate(l_src_t) if l_src_t else empty, np.concatenate(l_ref_t) if l_ref_t else empty
            )
            # goal: the overall loudness of the reference audio equal to the overall loudness of the source audio
            # (BS.1770 integrated loudness of both complete mixes over the common material)
            g = g_mix
            if g is not None:
                g_overall = float(np.clip(g, -30, 30))
                state.run.reference_gain_db = g_overall
                msg = (
                    _t(
                        "  loudness: reference audio lowered by {0:.1f} dB to match the overall loudness of the source audio"
                    )
                    if g_overall < 0
                    else _t(
                        "  loudness: reference audio raised by {0:.1f} dB to match the overall loudness of the source audio"
                    )
                )
                log.info(msg.format(abs(g_overall)))
            # ceiling: the loudest the source audio gets in the film (the loudest moment of its short-term
            # loudness). The reference audio of an unmatched range (its loudest moment too) does not go above it.
            short = np.concatenate(short_t) if short_t else empty
            short = short[short > -70]
            ceiling = float(short.max()) if len(short) >= 10 else None
            if ceiling is not None:
                log.info(
                    _t(
                        "  ceiling for the reference audio: {0:.1f} LUFS short-term (the loudest moment of the source audio)"
                    ).format(ceiling)
                )

        # adjustment of each range to its surroundings (up to 10 s before and after): a local loudness
        # correction of at most ±3 dB over the overall baseline
        CONTEXT = 10 * sr
        LOCAL_MAX = 3.0
        limited = set()
        settings = {}
        report_rows = []
        n_gaps = sum(1 for i, b in enumerate(blocks) if b[2] is None and not blank[i])
        done_list = 0
        reader = None
        if cover_gaps and ref and n_gaps:
            from .reference_level import Reader, range_level

            reader = Reader(args.source, args.source_track, args.reference, args.reference_track, speed_factor,
                            args.pitch == "keep", trim, mix)  # fmt: skip
        # the equalization of each range (audio/eq: the same as the editor's and the preview's)
        from . import eq

        curves = {}
        eq_auto = getattr(args, "reference_eq", "auto") != "off"
        eq_prof = None
        if cover_gaps and n_gaps and (state.run.eq or state.run.gap_eq):
            ps = eq.load_profile(args.source, args.source_track, speed_factor, args.reference)
            pt = eq.load_profile(args.reference, args.reference_track, 1.0, args.reference)
            eq_prof = (ps, pt) if ps is not None and pt is not None else None

        def eq_side(j):
            if not 0 <= j < len(blocks) or blocks[j][2] is None:
                return None
            return (blocks[j][0] / sr, blocks[j][1] / sr, blocks[j][2])
        for i, (start, end, A) in enumerate(blocks):
            if A is not None or not cover_gaps or blank[i]:
                continue
            progress_bar(_t("matching the loudness of the reference audio"), done_list, n_gaps)
            done_list += 1
            manual = next((e for e in state.run.gap_eq if start <= float(e["t"]) * sr < end), None)
            c = eq.range_curve(start / sr, end / sr, eq_side(i - 1), eq_side(i + 1), i == 0 or i == len(blocks) - 1,
                               state.run.eq, eq_prof, speed_factor, args.pitch == "keep", manual, eq_auto)  # fmt: skip
            if c is not None and np.abs(c).max() >= 0.05:
                curves[i] = c
            if reader is not None:  # (the same calculation as the editor's)

                def side(j):
                    if not 0 <= j < len(blocks) or blocks[j][2] is None:
                        return None
                    c = clip_of[j]
                    return (blocks[j][0] / sr, blocks[j][1] / sr, blocks[j][2],
                            float(getattr(c, "gain_db", 0.0) or 0.0) if c is not None else 0.0)  # fmt: skip

                lv = range_level(reader, start / sr, end / sr, side(i - 1), side(i + 1), ref,
                                 gap_override(start, end), i == 0 or i == len(blocks) - 1, offs[i] / sr)  # fmt: skip
                settings[i] = 10 ** (lv["total"] / 20)
                report_rows.append((start / sr, end / sr, lv["total"], lv["ceiling"] < 0 or lv["clip"] < 0))
                continue
            src_mc, ref_mc = [], []
            for j, side in ((i - 1, "left"), (i + 1, "right")):
                if not 0 <= j < len(blocks) or blocks[j][2] is None:
                    continue
                b0, b1, Aj = blocks[j]
                c0, c1 = (max(b0, b1 - CONTEXT), b1) if side == "left" else (b0, min(b1, b0 + CONTEXT))
                if c1 - c0 < sr:
                    continue
                x_src_, xv_ = read_source(c0, c1, Aj) * gains[j], read_reference(c0, c1)
                src_mc.append(x_src_ / 2**31)
                ref_mc.append(xv_ / 2**31)
            g_db = g_overall
            if src_mc:
                l_src, l_ref = (
                    _multichannel_loudness(np.concatenate(src_mc), sr, k),
                    _multichannel_loudness(np.concatenate(ref_mc), sr, k),
                )
                # in the ranges at the start and end (distributor logos, credits) the surroundings do not
                # resemble what plays in the range: only the overall baseline
                edge = i == 0 or i == len(blocks) - 1
                local = None if edge else _integrated_difference(l_src, l_ref, minimum=8)
                corr = float(np.clip(local - g_overall, -LOCAL_MAX, LOCAL_MAX)) if local is not None else 0.0
                g_db = g_overall + corr
            # ceiling: the reference audio of the unmatched range (its loudest short-term moment) does not exceed
            # the loudest the source audio gets in the film (e.g. a logo or credits that are much louder in
            # the reference audio than the source mix)
            if ceiling is not None:
                st = _short_term(_multichannel_loudness(read_reference(start - offs[i], end - offs[i]) / 2**31, sr, k))
                st = st[st > -70]
                if len(st):
                    excess = float(st.max()) + g_db - ceiling
                    if excess > 0:
                        g_db -= excess
                        limited.add(i)
            g_db += gap_override(start, end)  # the editor's correction goes over everything else
            settings[i] = 10 ** (g_db / 20)
            report_rows.append((start / sr, end / sr, g_db, i in limited))  # (start, end, gain, limited)
        if n_gaps and cover_gaps:
            progress_bar(_t("matching the loudness of the reference audio"), 1, 1)
            log.info("")

        def matched_reference(i, t0, t1):
            """Reference audio of [t0, t1) with the loudness and the equalization of unmatched range i (shifted by
            its offset: a reference audio clip moved in the editor)."""
            o = offs[i]

            def shifted(a, b):
                return read_reference(a - o, b - o)

            if i in curves:
                return eq.apply(shifted, t0, t1, curves[i], sr) * settings.get(i, 1.0)
            return shifted(t0, t1) * settings.get(i, 1.0)

        # no clipping: a range whose level would take its loudest sample over -1 dBFS (the reference audio
        # raised to match the source, or a level set in the editor) gets its level lowered just enough, the
        # whole range at once (its sound is not changed, only its level); it is never lowered below its
        # original level
        ceiling_peak = 10 ** (CLIP_CEILING_DB / 20) * 2**31
        lowered = []
        for i, (start, end, A) in enumerate(blocks):
            g = settings.get(i, 1.0) if A is None else gains[i]
            if g <= 1.0 or blank[i] or (A is None and reader is not None):  # (reference_level already did it)
                continue
            peak = 0.0
            for t0 in range(start, end, 60 * sr):
                t1 = min(end, t0 + 60 * sr)
                data = read_reference(t0 - offs[i], t1 - offs[i]) if A is None else read_source(t0, t1, A)
                if len(data):
                    peak = max(peak, float(np.abs(data).max()))
            if peak * g <= ceiling_peak:
                continue
            g_new = max(ceiling_peak / peak, 1.0)
            if A is None:
                settings[i] = g_new
                report_rows = [(a, b, 20 * np.log10(g_new) if abs(a - start / sr) < 1e-9 else gg, c)
                               for a, b, gg, c in report_rows]  # fmt: skip
            else:
                gains[i] = g_new
            lowered.append((start / sr, end / sr, 20 * np.log10(g), 20 * np.log10(g_new)))
        if lowered:
            log.info(_t("  level lowered in {0} ranges so that the audio does not clip:").format(len(lowered)))
            for a, b, g0, g1 in lowered[:30]:
                log.info(_t("    {0} -> {1}  {2:+.1f} dB -> {3:+.1f} dB").format(timecode(a), timecode(b), g0, g1))
            if len(lowered) > 30:
                log.info(_t("    ... and {0} more").format(len(lowered) - 30))
        f_short = int(args.crossfade / 1000 * sr)
        f_ref = int(args.reference_fade / 1000 * sr)
        fades = [
            f_ref if (blocks[i][2] is None or blocks[i + 1][2] is None) else f_short
            for i in range(len(blocks) - 1)
        ] + [0]
        # the automatic crossfades whose length was changed in the editor: at the start of a clip (with what
        # comes before it), or at the end of a clip that has no source clip after it
        for i in range(len(blocks) - 1):
            xi = getattr(clip_of[i + 1], "xfade_in", None) if clip_of[i + 1] is not None else None
            xo = getattr(clip_of[i], "xfade_out", None) if clip_of[i] is not None and clip_of[i + 1] is None else None
            if xi is not None:
                fades[i] = int(float(xi) / 1000 * sr)
            elif xo is not None:
                fades[i] = int(float(xo) / 1000 * sr)
        # the fades set in the editor: each one inside its own clip, to silence (fade out, ending at the cut)
        # or from silence (fade in, starting at the cut), constant power; at that cut no crossfade, and the
        # other side, if it has no fade, a very short one (10 ms) so that it does not click
        anti = int(0.010 * sr)
        env = [[0, 0] for _ in blocks]  # per block: samples of fade in, of fade out
        for i in range(len(blocks)):
            fi = getattr(clip_of[i], "fade_in", None) if clip_of[i] is not None else None
            fo = getattr(clip_of[i], "fade_out", None) if clip_of[i] is not None else None
            if fi:
                env[i][0] = int(float(fi) / 1000 * sr)
            if fo:
                env[i][1] = int(float(fo) / 1000 * sr)
        for i in range(len(blocks) - 1):
            if env[i][1] or env[i + 1][0]:
                fades[i] = 0
                env[i][1] = env[i][1] or anti
                env[i + 1][0] = env[i + 1][0] or anti
        # the shape of each fade and crossfade (audio/fadecurve; constant power unless changed in the editor)
        from .fadecurve import DEFAULT, gain as curve_gain

        env_curve = [(getattr(c, "fade_in_curve", None) or DEFAULT, getattr(c, "fade_out_curve", None) or DEFAULT)
                     if c is not None else (DEFAULT, DEFAULT) for c in clip_of]  # fmt: skip
        xcurve = []
        for i in range(len(blocks) - 1):
            nxt, cur = clip_of[i + 1], clip_of[i]
            k = getattr(nxt, "xfade_in_curve", None) if nxt is not None else None
            if k is None and cur is not None and nxt is None:
                k = getattr(cur, "xfade_out_curve", None)
            xcurve.append(k or DEFAULT)
        xcurve.append(DEFAULT)
        # each crossfade centred on its cut, or where it was moved to in the editor (audio/crossfade): `pre`
        # samples before the cut and `post` after it
        from .crossfade import split

        pre, post = [0] * len(blocks), [0] * len(blocks)
        for i in range(len(blocks) - 1):
            if not fades[i]:
                continue
            nxt, cur = clip_of[i + 1], clip_of[i]
            sh = getattr(nxt, "xfade_in_shift", None) if nxt is not None else None
            if sh is None and cur is not None and nxt is None:
                sh = getattr(cur, "xfade_out_shift", None)
            b0, b1 = split(fades[i] / sr, float(sh or 0) / 1000, (blocks[i][1] - blocks[i][0]) / sr,
                           (blocks[i + 1][1] - blocks[i + 1][0]) / sr)  # fmt: skip
            pre[i], post[i] = int(round(b0 * sr)), int(round(b1 * sr))
            fades[i] = pre[i] + post[i]
        # how the audio is put together, for the project with its effects (--project-effects): each range with its
        # level, its fades and the crossfade at each cut, in seconds
        state.run.mix_plan = dict(
            blocks=[dict(start=start / sr, end=end / sr, A=A, blank=bool(blank[i]), D=offs[i] / sr,
                         gain_db=None if blank[i] else float(20 * np.log10(max(gains[i] if A is not None else
                                                                                settings.get(i, 1.0), 1e-9))),
                         fade_in=env[i][0] / sr, fade_out=env[i][1] / sr, fade_in_curve=env_curve[i][0],
                         fade_out_curve=env_curve[i][1])
                    for i, (start, end, A) in enumerate(blocks)],
            cuts=[dict(t=blocks[i][1] / sr, pre=pre[i] / sr, post=post[i] / sr, curve=xcurve[i])
                  for i in range(len(blocks) - 1)],
            silent_gaps=not cover_gaps,
        )  # fmt: skip
        # writing with crossfades (out None: only the plan and the levels, nothing is written)
        if out is None:
            x = ref_audio = None  # release the memory-mapped files before the folder is deleted
            return _unmatched_report(report_rows, mix, args)
        enc = subprocess.Popen(
            ["ffmpeg", "-v", "error", "-y", "-f", "s32le", "-ar", str(sr), "-ac", str(channels), "-i", "-"]
            + (["-channel_layout", layout] if layout else [])
            + (["-af", DITHER_16] if state.run.bits == 16 else [])
            + output_codec_args(out)
            + [str(out)],
            stdin=subprocess.PIPE,
        )
        CHUNK = sr * 30
        slope = None
        import time

        scale_start = time.time()
        for i, (start, end, A) in enumerate(blocks):
            progress_bar(_t("writing the final audio"), start, total, scale_start)
            fade_in = fades[i - 1] if i > 0 else 0
            fade_out = fades[i]
            # the block is written from `pre` samples before its start (where its crossfade with the one before
            # begins) to `pre` samples before its end, and read fade_out samples further (it goes on under the
            # crossfade with the next one, which mixes them in)
            s_eff, e_eff = start - (pre[i - 1] if i > 0 else 0), end - pre[i]
            for t0 in range(s_eff, e_eff, CHUNK):
                t1 = min(e_eff, t0 + CHUNK)
                extra = fade_out if t1 == e_eff else 0
                if blank[i]:
                    data = np.zeros((t1 + extra - t0, channels), np.float64)
                elif A is None:
                    data = matched_reference(i, t0, t1 + extra)
                else:
                    data = read_source(t0, t1 + extra, A) * gains[i]
                n_in, n_out = env[i]
                if n_in or n_out:
                    data = np.asarray(data, dtype=np.float64)
                    pos = np.arange(t0, t0 + len(data)) - start  # samples from the start of the block
                    if n_in and pos[0] < n_in:
                        k = min(len(data), n_in - pos[0])
                        if env_curve[i][0] == DEFAULT:
                            data[:k] *= np.sin(pos[:k] / n_in * np.pi / 2)[:, None]
                        else:
                            data[:k] *= curve_gain(env_curve[i][0], pos[:k] / n_in)[:, None]
                    if n_out:
                        left = end - np.arange(t0, t0 + len(data))  # samples to the end of the block
                        m = (left <= n_out) & (left > 0)
                        if env_curve[i][1] == DEFAULT:
                            data[m] *= np.sin(left[m] / n_out * np.pi / 2)[:, None]
                        else:
                            data[m] *= curve_gain(env_curve[i][1], left[m] / n_out)[:, None]
                        data[left <= 0] = 0.0
                if slope is not None and t0 == s_eff and fade_in:
                    n = min(fade_in, len(data), len(slope))
                    # constant power (as Premiere): the one that goes out by the cosine, the one that comes in by the
                    # sine (the sum keeps its loudness when the two are different sounds)
                    if xcurve[i - 1] == DEFAULT:
                        ang = np.linspace(0, np.pi / 2, n)[:, None]
                        data[:n] = slope[:n] * np.cos(ang) + data[:n] * np.sin(ang)
                    else:  # (another shape chosen in the editor: audio/fadecurve)
                        u = np.linspace(0, 1, n)
                        data[:n] = slope[:n] * curve_gain(xcurve[i - 1], 1 - u)[:, None] + data[:n] * curve_gain(xcurve[i - 1], u)[:, None]
                enc.stdin.write(np.clip(data[: t1 - t0], -(2**31), 2**31 - 1).astype(np.int32).tobytes())
                if t1 == e_eff:
                    slope = data[t1 - t0 :]
        enc.stdin.close()
        enc.wait()
        progress_bar(_t("writing the final audio"), 1, 1)
        log.info("")
        x = ref_audio = None  # release the memory-mapped files before the folder is deleted
    return _unmatched_report(report_rows, mix, args)


def _unmatched_report(report_rows, mix, args: argparse.Namespace):
    """Prints the unmatched ranges covered with the reference audio and the level applied to each."""
    covered_seconds = sum(x[1] - x[0] for x in report_rows)
    if report_rows:
        log.info(
            _t(
                "  unmatched ranges covered with the reference audio in {0}, matched to the loudness of the surrounding audio:"
            ).format(_t(mix.effective))
        )
        for a, b, g, capped in report_rows[:30]:
            log.info(
                _t("    {0} -> {1}  level {2:+.1f} dB").format(timecode(a), timecode(b), g)
                + (_t("  (limited to the source audio ceiling)") if capped else "")
            )
        if len(report_rows) > 30:
            log.info(_t("    ... and {0} more").format(len(report_rows) - 30))
    return covered_seconds, report_rows
