"""The synced sound of the preview, made from the ORIGINAL files: nothing is exported or written.

build_graph makes a filter graph (lavfi) that reads the source audio of each range at its offset, with the
speed (and pitch) correction, and the reference audio (or silence) where the source audio does not cover the
film; the preview window (player) plays it with ffmpeg from any point. Only the graph itself, a small text
file in the system temporary folder, is written while it plays.

The preview does not do the fine work of the export (loudness of the reference audio in each gap, joins moved
to the quietest point, crossfades): it is for checking the sync, not the final sound.
"""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
from pathlib import Path

import numpy as np

from ..audio import eq, fadecurve, polarity

SR = 48000
# each piece of audio stays on its timestamps: where the file has no audio (e.g. a track that starts later),
# silence, never the following audio moved earlier
TIMING = "aresample=async=1:first_pts=0"
MAX_PIECES = 40  # audio pieces opened at once; past them the preview restarts where the first graph ends
_PROBES = {}
_RUBBERBAND = None


# --- reading the files


def _probe(path: str) -> dict:
    """Streams and start time of a video (cached while the file does not change)."""
    p = Path(path)
    key = (str(p), p.stat().st_mtime)
    if key not in _PROBES:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "format=start_time:stream=index,codec_type,sample_rate,channels,channel_layout",
             "-of", "json", str(p)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        )  # fmt: skip
        d = json.loads(r.stdout or "{}")
        streams = d.get("streams", [])
        _PROBES[key] = {
            "start": float(d.get("format", {}).get("start_time") or 0),
            "video": [s["index"] for s in streams if s.get("codec_type") == "video"],
            "audio": [(s["index"], int(s.get("sample_rate") or SR)) for s in streams if s.get("codec_type") == "audio"],
            "layouts": [(int(s.get("channels") or 2), s.get("channel_layout") or "")
                        for s in streams if s.get("codec_type") == "audio"],
        }  # fmt: skip
    return _PROBES[key]


def _has_rubberband() -> bool:
    global _RUBBERBAND
    if _RUBBERBAND is None:
        for program in ("ffmpeg",):
            out = subprocess.run([program, "-hide_banner", "-filters"], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", check=False).stdout  # fmt: skip
            if out:
                _RUBBERBAND = any(line.split()[1:2] == ["rubberband"] for line in out.splitlines() if line.strip())
                break
        else:
            _RUBBERBAND = False
    return _RUBBERBAND


# --- the filter graph


def _escape(path: str) -> str:
    """A file name inside a filter graph: escaped for the option parser (\\ ' :) and then for the graph
    parser (\\ ' [ ] , ;). Forward slashes also work on Windows and need no escaping."""
    s = str(path).replace("\\", "/") if os.name == "nt" else str(path)
    s = re.sub(r"([\\':])", r"\\\1", s)
    return re.sub(r"([\\'\[\],;])", r"\\\1", s)


def _empty(a: float, b: float, silent: bool = False) -> list:
    """A block with no source audio (see _blocks)."""
    return [a, b, None, 0.0, None, None, None, None, silent, None, None, None, None, None, None, 0.0]


def _blocks(d: dict, total: float) -> list:
    """The plan of the synced audio over the whole reference, like the export: [start, end, A, gain dB, fade in,
    fade out, crossfade in, crossfade out, silent, crossfade in moved, crossfade out moved, and the shapes of the
    fade in, fade out, crossfade in and crossfade out (audio/fadecurve; None: constant power), and the offset of a
    reference audio clip moved in the editor (s, audio/refpieces)] with A the offset of the source audio (None: no source
    audio), the level set in the editor (for a reference audio range, the correction over the automatic level),
    the fades set in the editor (ms, None: none), the length of the automatic crossfades changed in the editor
    (ms, None: the usual one) and whether the range was left silent in the editor (no reference audio)."""
    clips = [(g["start"], g["end"], g["A"], float(g.get("gain_db") or 0.0), g.get("fade_in"), g.get("fade_out"),
              bool(g.get("cut")), g.get("xfade_in"), g.get("xfade_out"), g.get("xfade_in_shift"), g.get("xfade_out_shift"),
              g.get("fade_in_curve"), g.get("fade_out_curve"), g.get("xfade_in_curve"), g.get("xfade_out_curve"))
             for g in d.get("audio", [])]  # fmt: skip
    if not clips:  # an analysis without audio: the picture offset of each segment
        clips = [(s["reference_start"], s["reference_end"], s["offset_seconds"], 0.0, None, None, False, None, None, None, None,
                  None, None, None, None) for s in d.get("segments", [])]  # fmt: skip
    out, pos = [], 0.0
    for a, b, A, g, fi, fo, cut, xi, xo, xis, xos, fic, foc, xic, xoc in sorted(clips, key=lambda c: c[0]):
        a, b = max(a, pos), min(b, total)
        if b <= a:
            continue
        if a > pos + 1e-6:
            out.append(_empty(pos, a))
        last = out[-1] if out else None
        if (last and last[2] is not None and abs(last[2] - A) < 1e-6 and abs(last[1] - a) < 1e-6 and last[3] == g
                and not cut and last[5] is None and fi is None and xi is None and xis is None and xic is None):  # fmt: skip
            last[1], last[5], last[7], last[10], last[12], last[14] = b, fo, xo, xos, foc, xoc
        else:
            out.append([a, b, A, g, fi, fo, xi, xo, False, xis, xos, fic, foc, xic, xoc, 0.0])
        pos = b
    if total > pos + 1e-6:
        out.append(_empty(pos, total))
    # the ranges left silent in the editor: inside the ranges without source audio
    silent = sorted((float(a), float(b)) for a, b in d.get("blank_ranges", []))
    if silent:
        split = []
        for x in out:
            if x[2] is not None:
                split.append(x)
                continue
            p = x[0]
            for s0, s1 in silent:
                s0, s1 = max(s0, p), min(s1, x[1])
                if s1 - s0 <= 1e-6:
                    continue
                if s0 - p > 1e-6:
                    split.append(_empty(p, s0))
                split.append(_empty(s0, s1, True))
                p = s1
            if x[1] - p > 1e-6:
                split.append(_empty(p, x[1]))
        out = split
    # the reference audio clips moved in the editor (audio/refpieces): cut where it cut them, each with its offset
    if d.get("gap_offsets") or d.get("ref_cuts"):
        from ..audio import refpieces

        split = []
        for x in out:
            if x[2] is not None or x[8]:
                split.append(x)
                continue
            for p, q, D in refpieces.split([(x[0], x[1])], d.get("ref_cuts") or [], d.get("gap_offsets") or []):
                y = _empty(p, q)
                y[15] = D
                split.append(y)
        out = split
    levels = d.get("reference_levels") or []  # (the editor: the whole level of a range, as the export's)
    base = 20 * math.log10(max(_reference_base(d), 1e-6))
    for x in out:  # the editor's corrections of the reference audio ranges
        if x[2] is None and not x[8]:
            lv = next((v for a, b, v in levels if abs(a - x[0]) < 1e-3 and abs(b - x[1]) < 1e-3), None)
            if lv is not None:  # (over _reference_base, which the player applies to all the reference audio)
                x[3] = float(lv) - base
            else:
                x[3] = sum(float(e["gain_db"]) for e in d.get("gap_gains", []) if x[0] <= float(e["t"]) < x[1])
    return out


CROSSFADE, REFERENCE_FADE, ANTI_CLICK = 0.010, 0.080, 0.010  # (s) the usual crossfades of the export: between
# source clips, with the reference audio; the short fade of a clip next to one with a fade set in the editor


def _crossfades(blocks: list) -> tuple:
    """Like the export: per block, how long its crossfade with the next one is (s), and its fade in and fade
    out (s). A fade set in the editor stays inside its clip, to or from silence; at that cut there is no
    crossfade, and the other side, if it has no fade, gets a very short one so that it does not click."""
    env = [[float(x[4] or 0) / 1000, float(x[5] or 0) / 1000] for x in blocks]
    out = []
    for i in range(len(blocks) - 1):
        L, R = blocks[i], blocks[i + 1]
        if env[i][1] or env[i + 1][0]:
            out.append(0.0)
            env[i][1] = env[i][1] or ANTI_CLICK
            env[i + 1][0] = env[i + 1][0] or ANTI_CLICK
        elif R[2] is not None and R[6] is not None:  # a length changed in the editor (start of a clip)
            out.append(float(R[6]) / 1000)
        elif L[2] is not None and R[2] is None and L[7] is not None:  # (end of a clip with no clip after it)
            out.append(float(L[7]) / 1000)
        else:
            out.append(REFERENCE_FADE if L[2] is None or R[2] is None else CROSSFADE)
    out.append(0.0)
    # each one centred on its cut, or where it was moved to in the editor (as the export, audio/crossfade)
    from ..audio.crossfade import split

    pre = [0.0] * len(blocks)
    for i in range(len(blocks) - 1):
        if out[i] <= 0:
            continue
        L, R = blocks[i], blocks[i + 1]
        sh = R[9] if R[2] is not None else (L[10] if L[2] is not None else None)
        b0, b1 = split(out[i], float(sh or 0) / 1000, L[1] - L[0], R[1] - R[0])
        pre[i], out[i] = b0, b0 + b1
    return out, env, pre


def _shapes(blocks: list) -> list:
    """Per block, the shapes (audio/fadecurve) of its fade in, its fade out and its crossfade with the next one,
    as the export takes them."""
    from ..audio.fadecurve import kind_of

    out = []
    for i, x in enumerate(blocks):
        R = blocks[i + 1] if i + 1 < len(blocks) else None
        xc = None
        if R is not None:
            xc = R[13] if R[2] is not None else (x[14] if x[2] is not None else None)
        out.append((kind_of(x[11]), kind_of(x[12]), kind_of(xc)))
    return out


CLIP_CEILING = 10 ** (-1.0 / 20)  # the loudest a sample may get when a level is raised (like the export)
_PEAKS = {}  # (file, mtime, stream, start, duration) -> loudest sample (0 to 1)


def _peak(path: str, stream: int, start: float, duration: float) -> float:
    """The loudest sample of a part of an audio stream (all its channels), read with ffmpeg."""
    import numpy as np

    p = Path(path)
    key = (str(p), p.stat().st_mtime, stream, round(start, 3), round(duration, 3))
    if key not in _PEAKS:
        proc = subprocess.Popen(
            ["ffmpeg", "-v", "error", "-ss", f"{max(start, 0):.3f}", "-t", f"{duration:.3f}", "-i", str(p),
             "-map", f"0:{stream}", "-f", "f32le", "pipe:1"],
            stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )  # fmt: skip
        peak = 0.0
        while True:
            data = proc.stdout.read(1 << 22)
            if not data:
                break
            x = np.frombuffer(data[: len(data) // 4 * 4], np.float32)
            if len(x):
                peak = max(peak, float(np.abs(x).max()))
        proc.wait()
        _PEAKS[key] = peak
    return _PEAKS[key]


def raised_peaks(d: dict, source: str, reference: str) -> dict:
    """The loudest sample of each range of the synced audio that plays above its original level (the reference
    audio raised to match the source, or a level set in the editor): {(start, end): peak}. With it the
    preview lowers those levels just enough not to clip, like the export."""
    total = d["reference"]["frames"] / float(d["reference"]["fps"])
    speed = float(d.get("audio_speed") or d.get("speed") or 1.0)
    options = d.get("options", {})
    info_s, info_t = _probe(source), _probe(reference)
    track_s = min(int(options.get("source_track") or 0), len(info_s["audio"]) - 1)
    track_t = min(int(options.get("reference_track") or 0), len(info_t["audio"]) - 1)
    gain = _reference_base(d)
    from . import editcache

    # the peaks found before, kept in the reference's work folder for both videos as they are
    kept = editcache.read(reference, ".peaks.json", reference, also=source) or {}
    before = len(kept)
    out = {}
    with editcache.HEAVY:  # (the editor's one-off jobs, one at a time)
        for a, b, A, g_db, *_rest in _blocks(d, total):
            vol = 10 ** (g_db / 20)
            if _rest[4]:  # silent
                continue
            if A is None and track_t >= 0 and gain * vol > 1.0:
                job = (reference, info_t["audio"][track_t][0], a - _rest[11], b - a)  # (its offset: audio/refpieces)
            elif A is not None and track_s >= 0 and vol > 1.0:
                job = (source, info_s["audio"][track_s][0], (a - A) / speed, (b - a) / speed)
            else:
                continue
            k = f"{'t' if job[0] == reference else 's'}|{job[1]}|{job[2]:.3f}|{job[3]:.3f}"
            if k not in kept:
                kept[k] = _peak(*job)
            out[(a, b)] = kept[k]
    if len(kept) > before:
        editcache.write(reference, ".peaks.json", reference, kept, also=source)
    return out


def _no_clip(factor: float, peak) -> float:
    """A level raised over the original, lowered just enough for its loudest sample to stay at -1 dBFS
    (never below the original level)."""
    if peak is None or factor <= 1.0 or peak * factor <= CLIP_CEILING:
        return factor
    return max(CLIP_CEILING / peak, 1.0)


# the channels of the usual layouts, in ffmpeg's order (the names shown under the level meters)
LAYOUTS = {
    "mono": ["C"], "stereo": ["L", "R"], "2.1": ["L", "R", "LFE"], "3.0": ["L", "R", "C"],
    "3.1": ["L", "R", "C", "LFE"], "4.0": ["L", "R", "C", "Cs"], "quad": ["L", "R", "Ls", "Rs"],
    "quad(side)": ["L", "R", "Ls", "Rs"], "4.1": ["L", "R", "C", "LFE", "Cs"], "5.0": ["L", "R", "C", "Ls", "Rs"],
    "5.0(side)": ["L", "R", "C", "Ls", "Rs"], "5.1": ["L", "R", "C", "LFE", "Ls", "Rs"],
    "5.1(side)": ["L", "R", "C", "LFE", "Ls", "Rs"], "6.1": ["L", "R", "C", "LFE", "Cs", "Ls", "Rs"],
    "7.1": ["L", "R", "C", "LFE", "Lb", "Rb", "Ls", "Rs"],
}  # fmt: skip
DEFAULT_LAYOUT = {1: "mono", 2: "stereo", 3: "2.1", 4: "quad", 5: "5.0", 6: "5.1", 7: "6.1", 8: "7.1"}


def _reference_base(d: dict) -> float:
    """The level (linear) of the reference audio where the level of its range is not known yet: the overall
    baseline the analysis measured (as the export's, audio/reference_level), or the overall level of before."""
    g = (d.get("loudness") or {}).get("gain_db")
    return 10 ** (float(g) / 20) if g is not None else float(d.get("reference_gain") or 1.0)


def _reference_fmt(d: dict, layout: str, fmt: str) -> str:
    """How the reference audio is brought to the channels of the source audio, as the export does and as its level
    is measured (audio/reference_level: heard_channels and spread, in floating point): to one channel for a source
    actually mono, to two for one actually stereo, placed in its channels with signal; otherwise as the rest."""
    m = (d.get("loudness") or {}).get("source_mix")
    if not m:
        return fmt
    channels = int(m["channels"])
    n = {"mono": 1, "stereo": 2}.get(m["effective"], channels)
    if n >= channels or len(LAYOUTS.get(layout, [])) != channels:
        return fmt
    pan = "|".join(f"c{int(c)}=c{kk % n}" for kk, c in enumerate(m["active"]))
    return (f"aresample={SR},aformat=sample_fmts=fltp:sample_rates={SR}:channel_layouts={'mono' if n == 1 else 'stereo'},"
            f"pan={layout}|{pan}")  # fmt: skip


def source_layout(d: dict, source: str) -> tuple:
    """The channel layout of the source audio track (the one of the final audio): (ffmpeg name, channel
    names)."""
    info = _probe(source)
    track = min(int(d.get("options", {}).get("source_track") or 0), len(info["layouts"]) - 1)
    if track < 0:
        return "stereo", LAYOUTS["stereo"]
    n, name = info["layouts"][track]
    name = name.replace(" ", "")
    if name not in LAYOUTS or len(LAYOUTS[name]) != n:
        name = DEFAULT_LAYOUT.get(n, f"{n}c")
    return name, LAYOUTS.get(name, [str(k + 1) for k in range(n)])


def stereo_matrix(names: list):
    """How each channel goes into the two of the sound card, like ffmpeg's downmix: the left ones to the left
    (the front one whole, the others at -3 dB), the centre ones to both at -3 dB, no LFE; each side scaled so
    that it cannot clip."""
    import numpy as np

    m = np.zeros((len(names), 2), np.float32)
    for k, c in enumerate(names):
        if c.isdigit():  # a layout without names: the odd channels to the left, the even ones to the right
            side = "L" if int(c) % 2 else "R"
            c = side if int(c) <= 2 else side + "s"
        if c == "LFE":
            continue
        if c in ("C", "Cs"):
            m[k] = (1.0, 1.0) if len(names) == 1 else (0.7071, 0.7071)
        elif c.startswith("L"):
            m[k, 0] = 1.0 if c == "L" else 0.7071
        elif c.startswith("R"):
            m[k, 1] = 1.0 if c == "R" else 0.7071
    s = m.sum(axis=0)
    return m / np.where(s > 0, s, 1)


def _eq_curves(d: dict, blocks: list, source: str, reference: str, speed: float, keep_pitch: bool) -> dict:
    """The equalization of each reference audio range (audio/eq: the same calculation as the export's), by the
    index of its block."""
    base, manual_all = d.get("eq"), d.get("gap_eq") or []
    if not base and not manual_all:
        return {}
    options = d.get("options", {})
    ps = eq.load_profile(source, int(options.get("source_track") or 0), speed, reference)
    pt = eq.load_profile(reference, int(options.get("reference_track") or 0), 1.0, reference)
    prof = (ps, pt) if ps is not None and pt is not None else None

    def side(j):
        if not 0 <= j < len(blocks) or blocks[j][2] is None:
            return None
        return (blocks[j][0], blocks[j][1], blocks[j][2])

    out = {}
    for k, x in enumerate(blocks):
        if x[2] is not None or x[8]:
            continue
        manual = next((e for e in manual_all if x[0] <= float(e["t"]) < x[1]), None)
        c = eq.range_curve(x[0], x[1], side(k - 1), side(k + 1), k == 0 or k == len(blocks) - 1, base, prof, speed,
                           keep_pitch, manual, d.get("eq_auto", True))  # fmt: skip
        if c is not None and np.abs(c).max() >= 0.05:
            out[k] = c
    return out


def build_graph(d: dict, source: str, reference: str, t: float, keep_pitch: bool, silent_gaps: bool,
                layout: str = "stereo", peaks: dict | None = None, mute: tuple = (False, True)) -> tuple:  # fmt: skip
    """The lavfi graph that plays the synced film from reference time t, in the channel layout given. Returns
    (graph, end): end is where the graph stops when the film needs more pieces than MAX_PIECES (None: until
    the end of the film)."""
    total = d["reference"]["frames"] / float(d["reference"]["fps"])
    speed = float(d.get("audio_speed") or d.get("speed") or 1.0)
    options = d.get("options", {})
    info_s, info_t = _probe(source), _probe(reference)
    track_s = min(int(options.get("source_track") or 0), len(info_s["audio"]) - 1)
    track_t = min(int(options.get("reference_track") or 0), len(info_t["audio"]) - 1)
    if track_s < 0 or not info_t["video"]:
        raise RuntimeError("the source has no audio or the reference has no picture")
    idx_s, sr_s = info_s["audio"][track_s]
    src, ref = _escape(source), _escape(reference)
    gain = _reference_base(d)
    fmt = f"aresample={SR},aformat=sample_fmts=fltp:sample_rates={SR}:channel_layouts={layout}"
    rfmt = _reference_fmt(d, layout, fmt)  # (the reference audio: as the export brings it to these channels)
    if abs(speed - 1) < 1e-6:
        tempo = ""
    elif keep_pitch:
        tempo = f"rubberband=tempo={1 / speed:.10f}," if _has_rubberband() else f"atempo={1 / speed:.10f},"
    else:  # like the export: the speed changes the pitch, as a tape played slower
        n = int(round(sr_s / speed))
        tempo = f"asetrate={n},aresample={SR},atempo={sr_s / (n * speed):.10f},"
    t = max(0.0, min(t, total - 0.5))
    lines, labels, end = [], [], None

    xin = []  # per piece: the samples of its crossfade with the one before (0: a cut)

    def piece(a, b, body, ext=0.0, xf=0, fin=0.0, fout=0.0, a0=None):
        a0 = a if a0 is None else a0
        # exact sample counts: no drift between the pieces; ext: what it goes on after b, for the crossfade;
        # fin / fout: its fades to or from silence (s)
        n = int(round(b * SR)) - int(round(a * SR)) + int(round(ext * SR))
        label = f"[p{len(labels)}]"
        labels.append(label)
        xin.append(min(xf, int(round(b * SR)) - int(round(a * SR))))  # not longer than this piece
        xshape.append(shape["x"])
        fades = ""
        k_in, k_out = shape["fin"], shape["fout"]  # (their shapes: audio/fadecurve)
        # the fades as in the whole block (start a0): if the playback starts inside one, it goes on from there
        if fin > 0 and a - a0 < fin:
            if a - a0 < 1e-6:
                fades += f",afade=t=in:st=0:d={min(fin, b - a):.6f}:curve={fadecurve.FFMPEG[k_in]}"
            elif k_in == fadecurve.DEFAULT:  # g = sin(time since the start of the block / fin · π/2)
                fades += f",volume='min(1,sin((t+{a - a0:.6f})/{fin:.6f}*PI/2))':eval=frame"
            else:
                fades += f",volume='{fadecurve.expression(k_in, f'(t+{a - a0:.6f})/{fin:.6f}')}':eval=frame"
        if fout > 0:
            d = min(fout, b - a0)
            if b - a >= d - 1e-6:
                fades += f",afade=t=out:st={b - a - d:.6f}:d={d:.6f}:curve={fadecurve.FFMPEG[k_out]}"
            elif k_out == fadecurve.DEFAULT:  # g = sin(time to the end of the block / fout · π/2)
                fades += f",volume='max(0,sin(({b - a:.6f}-t)/{d:.6f}*PI/2))':eval=frame"
            else:
                fades += f",volume='{fadecurve.expression(k_out, f'({b - a:.6f}-t)/{d:.6f}')}':eval=frame"
        lines.append(f"{body}apad,atrim=end_sample={n},asetpts=PTS-STARTPTS{fades}{label}")

    def silence(a, b, ext=0.0, xf=0):
        piece(a, b, f"anullsrc=r={SR}:cl={layout},aformat=sample_fmts=fltp,", ext, xf)

    blocks = _blocks(d, total)
    keys = [(x[0], x[1]) for x in blocks]  # (the peaks are kept by the ranges before the crossfades move them)
    curves = _eq_curves(d, blocks, source, reference, speed, keep_pitch)
    sign = polarity.effective(d.get("polarity_option", "auto"), d.get("source_polarity"))
    from ..audio.extraction import trim_of

    trim = 10 ** (trim_of(d.get("loudness")) / 20)  # (the source audio that clips, lowered as a whole, like the export)
    fades, env, pre = _crossfades(blocks)
    shapes = _shapes(blocks)
    xshape = []  # per piece: the shape of its crossfade with the one before
    shape = {"fin": fadecurve.DEFAULT, "fout": fadecurve.DEFAULT, "x": fadecurve.DEFAULT}
    for k, (a, b, A, g_db, *_rest) in enumerate(blocks):
        fin, fout = env[k]
        shape.update(fin=shapes[k][0], fout=shapes[k][1], x=shapes[k - 1][2] if k > 0 else fadecurve.DEFAULT)
        # from where its crossfade with the one before begins to where its crossfade with the next one begins
        a, b = a - (pre[k - 1] if k > 0 else 0.0), b - pre[k]
        vol = 10 ** (g_db / 20)
        peak = (peaks or {}).get(keys[k])  # a range raised over its original level: not above -1 dBFS
        ext = fades[k]  # the crossfade with the next block: this one goes on under it
        xf = 0 if not labels else int(round(fades[k - 1] * SR))
        if A is None:
            vol = _no_clip(gain * vol, peak) / gain
        else:
            # (its polarity: audio/polarity; its peak was read from the original, before it is lowered)
            vol = _no_clip(vol, None if peak is None else peak * trim) * trim * sign
        if b <= t:
            continue
        a0, a = a, max(a, t)
        if len(labels) >= MAX_PIECES:
            end = a
            break
        if A is None:
            if silent_gaps or not info_t["audio"] or mute[0] or _rest[4]:
                silence(a, b, ext, xf)
            else:
                idx_t = info_t["audio"][max(track_t, 0)][0]
                c = curves.get(k)  # (its equalization: before the trim, so that it has the audio around it)
                D = _rest[11]  # (a reference audio clip moved in the editor: it plays the audio of time t - D)
                if a - D < 0:  # before the start of the reference audio: silence
                    cut = min(b, D)
                    silence(a, cut, ext if cut >= b else 0.0, xf)
                    a, xf = cut, 0
                    if b <= a:
                        continue
                c0 = a - D
                piece(a, b, f"amovie={ref}:s={idx_t}:sp={max(c0 - 3, 0):.3f}:format_opts=analyzeduration=20000000,"
                            + (f"{eq.ffmpeg_filter(c)}," if c is not None else "")
                            + f"atrim=start={info_t['start'] + c0:.6f}:duration={b - a + ext + 0.5:.6f},"
                            f"asetpts=PTS-{info_t['start'] + c0:.6f}/TB,{TIMING},"
                            f"{rfmt},volume={gain * vol:.6f},", ext, xf, fin, fout, a0)  # fmt: skip
            continue
        if mute[0]:  # A1 muted (the editor's M or S)
            silence(a, b, ext, xf)
            continue
        s0 = (a - A) / speed  # source time at reference time a
        if s0 < 0:  # before the start of the source: silence
            cut = min(b, a - s0 * speed)
            silence(a, cut, ext if cut >= b else 0.0, xf)
            a, s0, xf = cut, 0.0, 0
            if b <= a:
                continue
        piece(a, b, f"amovie={src}:s={idx_s}:sp={max(s0 - 3, 0):.3f}:format_opts=analyzeduration=20000000,"
                    f"atrim=start={info_s['start'] + s0:.6f}:duration={(b - a + ext) / speed + 0.5:.6f},"
                    f"asetpts=PTS-{info_s['start'] + s0:.6f}/TB,{TIMING},{tempo}{fmt},"
                    + (f"volume={vol:.6f}," if abs(vol - 1) > 1e-9 else ""), ext, xf, fin, fout, a0)  # fmt: skip
    # the pieces one after the other; where there is a crossfade, the one before (which goes on under it) goes
    # out by the cosine and the next one comes in by the sine (constant power, as Premiere and the export)
    cur = labels[0]
    for k in range(1, len(labels)):
        out = f"[j{k}]"
        if xin[k] > 0:
            c = fadecurve.FFMPEG[xshape[k]]  # (its shape: audio/fadecurve)
            lines.append(f"{cur}{labels[k]}acrossfade=ns={xin[k]}:o=1:c1={c}:c2={c}{out}")
        else:
            lines.append(f"{cur}{labels[k]}concat=n=2:v=0:a=1{out}")
        cur = out
    if not mute[1] and info_t["audio"]:  # A2 heard: the whole reference audio, mixed with A1
        idx_t = info_t["audio"][max(track_t, 0)][0]
        stop = end if end is not None else total
        n = int(round(stop * SR)) - int(round(t * SR))
        # (as loud as the source audio: the level the editor gives it, editor/levels.reference_track_gain_db)
        a2 = 10 ** (float(d.get("reference_track_gain_db") or 0.0) / 20)
        lines.append(f"amovie={ref}:s={idx_t}:sp={max(t - 3, 0):.3f}:format_opts=analyzeduration=20000000,"
                     f"atrim=start={info_t['start'] + t:.6f}:duration={stop - t + 0.5:.6f},"
                     f"asetpts=PTS-{info_t['start'] + t:.6f}/TB,{TIMING},{rfmt},"
                     + (f"volume={a2:.6f}," if abs(a2 - 1) > 1e-9 else "")
                     + f"apad,atrim=end_sample={n},asetpts=PTS-STARTPTS[a2]")  # fmt: skip
        lines.append(f"{cur}[a2]amix=inputs=2:duration=first:normalize=0[out1]")
    else:
        lines.append(f"{cur}anull[out1]")
    video = (f"movie={ref}:s={info_t['video'][0]}:sp={max(t - 3, 0):.3f}:format_opts=analyzeduration=5000000,"
             f"trim=start={info_t['start'] + t:.6f}" + (f":end={info_t['start'] + end:.6f}" if end else "")
             + ",setpts=PTS-STARTPTS[out0]")  # fmt: skip
    lines.append(video)
    return ";\n".join(lines) + "\n", end
