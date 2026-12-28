"""The editor's changes: saving them in the analysis and measuring how well an audio clip matches.

The editor changes the picture segments (source frames a0..a1 and their offset) and the source audio clips
(reference range and offset A). Everything else in the analysis is worked out again from them, as the analysis
itself does: the times of each segment, the differences between the segments (what lies between two of
them), the source times of each audio clip and the joins between clips at different offsets. The first time
an analysis is saved from the editor, a copy of it as the analysis made it is kept next to it
(name.analysis.original.json).
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import numpy as np

AUDIO = {}  # audio for measuring of each video (path, mtime) -> (samples 8 kHz, speed)


def _measure_audio(path: str, reference: str):
    """The audio the analysis keeps of a video (8 kHz, at the speed it was measured), or None. reference: the
    reference video, whose work folder keeps it."""
    p = Path(path)
    from .data import audio_cache

    cache = audio_cache(p, ".measure_audio.npz", reference)
    if not p.is_file() or not cache.is_file():
        return None
    key = (str(cache), cache.stat().st_mtime)
    if key not in AUDIO:
        with np.load(cache) as d:
            x, sr, speed = d["x"], int(d["sr"]), float(d["speed"])
        if sr != 8000:
            return None
        if len(AUDIO) >= 2:  # the two videos of the open analysis are enough
            AUDIO.clear()
        AUDIO[key] = (x, speed)
    return AUDIO[key]


def _source_window(x: np.ndarray, t0: float, n: int, A: float, k: float, sr: int):
    """n samples of the source audio for reference time t0 on, with the clip offset A (reference time t plays source
    time t - A); k: speed of the analysis / speed of the saved audio (1 when they are the same)."""
    idx = np.round(((t0 + np.arange(n) / sr) - A) * k * sr).astype(np.int64)
    if idx[0] < 0 or idx[-1] >= len(x):
        return None
    return x[idx]


NOISE = {}  # reliability that a window reaches by chance in each film (pair of videos)


def _noise(x_src, x_ref, k: float, key) -> float:
    """As the analysis does (audio.sync._noise_level): windows spread over the film measured with the source
    a third of the film away from where it is; the highest reliability they reach (99th percentile) is what
    chance gives in this film. Measured once per pair of videos."""
    from ..audio.measure import measure_delay

    if key in NOISE:
        return NOISE[key]
    sr, L = 8000, 6 * 8000
    total = len(x_ref) / sr
    rel = []
    for t in np.linspace(10, max(10.0, total - 16), 100):
        p = int(round(t * sr))
        shift = total / 3 if t > total / 2 else -total / 3  # towards the side where the source exists
        seg = _source_window(x_src, p / sr, L, shift, k, sr)
        ref = x_ref[p : p + L]
        if seg is None or len(ref) < L or np.std(ref) < 1e-4 or np.std(seg) < 1e-4:
            continue
        rel.append(measure_delay(ref, seg, int(0.5 * sr), sr)[1])
    NOISE[key] = float(np.quantile(rel, 0.99)) if len(rel) >= 20 else 0.0
    return NOISE[key]


def audio_match(d: dict, source: str, reference: str, start: float, end: float, A: float) -> dict:
    """How well the source audio of a clip matches the reference audio with offset A: the one measurement of the
    analysis (audio.sync.measure_clips), with its noise level, on the audio it measured. The reliability-weighted
    median of the deviations of its windows is the correction that best fits the whole clip; their lowest and
    highest show whether the clip keeps one offset."""
    from ..audio.sync import AUDIO_WINDOW, measure_clips

    xs, xt = _measure_audio(source, reference), _measure_audio(reference, reference)
    if xs is None or xt is None:
        return {"ok": False, "error": "no_audio"}
    (x_src, sp_src), (x_ref, _) = xs, xt
    if int(d.get("source_polarity") or 1) < 0:  # (measured as the analysis measured it: audio/polarity)
        x_src = -x_src
    sr = 8000
    speed = float(d.get("audio_speed") or d.get("speed") or 1.0)
    k = speed / sp_src if sp_src else 1.0
    if end - start < AUDIO_WINDOW:
        return {"ok": False, "error": "short"}
    if abs(k - 1) > 1e-9:  # (kept at another speed: as at the analysis speed)
        idx = np.round(np.arange(int(len(x_src) / k)) * k).astype(np.int64)
        x_src = x_src[idx[idx < len(x_src)]]
    noise = d.get("audio_noise")
    if noise is None:  # (an analysis from before it was kept: estimated)
        noise = _noise(x_src, x_ref, 1.0, (source, reference, round(k, 9)))
    r = measure_clips(np.asarray(x_src, np.float32), np.asarray(x_ref, np.float32), sr, [(start, end, A)], float(noise),
                      parallel=False)[0]  # fmt: skip
    out = {"ok": True, "windows": r["windows"], "measured": r["measured"], "noise": float(noise)}
    if "deviation" in r:
        out.update({k_: r[k_] for k_ in ("deviation", "reliability", "low", "high")})
    return out


class _Frames:
    """Only the number of frames of a video (what engine.differences needs without the pictures)."""

    valid = None

    def __init__(self, n: int):
        self.n = n

    def __len__(self):
        return self.n


def blank_ranges(blanks, clips) -> list:
    """The ranges left silent in the editor, sorted and joined, without the parts where a source clip plays
    (there the clip is heard): [[start, end], ...] in seconds."""
    rs = sorted([float(a), float(b)] for a, b in blanks or [] if float(b) - float(a) > 1e-6)
    joined = []
    for a, b in rs:
        if joined and a <= joined[-1][1] + 1e-6:
            joined[-1][1] = max(joined[-1][1], b)
        else:
            joined.append([a, b])
    out = []
    for a, b in joined:
        for c in sorted(clips, key=lambda c: float(c["start"])):
            s, e = float(c["start"]), float(c["end"])
            if e <= a or s >= b:
                continue
            if s > a:
                out.append([a, s])
            a = max(a, e)
            if a >= b:
                break
        if b - a > 1e-6:
            out.append([a, b])
    return out


KEEP = object()  # (forced_subs not given: the analysis keeps the one it has)


def apply_edits(d: dict, segments: list, audio: list, source: str = "", markers=None, gap_gains=None, blanks=None,
                gap_eq=None, ref_markers=None, gap_offsets=None, ref_cuts=None, forced_subs=KEEP) -> dict:  # fmt: skip
    """The analysis d with the editor's segments and audio clips, and everything worked out from them.
    forced_subs: the recipe of the forced subtitles (output/forced_subs), None to remove it."""
    from ..audio.mixing import _in_silence, audio_level, quiet_level
    from ..video.engine import differences
    from ..video.segments import Segment

    fps_s, fps_t = float(d["source"]["fps"]), float(d["reference"]["fps"])
    ratio = float(d["ratio"])
    speed = float(d.get("audio_speed") or d.get("speed") or 1.0)
    segs = []
    for x in sorted(segments, key=lambda x: ratio * x["a0"] + x["offset_frames"]):
        t = Segment(int(x["a0"]), int(x["a1"]), float(x["offset_frames"]), shots=int(x.get("shots", 0)),
                    confidence=float(x.get("confidence", 0)))  # fmt: skip
        t.interleaved = [tuple(v) for v in x.get("non_matching_shots", [])]
        t.different_length = [tuple(v) for v in x.get("different_length_shots", [])]
        t.edited = bool(x.get("edited"))
        t.markers = [dict(m) for m in x.get("markers", []) if t.a0 <= int(m.get("a", -1)) <= t.a1]  # the clip's markers
        segs.append(t)
    diffs = differences(segs, _Frames(int(d["source"]["frames"])), _Frames(int(d["reference"]["frames"])), ratio)
    d = dict(d)
    d["segments"] = [
        dict(
            a0=t.a0, a1=t.a1, offset_frames=t.offset_frames, shots=t.shots, confidence=t.confidence,
            source_start=t.a0 / fps_s, source_end=(t.a1 + 1) / fps_s,
            reference_start=t.n(t.a0, ratio) / fps_t, reference_end=(t.n(t.a1, ratio) + 1) / fps_t,
            frames=t.a1 - t.a0 + 1, offset_seconds=t.offset_frames / fps_t,
            non_matching_shots=[list(v) for v in t.interleaved],
            different_length_shots=[list(v) for v in t.different_length],
            **({"edited": True} if t.edited else {}),
            **({"markers": t.markers} if t.markers else {}),
        )
        for t in segs
        if t.a1 >= t.a0
    ]  # fmt: skip
    d["differences"] = diffs
    clips = []
    for g in sorted(audio, key=lambda g: g["start"]):
        if g["end"] - g["start"] <= 1e-6:
            continue
        c = {k: g[k] for k in ("start", "end", "A", "measured", "method", "confidence", "visual") if k in g}
        for k in ("A_picture", "A_wave", "inherited"):  # the two syncs to choose from (audio/sync.picture_offsets)
            if g.get(k) is not None:
                c[k] = g[k]
        if g.get("cut"):  # a split made in the editor: here a new clip starts, even with the same offset
            c["cut"] = True
        if g.get("gain_db"):  # level set in the editor (dB)
            c["gain_db"] = float(g["gain_db"])
        for k in ("fade_in", "fade_out", "xfade_in", "xfade_out", "xfade_in_shift", "xfade_out_shift"):  # fades and
            # crossfades set in the editor (ms): their lengths and where they were moved to
            if g.get(k) is not None:
                c[k] = float(g[k])
        for k in ("fade_in_curve", "fade_out_curve", "xfade_in_curve", "xfade_out_curve"):  # their shapes (audio/fadecurve)
            if g.get(k):
                c[k] = str(g[k])
        for k in ("start", "end", "A"):  # numbers as they came (so an untouched clip stays exactly the same)
            c[k] = g[k] if isinstance(g[k], (int, float)) else float(g[k])
        if g.get("edited"):
            c["edited"] = True
        marks = [dict(m) for m in g.get("markers", []) if c["start"] - 1e-9 <= float(m.get("s", 0)) + c["A"] < c["end"]]
        if marks:  # the markers of the clip (at a time of its source audio: s = t - A)
            c["markers"] = marks
        c["source_start"] = (c["start"] - c["A"]) / speed
        c["source_end"] = (c["end"] - c["A"]) / speed
        clips.append(c)
    d["audio"] = clips
    # joins between two clips that touch at different offsets: the ones the analysis made stay as they were;
    # a new one gets the level of the source audio repeated or skipped there
    old = d.get("splices", [])
    level = quiet = None
    xs = _measure_audio(source, d.get("reference", {}).get("path", "")) if source else None
    joins = []
    for left, right in zip(clips, clips[1:]):
        D = right["A"] - left["A"]
        if abs(right["start"] - left["end"]) > 1e-6 or abs(D) < 0.0005:
            continue
        P = right["start"]
        same = next((e for e in old if abs(e["t"] - P) < 1e-3 and abs(e["D"] - D) < 1e-4), None)
        if same is not None:
            joins.append(dict(same))
            continue
        nv, silence = 0.0, False
        if xs is not None:
            if level is None:
                level = audio_level(xs[0])
                quiet = quiet_level(level)
            k = speed / xs[1] if xs[1] else 1.0
            o0, o1 = sorted(((P - left["A"]) * k, (P - right["A"]) * k))
            i0, i1 = int((o0 - 0.015) * 100), int(np.ceil((o1 + 0.015) * 100))
            if 0 <= i0 < i1 <= len(level):
                nv = float(level[i0:i1].max())
                silence = bool(_in_silence(level, i0, i1, nv, quiet))
        joins.append(dict(t=P, D=D, level=nv, silence=silence))
    d["splices"] = joins
    if gap_gains is not None:
        d["gap_gains"] = [{"t": float(e["t"]), "gain_db": float(e["gain_db"])} for e in gap_gains if float(e["gain_db"])]
    if gap_eq is not None:  # the equalization set for a reference audio range (audio/eq, EQ Match)
        def kept(e):
            if e.get("off"):
                return {"off": True}
            if e.get("curve") is not None:
                return {"curve": [round(float(v), 2) for v in e["curve"]], "amount": float(e.get("amount", 1.0))}
            return {"amount": float(e.get("amount", 1.0))}  # (the automatic one, by an amount)

        d["gap_eq"] = [{"t": float(e["t"]), **kept(e)} for e in gap_eq
                       if e.get("off") or e.get("curve") is not None or e.get("amount") is not None]  # fmt: skip
    if blanks is not None:  # ranges left silent (only where no source clip plays)
        d["blank_ranges"] = blank_ranges(blanks, clips)
    if markers is not None:
        d["markers"] = [
            {"t": float(m["t"]), "text": str(m.get("text", ""))[:200], "color": str(m.get("color", ""))[:20]}
            for m in sorted(markers, key=lambda m: float(m["t"]))
        ]
    if gap_offsets is not None:  # the reference audio clips moved, or what plays in them slipped (audio/refpieces)
        d["gap_offsets"] = [{"a": float(e["a"]), "b": float(e["b"]), "D": float(e["D"])} for e in gap_offsets
                            if abs(float(e["D"])) > 1e-9]  # fmt: skip
    if ref_cuts is not None:
        d["ref_cuts"] = sorted(float(c) for c in ref_cuts)
    if ref_markers is not None:  # the markers of the clips of V1 and A2 (the reference): only for the editor
        d["ref_markers"] = [
            {"row": str(m["row"]), "t": float(m["t"]), "text": str(m.get("text", ""))[:200], "color": str(m.get("color", ""))[:20]}
            for m in sorted(ref_markers, key=lambda m: float(m["t"])) if m.get("row") in ("frames", "reference")
        ]  # fmt: skip
    if forced_subs is not KEEP:  # the S1 track of the editor (output/forced_subs): only its recipe
        from ..output.forced_subs import KEY

        if forced_subs:
            d[KEY] = json.loads(json.dumps(forced_subs))
        else:
            d.pop(KEY, None)
    d["edited"] = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "by": "ShotSync editor"}
    return d


def save_edits(path: str, segments: list, audio: list, source: str = "", markers=None, gap_gains=None, blanks=None,
               gap_eq=None, ref_markers=None, gap_offsets=None, ref_cuts=None, forced_subs=KEEP) -> dict:  # fmt: skip
    """Writes the editor's changes in the analysis (keeping the original the first time)."""
    p = Path(path)
    d = json.loads(p.read_text(encoding="utf-8"))
    original = p.with_name(p.name[: -len(".json")] + ".original.json") if p.name.endswith(".json") else None
    if original is not None and not original.exists():
        shutil.copy2(p, original)
    new = apply_edits(d, segments, audio, source or d["source"].get("path", ""), markers, gap_gains, blanks, gap_eq,
                      ref_markers, gap_offsets, ref_cuts, forced_subs)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)
    return {"ok": True, "original": original.name if original is not None else None}
