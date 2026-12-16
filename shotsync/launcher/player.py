"""The synced sound of the preview, made from the ORIGINAL files: nothing is exported or written.

build_graph makes a filter graph (lavfi) that reads the source audio of each range at its offset, with the
speed (and pitch) correction, and the target audio (or silence) where the source audio does not cover the
film; the preview window (qtplayer) plays it with ffmpeg from any point. Only the graph itself, a small text
file in the system temporary folder, is written while it plays.

The preview does not do the fine work of the export (loudness of the target audio in each gap, joins moved
to the quietest point, crossfades): it is for checking the sync, not the final sound.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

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
            ["ffprobe", "-v", "error", "-show_entries", "format=start_time:stream=index,codec_type,sample_rate",
             "-of", "json", str(p)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        )  # fmt: skip
        d = json.loads(r.stdout or "{}")
        streams = d.get("streams", [])
        _PROBES[key] = {
            "start": float(d.get("format", {}).get("start_time") or 0),
            "video": [s["index"] for s in streams if s.get("codec_type") == "video"],
            "audio": [(s["index"], int(s.get("sample_rate") or SR)) for s in streams if s.get("codec_type") == "audio"],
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


def _blocks(d: dict, total: float) -> list:
    """The plan of the synced audio over the whole target, like the export: [start, end, A, gain dB] with A
    the offset of the source audio (None: no source audio) and the level set in the editor (for a target
    audio range, the correction over the automatic level)."""
    clips = [(g["start"], g["end"], g["A"], float(g.get("gain_db") or 0.0)) for g in d.get("audio", [])]
    if not clips:  # an analysis without audio: the picture offset of each segment
        clips = [(s["target_start"], s["target_end"], s["offset_seconds"], 0.0) for s in d.get("segments", [])]
    out, pos = [], 0.0
    for a, b, A, g in sorted(clips):
        a, b = max(a, pos), min(b, total)
        if b <= a:
            continue
        if a > pos + 1e-6:
            out.append([pos, a, None, 0.0])
        last = out[-1] if out else None
        if last and last[2] is not None and abs(last[2] - A) < 1e-6 and abs(last[1] - a) < 1e-6 and last[3] == g:
            last[1] = b
        else:
            out.append([a, b, A, g])
        pos = b
    if total > pos + 1e-6:
        out.append([pos, total, None, 0.0])
    for x in out:  # the editor's corrections of the target audio ranges
        if x[2] is None:
            x[3] = sum(float(e["gain_db"]) for e in d.get("gap_gains", []) if x[0] <= float(e["t"]) < x[1])
    return out


def build_graph(d: dict, source: str, target: str, t: float, keep_pitch: bool, silent_gaps: bool) -> tuple:
    """The lavfi graph that plays the synced film from target time t. Returns (graph, end): end is where the
    graph stops when the film needs more pieces than MAX_PIECES (None: until the end of the film)."""
    total = d["target"]["frames"] / float(d["target"]["fps"])
    speed = float(d.get("audio_speed") or d.get("speed") or 1.0)
    options = d.get("options", {})
    info_s, info_t = _probe(source), _probe(target)
    track_s = min(int(options.get("source_track") or 0), len(info_s["audio"]) - 1)
    track_t = min(int(options.get("target_track") or 0), len(info_t["audio"]) - 1)
    if track_s < 0 or not info_t["video"]:
        raise RuntimeError("the source has no audio or the target has no picture")
    idx_s, sr_s = info_s["audio"][track_s]
    src, tgt = _escape(source), _escape(target)
    gain = float(d.get("target_gain") or 1.0)
    fmt = f"aresample={SR},aformat=sample_fmts=fltp:sample_rates={SR}:channel_layouts=stereo"
    if abs(speed - 1) < 1e-6:
        tempo = ""
    elif keep_pitch:
        tempo = f"rubberband=tempo={1 / speed:.10f}," if _has_rubberband() else f"atempo={1 / speed:.10f},"
    else:  # like the export: the speed changes the pitch, as a tape played slower
        n = int(round(sr_s / speed))
        tempo = f"asetrate={n},aresample={SR},atempo={sr_s / (n * speed):.10f},"
    t = max(0.0, min(t, total - 0.5))
    lines, labels, end = [], [], None

    def piece(a, b, body):
        n = int(round(b * SR)) - int(round(a * SR))  # exact sample counts: no drift between the pieces
        label = f"[p{len(labels)}]"
        labels.append(label)
        lines.append(f"{body}apad,atrim=end_sample={n},asetpts=PTS-STARTPTS{label}")

    def silence(a, b):
        piece(a, b, f"anullsrc=r={SR}:cl=stereo,aformat=sample_fmts=fltp,")

    for a, b, A, g_db in _blocks(d, total):
        vol = 10 ** (g_db / 20)
        if b <= t:
            continue
        a = max(a, t)
        if len(labels) >= MAX_PIECES:
            end = a
            break
        if A is None:
            if silent_gaps or not info_t["audio"]:
                silence(a, b)
            else:
                idx_t = info_t["audio"][max(track_t, 0)][0]
                piece(a, b, f"amovie={tgt}:s={idx_t}:sp={max(a - 3, 0):.3f}:format_opts=analyzeduration=20000000,"
                            f"atrim=start={info_t['start'] + a:.6f}:duration={b - a + 0.5:.6f},"
                            f"asetpts=PTS-{info_t['start'] + a:.6f}/TB,{TIMING},"
                            f"{fmt},volume={gain * vol:.6f},")  # fmt: skip
            continue
        s0 = (a - A) / speed  # source time at target time a
        if s0 < 0:  # before the start of the source: silence
            cut = min(b, a - s0 * speed)
            silence(a, cut)
            a, s0 = cut, 0.0
            if b <= a:
                continue
        piece(a, b, f"amovie={src}:s={idx_s}:sp={max(s0 - 3, 0):.3f}:format_opts=analyzeduration=20000000,"
                    f"atrim=start={info_s['start'] + s0:.6f}:duration={(b - a) / speed + 0.5:.6f},"
                    f"asetpts=PTS-{info_s['start'] + s0:.6f}/TB,{TIMING},{tempo}{fmt},"
                    + (f"volume={vol:.6f}," if g_db else ""))  # fmt: skip
    lines.append(f"{''.join(labels)}concat=n={len(labels)}:v=0:a=1[out1]")
    video = (f"movie={tgt}:s={info_t['video'][0]}:sp={max(t - 3, 0):.3f}:format_opts=analyzeduration=5000000,"
             f"trim=start={info_t['start'] + t:.6f}" + (f":end={info_t['start'] + end:.6f}" if end else "")
             + ",setpts=PTS-STARTPTS[out0]")  # fmt: skip
    lines.append(video)
    return ";\n".join(lines) + "\n", end
