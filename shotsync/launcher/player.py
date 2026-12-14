"""Preview of the synced film in ffplay, made from the ORIGINAL files: nothing is exported or written.

ffplay plays a filter graph (lavfi) that reads the target picture and builds the synced audio as it plays:
the source audio of each range at its offset, with the speed (and pitch) correction, and the target audio
(or silence) where the source audio does not cover the film. Only the graph itself, a small text file in
the system temporary folder, is written.

ffplay cannot seek in such a graph (its arrow keys answer "error while seeking"), but it starts in well under
a second from any point; so the launcher does the seeking: clicking the sync bar or its buttons reopens ffplay
at the new point, in the same place on the screen and with the same size. The position is read from the
status line ffplay writes while playing.

The preview does not do the fine work of the export (loudness of the target audio in each gap, joins moved
to the quietest point, crossfades): it is for checking the sync, not the final sound.
"""

from __future__ import annotations

import atexit
import json
import os
import re
import subprocess
import tempfile
import threading
from pathlib import Path

SR = 48000
# each piece of audio stays on its timestamps: where the file has no audio (e.g. a track that starts later),
# silence, never the following audio moved earlier
TIMING = "aresample=async=1:first_pts=0"
MAX_PIECES = 40  # audio pieces opened at once; past them ffplay is reopened where the first window ends
WINDOW_TITLE = "ShotSync - preview"

PLAYER = {"proc": None, "start": 0.0, "pos": None, "end": None, "request": None, "graph": None,
          "geometry": None, "id": 0}  # fmt: skip
LOCK = threading.Lock()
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
        for program in ("ffplay", "ffmpeg"):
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
    """The plan of the synced audio over the whole target, like the export: [start, end, A] with A the
    offset of the source audio (None: no source audio)."""
    clips = [(g["start"], g["end"], g["A"]) for g in d.get("audio", [])]
    if not clips:  # an analysis without audio: the picture offset of each segment
        clips = [(s["target_start"], s["target_end"], s["offset_seconds"]) for s in d.get("segments", [])]
    out, pos = [], 0.0
    for a, b, A in sorted(clips):
        a, b = max(a, pos), min(b, total)
        if b <= a:
            continue
        if a > pos + 1e-6:
            out.append([pos, a, None])
        last = out[-1] if out else None
        if last and last[2] is not None and abs(last[2] - A) < 1e-6 and abs(last[1] - a) < 1e-6:
            last[1] = b
        else:
            out.append([a, b, A])
        pos = b
    if total > pos + 1e-6:
        out.append([pos, total, None])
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

    for a, b, A in _blocks(d, total):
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
                            f"{fmt},volume={gain:.6f},")  # fmt: skip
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
                    f"asetpts=PTS-{info_s['start'] + s0:.6f}/TB,{TIMING},{tempo}{fmt},")  # fmt: skip
    lines.append(f"{''.join(labels)}concat=n={len(labels)}:v=0:a=1[out1]")
    video = (f"movie={tgt}:s={info_t['video'][0]}:sp={max(t - 3, 0):.3f}:format_opts=analyzeduration=5000000,"
             f"trim=start={info_t['start'] + t:.6f}" + (f":end={info_t['start'] + end:.6f}" if end else "")
             + ",setpts=PTS-STARTPTS[out0]")  # fmt: skip
    lines.append(video)
    return ";\n".join(lines) + "\n", end


# --- the ffplay window


def _window_geometry(pid: int):
    """Where the ffplay window is and its size (picture area), to reopen it in the same place: (x, y, w, h,
    fullscreen). Windows only; None if it cannot be found (or minimised)."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def callback(hwnd, _):
            p = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
            if p.value == pid and user32.IsWindowVisible(hwnd):
                found.append(hwnd)
                return False
            return True

        user32.EnumWindows(callback, 0)
        if not found or user32.IsIconic(found[0]):
            return None
        hwnd = found[0]
        r = wintypes.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(r))
        pt = wintypes.POINT(0, 0)
        user32.ClientToScreen(hwnd, ctypes.byref(pt))
        w, h = r.right - r.left, r.bottom - r.top
        if w < 50 or h < 50:
            return None
        # fullscreen: the picture area covers the whole monitor of the window
        mon = user32.MonitorFromWindow(hwnd, 2)

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]  # fmt: skip

        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        user32.GetMonitorInfoW(mon, ctypes.byref(mi))
        m = mi.rcMonitor
        full = pt.x <= m.left and pt.y <= m.top and w >= m.right - m.left and h >= m.bottom - m.top
        return (pt.x, pt.y, w, h, full)
    except Exception:  # noqa: BLE001
        return None


def _dpi_aware() -> None:
    """Window positions in real pixels (as ffplay uses them), also on screens with scaling."""
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass


_dpi_aware()


def _stop_locked() -> None:
    p = PLAYER["proc"]
    if p and p.poll() is None:
        geometry = _window_geometry(p.pid)
        if geometry:
            PLAYER["geometry"] = geometry
        p.kill()
        try:
            p.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass
    PLAYER["proc"] = None


def stop() -> None:
    with LOCK:
        _stop_locked()
        g = PLAYER.get("graph")
        if g:
            Path(g).unlink(missing_ok=True)
            PLAYER["graph"] = None


atexit.register(stop)

STATUS = re.compile(r"^\s*(-?\d+\.\d+)\s+(?:A-V|M-A|M-V):")


def _follow(p: subprocess.Popen, run_id: int) -> None:
    """Reads the status line of ffplay: the position, and the end of the graph (then the next part)."""
    buf = b""
    while True:
        chunk = p.stderr.read1(4096) if hasattr(p.stderr, "read1") else p.stderr.read(4096)
        if not chunk:
            break
        buf += chunk
        parts = re.split(rb"[\r\n]", buf)
        buf = parts.pop()
        for raw in parts:
            m = STATUS.match(raw.decode("utf-8", "replace"))
            if not m:
                continue
            clock = float(m.group(1))
            if clock != clock or clock < 0:  # nan at the start
                continue
            go_on = None
            with LOCK:
                if PLAYER["id"] != run_id:
                    return
                PLAYER["pos"] = PLAYER["start"] + clock
                end = PLAYER["end"]
                if end is not None and PLAYER["pos"] >= end - 0.15:
                    go_on = end
            if go_on is not None:  # the graph ends here: the next part of the film
                threading.Thread(target=play, kwargs={**PLAYER["request"], "t": go_on}, daemon=True).start()
                return
    with LOCK:
        if PLAYER["id"] == run_id:  # ffplay closed (end of the film, Esc or the window closed)
            PLAYER["proc"] = None
            if PLAYER["graph"]:
                Path(PLAYER["graph"]).unlink(missing_ok=True)
                PLAYER["graph"] = None


def play(source: str, target: str, analysis: str, t: float, pitch: str = "keep", silent_gaps: bool = False,
         language: str = "en", find_analysis=None) -> dict:  # fmt: skip
    """Opens ffplay at target time t (closing the one that is open, and keeping its place and size)."""
    from shutil import which

    if not which("ffplay"):
        return {"ok": False, "error": "ffplay not found in the PATH"}
    found = (find_analysis or _find_default)(analysis, target)
    if not found["ok"]:
        return {"ok": False, "error": "There is no analysis for these videos yet."}
    d = json.loads(Path(found["path"]).read_text(encoding="utf-8"))
    source = source if source and Path(source).is_file() else d["source"]["path"]
    target = target if target and Path(target).is_file() else d["target"]["path"]
    graph, end = build_graph(d, source, target, float(t), pitch == "keep", bool(silent_gaps))
    request = {"source": source, "target": target, "analysis": analysis, "pitch": pitch,
               "silent_gaps": silent_gaps, "language": language, "find_analysis": find_analysis}  # fmt: skip
    with LOCK:
        _stop_locked()
        old = PLAYER.get("graph")
        if old:
            Path(old).unlink(missing_ok=True)
        fd, gpath = tempfile.mkstemp(prefix="shotsync_preview_", suffix=".txt")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(graph)
        geometry = PLAYER["geometry"]
        cmd = ["ffplay", "-hide_banner", "-window_title", WINDOW_TITLE, "-autoexit"]
        if geometry and geometry[4]:
            cmd += ["-fs"]
        elif geometry:
            x, y, w, h, _ = geometry
            cmd += ["-left", str(x), "-top", str(y), "-x", str(w), "-y", str(h)]
        else:
            cmd += ["-x", "1280", "-y", "720"]
        cmd += ["-f", "lavfi", "-graph_file", gpath, "-i", "preview"]
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                             cwd=tempfile.gettempdir())  # fmt: skip
        PLAYER.update(proc=p, start=float(max(0.0, t)), pos=float(max(0.0, t)), end=end, request=request,
                      graph=gpath, id=PLAYER["id"] + 1)  # fmt: skip
        run_id = PLAYER["id"]
    threading.Thread(target=_follow, args=(p, run_id), daemon=True).start()
    return {"ok": True, "start": t}


def jump(delta: float) -> dict:
    """Reopens ffplay delta seconds after (or before) where it is now."""
    with LOCK:
        running = PLAYER["proc"] is not None and PLAYER["proc"].poll() is None
        pos, request = PLAYER["pos"], PLAYER["request"]
    if not running or request is None or pos is None:
        return {"ok": False}
    return play(**request, t=max(0.0, pos + delta))


def status() -> dict:
    with LOCK:
        p = PLAYER["proc"]
        running = p is not None and p.poll() is None
        return {"running": running, "pos": PLAYER["pos"] if running else None}


def _find_default(path: str, target: str) -> dict:
    if not path and target:
        path = str(Path(target).with_name(Path(target).stem + ".analysis.json"))
    return {"ok": bool(path) and Path(path).is_file(), "path": path}
