"""Local server of the ShotSync window.

The program window (qtapp) shows the page in ``static/``: a form with ALL the program options (read from the
program's own argument parser, so they are always up to date), the command that will be run and its live
output. The server is only reachable from this computer: nothing leaves it.

    python -m shotsync.launcher [--port N]

Requires Python 3.9+, PySide6 and ffmpeg/ffprobe in the PATH.
"""

from __future__ import annotations

import argparse
import importlib
import json
import mimetypes
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

# what plays the preview: the preview window of the program (qtapp.QtPreview), set when the window opens
PREVIEW = None

PACKAGE_DIR = Path(__file__).resolve().parent.parent  # the program: python <package folder> ...
ROOT_DIR = PACKAGE_DIR.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"
SUBTITLE_PATTERNS = "*.srt *.ass *.ssa *.vtt"
VIDEO_PATTERNS = "*.mkv *.mp4 *.m2ts *.mts *.ts *.avi *.vob *.mov *.mpg *.mpeg *.m4v *.wmv *.webm"

JOB = {"running": False, "lines": [], "events": [], "code": None, "proc": None, "id": 0}
JOB_LOCK = threading.Lock()

# Texts of the launcher server in Spanish (the page chooses the language: "en" or "es")
TEXTS_ES = {
    "Choose folder": "Elegir carpeta",
    "Save as": "Guardar como",
    "All files": "Todos",
    "Subtitles": "Subtítulos",
    "Choose subtitles": "Elegir subtítulos",
    "Saved analysis": "Análisis guardado",
    "Choose a saved analysis": "Elegir un análisis guardado",
    "Program": "Programa",
    "Choose program": "Elegir programa",
    "Choose file": "Elegir fichero",
    "Video": "Vídeo",
    "Choose video": "Elegir vídeo",
    "the dialog could not be opened: ": "no se pudo abrir el diálogo: ",
    "ffprobe could not read the file": "ffprobe no pudo leer el fichero",
    "The program folder is missing: {0}": "Falta la carpeta del programa: {0}",
    "Video not found: {0}": "No se encuentra el vídeo: {0}",
    "a process is already running": "ya hay un proceso en marcha",
    "Cancelled (ShotSync and the ffmpeg processes it was running).": "Cancelado (ShotSync y los ffmpeg que tenía en marcha).",
    "There is no analysis for these videos yet.": "Todavía no hay un análisis de estos vídeos.",
}


def tr(text: str, language: str) -> str:
    """Launcher text in the language of the page."""
    return TEXTS_ES.get(text, text) if language == "es" else text


def probe(path: Path, language: str = "en") -> dict:
    """Codec, resolution, frame rate and tracks of a video (to show it and to choose the tracks)."""
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or tr("ffprobe could not read the file", language))
    d = json.loads(r.stdout)
    from ..output.subtitles import TEXT_SUBS

    video, audio, subs, text_subs, sub_tracks = None, [], 0, 0, []
    for s in d.get("streams", []):
        tags = s.get("tags", {}) or {}
        if s["codec_type"] == "video" and video is None and not s.get("disposition", {}).get("attached_pic"):
            num, den = (s.get("avg_frame_rate") or s.get("r_frame_rate") or "0/1").split("/")
            fps = float(num) / float(den) if float(den) else 0
            video = dict(
                codec=s.get("codec_name"), width=s.get("width"), height=s.get("height"), fps=round(fps, 3)
            )
        elif s["codec_type"] == "audio":
            audio.append(
                dict(
                    n=len(audio),
                    codec=s.get("codec_name"),
                    channels=s.get("channels"),
                    language=tags.get("language", "und"),
                    title=tags.get("title", ""),
                )
            )
        elif s["codec_type"] == "subtitle":
            subs += 1
            text_subs += s.get("codec_name") in TEXT_SUBS  # the ones that can be synced (not bitmaps)
            sub_tracks.append(
                dict(
                    n=len(sub_tracks),
                    codec=s.get("codec_name") or "",
                    text=s.get("codec_name") in TEXT_SUBS,
                    language=tags.get("language", "und"),
                    title=tags.get("title", ""),
                    forced=bool(s.get("disposition", {}).get("forced")),
                )
            )
    return dict(
        path=str(Path(path).resolve()),
        video=video,
        audio=audio,
        subs=subs,
        text_subs=text_subs,
        sub_tracks=sub_tracks,
        duration=float(d.get("format", {}).get("duration", 0) or 0),
    )


def find_analysis(path: str, target: str, source: str = "") -> dict:
    """Is there a saved analysis? (empty path: the one of this pair of videos, see analysis_store.find_saved:
    without the source video it cannot be known which one it is)."""
    from ..analysis_store import find_saved

    if not path:
        if not (target and source and Path(source).is_file()):
            return {"ok": False, "path": ""}
        found = find_saved(Path(source), Path(target))
        if found is None:
            return {"ok": False, "path": ""}
        path = str(found)
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "path": path}
    try:
        src = json.loads(p.read_text(encoding="utf-8")).get("source", {}).get("name", "")
    except (OSError, ValueError, AttributeError):
        src = ""
    return {
        "ok": True,
        "path": str(p),
        "name": p.name,
        "source": src,
        "date": time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime)),
    }


def kill_tree(p: subprocess.Popen) -> None:
    """Cancels ShotSync AND everything it started (ffmpeg in the foreground and in the background, even if
    paused): ending only Python would leave orphan ffmpeg processes writing."""
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(p.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=0x08000000,  # CREATE_NO_WINDOW
        )
    else:
        import signal

        try:
            os.killpg(p.pid, signal.SIGKILL)  # its process group: the program and its ffmpeg processes
        except OSError:
            p.kill()


def program_options(language: str = "en") -> list:
    """The program options, read from its own argument parser."""
    if str(ROOT_DIR) not in sys.path:
        sys.path.insert(0, str(ROOT_DIR))
    # always the current version of the program, without restarting the launcher: its modules are unloaded
    # and read again (except the launcher itself)
    for name in [
        m for m in sys.modules if m.startswith("shotsync.") and not m.startswith("shotsync.launcher")
    ]:
        del sys.modules[name]
    os.environ["SHOTSYNC_LANG"] = language  # help texts in the language of the page
    cli = importlib.import_module("shotsync.cli")
    out = []
    for a in cli.build_parser()._actions:
        if isinstance(a, (argparse._HelpAction, argparse._VersionAction)) or a.dest == "lang":
            continue
        if isinstance(a, (argparse._StoreTrueAction, argparse._StoreFalseAction)):
            kind = "bool"
        elif a.choices:
            kind = "choice"
        elif a.type is int:
            kind = "int"
        elif a.type is float:
            kind = "float"
        elif a.type is Path:
            kind = "path"
        else:
            kind = "text"
        default = str(a.default) if isinstance(a.default, Path) else a.default
        const = str(a.const) if isinstance(a.const, Path) else a.const
        out.append(
            {
                "dest": a.dest,
                "flag": a.option_strings[0] if a.option_strings else None,
                "positional": not a.option_strings,
                "type": kind,
                "choices": [str(c) for c in a.choices] if a.choices else None,
                "default": default if not isinstance(default, list) else [],
                "optional_value": a.nargs == "?",
                "const": const,
                "repeatable": isinstance(a, argparse._AppendAction),
                "help": (a.help or "").replace("%%", "%"),
            }
        )
    return out


def console_python() -> str:
    """The Python for the programs the window starts (analysis, dialogs): python.exe next to pythonw.exe when
    the window was started without a console (its children would otherwise open console windows)."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").is_file():
        return str(exe.with_name("python.exe"))
    return sys.executable


def _dialog(code: str, *arguments: str, language: str = "en") -> str:
    """Native file dialog (Windows/macOS/Linux) with tkinter, in a separate process."""
    # the dialog writes the path in UTF-8 (on Windows, without this, it comes out in the console code page
    # and accented characters arrive broken)
    r = subprocess.run(
        [console_python(), "-c", code, *arguments],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=dict(os.environ, PYTHONIOENCODING="utf-8"),
    )
    if r.returncode != 0:
        raise RuntimeError(tr("the dialog could not be opened: ", language) + r.stderr.strip()[-300:])
    return str(Path(r.stdout.strip())) if r.stdout.strip() else ""


def choose_file(kind: str, initial: str, language: str = "en") -> str:
    """Opens a native dialog. kind: 'video', 'sub', 'analysis', 'exe', 'any', 'folder' or 'save:.ext'."""
    root = (
        "import sys, json, tkinter as tk, tkinter.filedialog as fd\n"
        "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True); r.update()\n"
    )
    if kind.startswith("save"):  # "save:.mkv"
        ext = kind.split(":", 1)[1] if ":" in kind else ""
        ini = Path(initial) if initial else None
        return _dialog(
            root + "p = fd.asksaveasfilename(parent=r, title=sys.argv[4], initialdir=sys.argv[1] or None,"
            " initialfile=sys.argv[2], defaultextension=sys.argv[3],"
            " filetypes=[('*' + sys.argv[3], '*' + sys.argv[3]), (sys.argv[5], '*.*')])\nprint(p or '')\n",
            str(ini.parent) if ini else "",
            ini.name if ini else "",
            ext,
            tr("Save as", language),
            tr("All files", language),
            language=language,
        )
    if kind == "folder":
        ini = (
            initial
            if initial and Path(initial).is_dir()
            else (str(Path(initial).parent) if initial and Path(initial).parent.is_dir() else "")
        )
        return _dialog(
            root + "p = fd.askdirectory(parent=r, title=sys.argv[2], initialdir=sys.argv[1] or None)\n"
            "print(p or '')\n",
            ini,
            tr("Choose folder", language),
            language=language,
        )
    patterns, title = {
        "sub": ([("Subtitles", SUBTITLE_PATTERNS), ("All files", "*.*")], "Choose subtitles"),
        "analysis": (
            [("Saved analysis", "*.analysis.json"), ("All files", "*.*")],
            "Choose a saved analysis",
        ),
        "exe": (
            [("Program", "*.exe"), ("All files", "*.*")] if os.name == "nt" else [("All files", "*")],
            "Choose program",
        ),
        "any": ([("All files", "*.*")], "Choose file"),
    }.get(kind, ([("Video", VIDEO_PATTERNS), ("All files", "*.*")], "Choose video"))
    patterns = [(tr(n, language), p) for n, p in patterns]
    ini = initial if initial and Path(initial).exists() else ""
    if ini and Path(ini).is_file():
        ini = str(Path(ini).parent)
    return _dialog(
        root + "p = fd.askopenfilename(parent=r, title=sys.argv[1], initialdir=sys.argv[2] or None,"
        " filetypes=json.loads(sys.argv[3]))\nprint(p or '')\n",
        tr(title, language),
        ini,
        json.dumps(patterns),
        language=language,
    )


def start_job(cmd: list, cwd: str | None) -> bool:
    """Runs the program in the background and keeps its output for the page."""
    with JOB_LOCK:
        if JOB["running"]:
            return False
        JOB.update(running=True, lines=[], events=[], code=None, proc=None, id=JOB["id"] + 1)
    JOB["lines"].append("> " + " ".join(f'"{c}"' if " " in str(c) else str(c) for c in cmd))

    def run() -> None:
        # the log of the program always in English, whatever the language of the page (the page translates the
        # progress labels it shows itself, see /api/program_texts)
        env = dict(os.environ, PYTHONIOENCODING="utf-8", SHOTSYNC_EVENTS="1", SHOTSYNC_LANG="en")
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=env,
                **({} if os.name == "nt" else {"start_new_session": True}),
            )
            JOB["proc"] = proc
            rest = b""
            while True:
                chunk = proc.stdout.read1(4096)
                if not chunk:
                    break
                rest += chunk
                parts = re.split(rb"[\r\n]", rest)
                rest = parts.pop()
                for part in parts:
                    text = part.decode("utf-8", "replace").rstrip()
                    if text.startswith("@@EVENT "):  # what the analysis has found so far: for the sync bar
                        try:
                            JOB["events"].append(json.loads(text[8:]))
                        except ValueError:
                            pass
                    elif text:
                        JOB["lines"].append(text)  # the page collapses the progress bars
            if rest.strip():
                JOB["lines"].append(rest.decode("utf-8", "replace"))
            JOB["code"] = proc.wait()
        except Exception as e:  # noqa: BLE001
            JOB["lines"].append(f"ERROR: {e}")
            JOB["code"] = -1
        JOB["running"] = False
        JOB["proc"] = None

    threading.Thread(target=run, daemon=True).start()
    return True


def analysis_model(path: str, target: str, source: str = "") -> dict:
    """The saved analysis as the page draws it: target duration, video segments, differences and audio
    ranges, all in target seconds."""
    found = find_analysis(path, target, source)
    if not found["ok"]:
        return {"ok": False}
    d = json.loads(Path(found["path"]).read_text(encoding="utf-8"))
    fps = float(d["target"]["fps"])
    return {
        "ok": True,
        "fps": fps,
        "source_fps": float(d["source"]["fps"]),
        "duration": d["target"]["frames"] / fps,
        "segments": [[t["target_start"], t["target_end"], t["offset_seconds"]] for t in d["segments"]],
        "differences": [
            [x["n0"] / fps, (x["n0"] + max(x["frames_dst"], 0)) / fps, x["kind"], max(x["frames_src"], 0)]
            for x in d["differences"]
        ],
        "splices": [[e["t"], e["D"], bool(e["silence"])] for e in d.get("splices", [])],
        "audio": [[g["start"], g["end"], g["measured"], g["A"]] for g in d["audio"]],
        # for the editor: more about each segment and audio clip, and what its waveforms need
        "segments_info": [
            [t["offset_frames"], t.get("shots", 0), t.get("confidence", 0), t.get("frames", 0)] for t in d["segments"]
        ],
        "audio_info": [[g.get("confidence", 0)] for g in d["audio"]],
        "source_path": d["source"].get("path", ""),
        "target_path": d["target"].get("path", ""),
        "audio_speed": float(d.get("audio_speed") or d.get("speed") or 1.0),
        # what the editor changes, as the analysis keeps it
        "raw": {
            "path": found["path"],
            "ratio": float(d["ratio"]),
            "source_frames": int(d["source"]["frames"]),
            "target_frames": int(d["target"]["frames"]),
            "segments": [
                {k: t[k] for k in ("a0", "a1", "offset_frames", "shots", "confidence", "non_matching_shots",
                                   "different_length_shots", "edited") if k in t}
                for t in d["segments"]
            ],  # fmt: skip
            "audio": [
                {k: g[k] for k in ("start", "end", "A", "measured", "method", "confidence", "visual", "edited", "cut",
                                   "gain_db", "fade_in", "fade_out") if k in g}  # fmt: skip
                for g in d["audio"]
            ],
            "edited": d.get("edited"),
            "markers": d.get("markers", []),
            "gap_gains": d.get("gap_gains", []),
        },
        "markers": [[m["t"], m.get("text", ""), m.get("color", "")] for m in d.get("markers", [])],
    }


PEAKS = {}
PEAKS_RATE = 100  # waveform points per second


def waveform(path: str, target: str = "") -> tuple:
    """Waveform of a video for the editor: the loudest point of every 10 ms (0-255, square root so that the
    quiet parts are still seen), from the audio that the analysis keeps in the target's work folder (nothing is
    decoded or written). Returns (bytes, speed of that audio), or (b"", 0) if there is none."""
    import numpy as np

    from ..video.reader import cache_file

    p = Path(path)
    cache = cache_file(p, ".measure_audio.npz", Path(target) if target else p)
    if not p.is_file() or not cache.is_file():
        return b"", 0.0
    key = (str(cache), cache.stat().st_mtime)
    if key not in PEAKS:
        with np.load(cache) as d:
            x, sr, speed = d["x"], int(d["sr"]), float(d["speed"])
        n = max(1, sr // PEAKS_RATE)
        m = len(x) // n
        peaks = np.abs(x[: m * n].reshape(m, n)).max(axis=1)
        top = float(np.percentile(peaks, 99.9)) or 1.0
        PEAKS.clear()  # one film at a time is enough (the two versions of the open analysis)
        PEAKS[key] = ((np.sqrt(np.clip(peaks / top, 0, 1)) * 255).astype(np.uint8).tobytes(), speed)
    return PEAKS[key]


TILES = {}


def tile(path: str, t: float, width: int) -> bytes:
    """A frame of the video at time t for the editor's picture track (kept while the program is open)."""
    p = Path(path)
    key = (str(p), p.stat().st_mtime, round(t, 3), width)
    if key not in TILES:
        if len(TILES) > 600:
            TILES.pop(next(iter(TILES)))
        TILES[key] = _grab_frame(p, t, width)
    return TILES[key]


def _grab_frame(path: Path, t: float, width: int = 640) -> bytes:
    """One frame of a video at time t, as JPEG (square pixels)."""
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{max(t, 0):.3f}", "-i", str(path), "-frames:v", "1", "-vf",
         f"scale='trunc(iw*sar/2)*2':ih,scale={width}:-2", "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "4",
         "-"],
        capture_output=True,
        check=False,
    )  # fmt: skip
    if r.returncode != 0 or not r.stdout:
        raise RuntimeError(r.stderr.decode("utf-8", "replace").strip()[-300:] or "ffmpeg")
    return r.stdout


THUMBNAILS = {}


def thumbnail(path: str) -> bytes:
    """A frame from 10 % into the video, to show on its card."""
    p = Path(path)
    key = (str(p), p.stat().st_mtime)
    if key not in THUMBNAILS:
        info = probe(p)
        THUMBNAILS[key] = _grab_frame(p, info["duration"] * 0.1, 320)
    return THUMBNAILS[key]


def source_time(analysis: dict, t: float) -> tuple:
    """Source time that corresponds to target time t, and whether it is inside a synced segment (outside one,
    the offset of the nearest earlier segment is used)."""
    fps_t, fps_s = float(analysis["target"]["fps"]), float(analysis["source"]["fps"])
    ratio = float(analysis.get("ratio", 1.0))
    fn = t * fps_t
    best, inside = None, False
    for seg in analysis["segments"]:
        n0 = ratio * seg["a0"] + seg["offset_frames"]
        n1 = ratio * seg["a1"] + seg["offset_frames"]
        if n0 - 0.5 <= fn <= n1 + 0.5:
            best, inside = seg, True
            break
        if n0 <= fn or best is None:
            best = seg
    a = (fn - best["offset_frames"]) / ratio
    return a / fps_s, inside


def compare_frames(source: str, target: str, t: float, analysis: str = "") -> dict:
    """'Ver': the target frame at t and the source frame the analysis pairs with it."""
    import base64

    found = find_analysis(analysis, target, source)
    out = {"t": t, "target": None, "source": None, "inside": False}
    d = json.loads(Path(found["path"]).read_text(encoding="utf-8")) if found["ok"] else None
    t_grab = t
    if d:  # the whole frame at t: ffmpeg gives the frames that start at the time asked or later, so half a
        # frame before the start of the frame (asking for a time inside it gave the next one)
        fps_t = float(d["target"]["fps"])
        n = int(t * fps_t + 1e-6)
        t = n / fps_t
        t_grab = max(0.0, (n - 0.5) / fps_t)
        out["t"] = t
    # a frame that cannot be read (e.g. a time after the end of the video) leaves its box empty, with a short
    # explanation on the page, instead of the ffmpeg error
    try:
        img = _grab_frame(Path(target), t_grab)
        out["target"] = "data:image/jpeg;base64," + base64.b64encode(img).decode()
    except RuntimeError:
        pass
    if d:
        ts, inside = source_time(d, t)
        fps_s = float(d["source"]["fps"])
        a = int(round(ts * fps_s))
        out["source_t"], out["inside"] = a / fps_s, inside
        if a >= 0:
            try:
                img = _grab_frame(Path(source), max(0.0, (a - 0.5) / fps_s))
                out["source"] = "data:image/jpeg;base64," + base64.b64encode(img).decode()
            except RuntimeError:
                pass
    return out


class Handler(BaseHTTPRequestHandler):
    """HTTP requests of the page: static files and the /api/ calls."""

    def log_message(self, *a) -> None:
        pass

    def _send(self, data: bytes, content_type: str, code: int = 200) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code: int = 200) -> None:
        self._send(
            json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", code
        )

    def _static(self, name: str) -> None:
        path = (STATIC_DIR / (name or "index.html")).resolve()
        if STATIC_DIR not in path.parents or not path.is_file():
            self.send_error(404)
            return
        kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if kind.startswith("text/") or kind.endswith("javascript"):
            kind += "; charset=utf-8"
        self._send(path.read_bytes(), kind)

    def do_GET(self) -> None:
        u = urlparse(self.path)
        q = parse_qs(u.query)
        language = q.get("lang", ["en"])[0]
        try:
            if u.path == "/api/options":
                self._json(
                    {
                        "options": program_options(language),
                        "program": str(PACKAGE_DIR),
                        "python": console_python(),
                    }
                )
            elif u.path == "/api/program_texts":
                # the translations of the program messages, for the progress labels the page shows
                f = PACKAGE_DIR / "locale" / f"{language}.json"
                self._json(
                    json.loads(f.read_text(encoding="utf-8")) if language != "en" and f.exists() else {}
                )
            elif u.path == "/api/probe":
                self._json(probe(Path(q["path"][0]), language))
            elif u.path == "/api/analysis":
                self._json(find_analysis(q.get("path", [""])[0], q.get("target", [""])[0], q.get("source", [""])[0]))
            elif u.path == "/api/analysis_data":
                self._json(analysis_model(q.get("path", [""])[0], q.get("target", [""])[0], q.get("source", [""])[0]))
            elif u.path == "/api/thumb":
                self._send(thumbnail(q["path"][0]), "image/jpeg")
            elif u.path == "/api/waveform":
                data, speed = waveform(q["path"][0], q.get("target", [""])[0])
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("X-Rate", str(PEAKS_RATE))
                self.send_header("X-Speed", repr(speed))
                self.end_headers()
                self.wfile.write(data)
            elif u.path == "/api/tile":
                self._send(tile(q["path"][0], float(q["t"][0]), int(q.get("w", ["160"])[0])), "image/jpeg")
            elif u.path == "/api/frames":
                self._json(
                    compare_frames(
                        q["source"][0], q["target"][0], float(q["t"][0]), q.get("analysis", [""])[0]
                    )
                )
            elif u.path == "/api/player":
                self._json(PREVIEW.status())
            elif u.path == "/api/editor":
                self._json(PREVIEW.editor_status())
            elif u.path == "/api/log":
                since = int(q.get("since", ["0"])[0])
                events_since = int(q.get("events_since", ["0"])[0])
                self._json(
                    {
                        "lines": JOB["lines"][since:],
                        "total": len(JOB["lines"]),
                        "events": JOB["events"][events_since:],
                        "events_total": len(JOB["events"]),
                        "running": JOB["running"],
                        "code": JOB["code"],
                        "id": JOB["id"],
                    }
                )
            elif not u.path.startswith("/api/"):
                self._static(u.path.lstrip("/"))
            else:
                self.send_error(404)
        except Exception as e:  # noqa: BLE001
            self._json({"error": str(e)}, 500)

    def do_POST(self) -> None:
        u = urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}") if n else {}
        language = body.get("lang", "en")
        try:
            if u.path == "/api/choose":
                self._json(
                    {"path": choose_file(body.get("type", "video"), body.get("initial", ""), language)}
                )
            elif u.path == "/api/run":
                if not PACKAGE_DIR.is_dir():
                    return self._json(
                        {
                            "ok": False,
                            "error": tr("The program folder is missing: {0}", language).format(PACKAGE_DIR),
                        }
                    )
                args = [str(x) for x in body.get("args", [])]
                videos = [x for x in args if not x.startswith("--")][:2]
                for x in videos:
                    if not Path(x).is_file():
                        return self._json(
                            {"ok": False, "error": tr("Video not found: {0}", language).format(x)}
                        )
                cwd = str(Path(videos[-1]).parent) if videos else None
                ok = start_job([console_python(), "-u", str(PACKAGE_DIR)] + args, cwd)
                self._json({"ok": ok, "error": None if ok else tr("a process is already running", language)})
            elif u.path == "/api/play":
                r = PREVIEW.play(
                    body.get("source", ""),
                    body.get("target", ""),
                    body.get("analysis", ""),
                    float(body.get("t", 0)),
                    body.get("pitch", "keep"),
                    bool(body.get("silent_gaps")),
                    language,
                    find_analysis,
                )
                if not r["ok"] and r.get("error"):
                    r["error"] = tr(r["error"], language)
                self._json(r)
            elif u.path == "/api/play_jump":
                self._json(PREVIEW.jump(float(body.get("delta", 0))))
            elif u.path == "/api/editor":
                self._json(PREVIEW.editor(body, find_analysis))
            elif u.path == "/api/audio_match":
                from .editing import audio_match

                found = find_analysis(body.get("analysis", ""), body.get("target", ""), body.get("source", ""))
                if not found["ok"]:
                    self._json({"ok": False})
                else:
                    d = json.loads(Path(found["path"]).read_text(encoding="utf-8"))
                    self._json(audio_match(d, body.get("source") or d["source"]["path"], body.get("target") or d["target"]["path"],
                                           float(body["start"]), float(body["end"]), float(body["A"])))  # fmt: skip
            elif u.path == "/api/editor_save":
                from .editing import save_edits

                found = find_analysis(body.get("analysis", ""), body.get("target", ""), body.get("source", ""))
                if not found["ok"] or JOB["running"]:
                    self._json({"ok": False, "error": "The analysis cannot be saved now."})
                else:
                    try:
                        self._json(save_edits(found["path"], body["segments"], body["audio"], body.get("source", ""),
                                              body.get("markers"), body.get("gap_gains")))  # fmt: skip
                    except (OSError, ValueError, KeyError) as e:
                        self._json({"ok": False, "error": str(e)})
            elif u.path == "/api/cancel":
                p = JOB.get("proc")
                if p and p.poll() is None:
                    kill_tree(p)
                    JOB["lines"].append("Cancelled (ShotSync and the ffmpeg processes it was running).")
                self._json({"ok": True})
            else:
                self.send_error(404)
        except Exception as e:  # noqa: BLE001
            self._json({"ok": False, "error": str(e)}, 500)


class Server(ThreadingHTTPServer):
    """HTTP server that refuses a port already in use."""

    # On Windows, SO_REUSEADDR allows opening a port ALREADY used by another process (for example, an earlier
    # launcher still open) and the window ends up talking to the old one.
    allow_reuse_address = os.name != "nt"

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def main() -> int:
    """Starts the local server and opens the program window on its page. Returns the exit code."""
    p = argparse.ArgumentParser(prog="shotsync.launcher", description="ShotSync graphical launcher")
    p.add_argument("--port", type=int, default=8766)
    args = p.parse_args()
    for program in ("ffmpeg", "ffprobe"):
        if not shutil.which(program):
            print(f"{program} not found in the PATH", file=sys.stderr)
            return 1
    try:
        from . import qtapp
    except ImportError as e:
        print(f"PySide6 is needed for the ShotSync window (pip install -r requirements.txt): {e}", file=sys.stderr)
        return 1
    srv = None
    for attempt in range(20):
        try:
            srv = Server(("127.0.0.1", args.port + attempt), Handler)
            break
        except OSError:
            continue
    if srv is None:
        print("No free port", file=sys.stderr)
        return 1
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def set_preview(obj):
        global PREVIEW
        PREVIEW = obj

    try:
        return qtapp.run(f"http://127.0.0.1:{srv.server_address[1]}/", set_preview)
    finally:
        p_ = JOB.get("proc")
        if p_ and p_.poll() is None:  # the window closed while analysing or exporting: stop it
            kill_tree(p_)
        srv.shutdown()
