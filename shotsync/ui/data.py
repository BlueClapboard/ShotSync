"""What the ShotSync window works out from the videos and the saved analysis: what each video has, the saved
analysis and its model for the sync bar and the editor, the waveforms and frames, the options of the program
(read from its own argument parser) and what this computer has (Performance). Plain functions, called by the Qt
interface (shotsync/ui) in its own threads; nothing here opens a window or a network port."""

from __future__ import annotations

import argparse
import importlib
import json
import os
import platform
import subprocess
import sys
import threading
import time
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent.parent  # the program: python <package folder> ...
ROOT_DIR = PACKAGE_DIR.parent
SUBTITLE_PATTERNS = "*.srt *.ass *.ssa *.vtt *.sup *.idx"
VIDEO_PATTERNS = "*.mkv *.mp4 *.m2ts *.mts *.ts *.avi *.vob *.mov *.mpg *.mpeg *.m4v *.wmv *.webm"


# Texts of these functions in Spanish (the window chooses the language: "en" or "es")
TEXTS_ES = {
    "Choose folder": "Elegir carpeta",
    "Save as": "Guardar como",
    "All files": "Todos",
    "Subtitles": "Subtítulos",
    "Choose subtitles": "Elegir subtítulos",
    "Saved analysis": "Análisis guardado",
    "Choose a saved analysis": "Elegir un análisis guardado",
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
    """A text of these functions in the language of the window."""
    return TEXTS_ES.get(text, text) if language == "es" else text


def _bitrate(stream: dict, tags: dict):
    """Bitrate of a track in b/s: the stream's, or the BPS tag mkvmerge writes (None if unknown)."""
    for v in (stream.get("bit_rate"), tags.get("BPS"), tags.get("BPS-eng")):
        try:
            if v and int(v) > 0:
                return int(v)
        except (TypeError, ValueError):
            pass
    return None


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
    from ..output.bitmap_subs import BITMAP_SUBS
    from ..output.subtitles import TEXT_SUBS

    syncable = set(TEXT_SUBS) | set(BITMAP_SUBS)  # text, PGS and VobSub (not DVB, XSUB...)

    video, audio, subs, text_subs, sub_tracks = None, [], 0, 0, []
    for s in d.get("streams", []):
        tags = s.get("tags", {}) or {}
        if s["codec_type"] == "video" and video is None and not s.get("disposition", {}).get("attached_pic"):
            num, den = (s.get("avg_frame_rate") or s.get("r_frame_rate") or "0/1").split("/")
            fps = float(num) / float(den) if float(den) else 0
            video = dict(
                codec=s.get("codec_name"),
                width=s.get("width"),
                height=s.get("height"),
                fps=round(fps, 3),
                language=tags.get("language", "und"),
                title=tags.get("title", ""),
            )
        elif s["codec_type"] == "audio":
            audio.append(
                dict(
                    n=len(audio),
                    codec=s.get("codec_name"),
                    profile=s.get("profile") or "",  # (e.g. DTS, DTS-ES, DTS-HD MA, DTS-HD MA + DTS:X)
                    channels=s.get("channels"),
                    language=tags.get("language", "und"),
                    title=tags.get("title", ""),
                    default=bool(s.get("disposition", {}).get("default")),
                    bitrate=_bitrate(s, tags),
                    bits=int(s.get("bits_per_raw_sample") or s.get("bits_per_sample") or 0) or None,
                )
            )
        elif s["codec_type"] == "subtitle":
            subs += 1
            text_subs += s.get("codec_name") in syncable  # the ones that can be synced
            sub_tracks.append(
                dict(
                    n=len(sub_tracks),
                    codec=s.get("codec_name") or "",
                    text=s.get("codec_name") in syncable,  # (can be synced: the name stays for the options)
                    language=tags.get("language", "und"),
                    title=tags.get("title", ""),
                    forced=bool(s.get("disposition", {}).get("forced")),
                    default=bool(s.get("disposition", {}).get("default")),
                    # how many lines, when the file says it (the statistics mkvmerge writes), else None
                    lines=next((int(v) for k, v in tags.items() if k.upper().startswith("NUMBER_OF_FRAMES") and str(v).isdigit()), None),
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


TRACKS = {}  # video path -> audio track of the analysis open (its measured audio and waveform are those of that track)


def audio_cache(p: Path, suffix: str, reference) -> Path:
    """What the analysis keeps of the audio track of video p that the open analysis uses (see TRACKS)."""
    from ..video.reader import cache_file_track

    return cache_file_track(p, suffix, TRACKS.get(str(p), 0), Path(reference) if reference else p)


def find_analysis(path: str, reference: str, source: str = "", source_track=0, reference_track=0) -> dict:
    """Is there a saved analysis? (empty path: the one of this pair of videos, see analysis_store.find_saved:
    without the source video it cannot be known which one it is)."""
    from ..analysis_store import find_saved

    if not path:
        if not (reference and source and Path(source).is_file()):
            return {"ok": False, "path": ""}
        found = find_saved(Path(source), Path(reference), source_track, reference_track)
        if found is None:
            return {"ok": False, "path": ""}
        path = str(found)
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "path": path}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        src, polarity = d.get("source", {}).get("name", ""), d.get("source_polarity")
        forced = d.get("forced_subs") or None
    except (OSError, ValueError, AttributeError):
        src, polarity, forced = "", None, None
    return {
        "ok": True,
        "path": str(p),
        "name": p.name,
        "source": src,
        "source_polarity": polarity,  # (detected by the analysis, audio/polarity; None: before it)
        "forced": forced,  # (the forced subtitles made in the editor, S1: their recipe; None: there are none)
        "date": time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime)),
    }


def program_options(language: str = "en") -> list:
    """The program options, read from its own argument parser."""
    if str(ROOT_DIR) not in sys.path:
        sys.path.insert(0, str(ROOT_DIR))
    # the program's modules are read again, so that the help texts translated when a module is imported
    # (codecs, formats...) come in this language; the window's own modules stay (ui.analysis.read_options
    # also puts back any module of the window that was loaded meanwhile)
    window = ("shotsync.launcher", "shotsync.ui", "shotsync.playback", "shotsync.applog")
    for name in [m for m in sys.modules if m.startswith("shotsync.") and not m.startswith(window)]:
        del sys.modules[name]
    os.environ["SHOTSYNC_LANG"] = language  # help texts in the language of the window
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


SYSTEM: dict = {}


def set_performance(body: dict) -> None:
    """The Performance setting for what the window itself decodes (preview and editor): hardware
    decoding (resources). The analysis gets it as its option."""
    from .. import resources

    os.environ[resources.DECODE] = "off" if body.get("hw_decode") == "off" else "auto"


def system_info() -> dict:
    """What the Performance settings can use on this computer: logical processors, the graphics card(s), the
    hardware decoders of ffmpeg and whether CUDA calculations (CuPy) work. Found once, in the background (the
    first answers carry what is known so far)."""
    from .. import resources

    if not SYSTEM:
        SYSTEM.update(processors=resources.logical_processors(),
                      gpus=[], decoders=[], cuda=None, cuda_addon=False, cuda_offer=False, ready=False)  # fmt: skip
        threading.Thread(target=_find_system, daemon=True).start()
    return dict(SYSTEM)


def _find_system() -> None:
    hidden = {"creationflags": 0x08000000} if os.name == "nt" else {}
    try:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-hwaccels"], capture_output=True, text=True, timeout=20, **hidden)
        SYSTEM["decoders"] = [x.strip() for x in r.stdout.splitlines()[1:] if x.strip()]
    except Exception:  # noqa: BLE001
        pass
    SYSTEM["gpus"] = _gpu_names(hidden)
    try:  # CuPy in a separate process: loading CUDA in the window would take its memory for nothing
        code = f"import sys; sys.path.insert(0, {str(ROOT_DIR)!r}); from shotsync.cuda import device_name; print(device_name())"
        r = subprocess.run([console_python(), "-c", code], capture_output=True, text=True, timeout=120, **hidden)
        SYSTEM["cuda"] = r.stdout.strip().splitlines()[-1] if r.returncode == 0 and r.stdout.strip() else ""
    except Exception:  # noqa: BLE001
        SYSTEM["cuda"] = ""
    # the optional CUDA component (cuda): offered on Windows and Linux (x86-64) with an NVIDIA card
    from .. import cuda

    SYSTEM["cuda_addon"] = os.path.isdir(cuda.ADDON)
    SYSTEM["cuda_offer"] = (
        sys.platform in ("win32", "linux")
        and platform.machine().lower() in ("amd64", "x86_64")
        and any("nvidia" in g.lower() for g in SYSTEM["gpus"])
    )
    SYSTEM["ready"] = True


def _gpu_names(hidden: dict) -> list:
    """Names of the graphics cards, as the system lists them."""
    try:
        if os.name == "nt":
            r = subprocess.run(["powershell", "-NoProfile", "-Command",
                                "(Get-CimInstance Win32_VideoController).Name"], capture_output=True, text=True, timeout=20, **hidden)  # fmt: skip
        elif sys.platform == "darwin":
            r = subprocess.run(["system_profiler", "SPDisplaysDataType"], capture_output=True, text=True, timeout=20)
            return [x.split(":", 1)[1].strip() for x in r.stdout.splitlines() if "Chipset Model" in x]
        else:
            r = subprocess.run(["sh", "-c", "lspci | grep -Ei 'vga|3d|display'"], capture_output=True, text=True, timeout=20)
            return [x.split(":", 2)[-1].strip() for x in r.stdout.splitlines() if x.strip()]
        return [x.strip() for x in r.stdout.splitlines() if x.strip()]
    except Exception:  # noqa: BLE001
        return []


def analysis_model(path: str, reference: str, source: str = "", source_track=0, reference_track=0) -> dict:
    """The saved analysis as the window draws it: reference duration, video segments, differences and audio
    ranges, all in reference seconds."""
    found = find_analysis(path, reference, source, source_track, reference_track)
    if not found["ok"]:
        return {"ok": False}
    d = json.loads(Path(found["path"]).read_text(encoding="utf-8"))
    use_tracks(d, source, reference)
    fps = float(d["reference"]["fps"])
    return {
        "ok": True,
        "fps": fps,
        "source_fps": float(d["source"]["fps"]),
        "duration": d["reference"]["frames"] / fps,
        "segments": [[t["reference_start"], t["reference_end"], t["offset_seconds"]] for t in d["segments"]],
        "differences": [
            [x["n0"] / fps, (x["n0"] + max(x["frames_ref"], 0)) / fps, x["kind"], max(x["frames_src"], 0)]
            for x in d["differences"]
        ],
        "splices": [[e["t"], e["D"], bool(e["silence"])] for e in d.get("splices", [])],
        "found": d.get("audio_found", []),
        "audio": [[g["start"], g["end"], g["measured"], g["A"]] for g in d["audio"]],
        # for the editor: more about each segment and audio clip, and what its waveforms need
        "segments_info": [
            [t["offset_frames"], t.get("shots", 0), t.get("confidence", 0), t.get("frames", 0)] for t in d["segments"]
        ],
        "source_path": d["source"].get("path", ""),
        "reference_path": d["reference"].get("path", ""),
        "audio_speed": float(d.get("audio_speed") or d.get("speed") or 1.0),
        # what the editor changes, as the analysis keeps it
        "raw": {
            "path": found["path"],
            "ratio": float(d["ratio"]),
            "source_frames": int(d["source"]["frames"]),
            "reference_frames": int(d["reference"]["frames"]),
            "segments": [
                {k: t[k] for k in ("a0", "a1", "offset_frames", "shots", "confidence", "non_matching_shots",
                                   "different_length_shots", "edited") if k in t}
                for t in d["segments"]
            ],  # fmt: skip
            "audio": [
                {k: g[k] for k in ("start", "end", "A", "measured", "method", "confidence", "visual", "edited", "cut",
                                   "gain_db", "fade_in", "fade_out", "xfade_in", "xfade_out", "xfade_in_shift",
                                   "xfade_out_shift", "fade_in_curve", "fade_out_curve", "xfade_in_curve",
                                   "xfade_out_curve", "A_picture", "A_wave", "inherited") if k in g}  # fmt: skip
                for g in d["audio"]
            ],
            "edited": d.get("edited"),
            "markers": d.get("markers", []),
            "gap_gains": d.get("gap_gains", []),
            "gap_eq": d.get("gap_eq", []),
            "gap_offsets": d.get("gap_offsets", []),
            "ref_cuts": d.get("ref_cuts", []),
            "ref_markers": d.get("ref_markers", []),
            "blanks": d.get("blank_ranges", []),
            **({"forced_subs": d["forced_subs"]} if d.get("forced_subs") else {}),
        },
        "markers": [[m["t"], m.get("text", ""), m.get("color", "")] for m in d.get("markers", [])],
    }


PEAKS = {}
PEAKS_RATE = 100  # waveform points per second


def use_tracks(d: dict, source: str = "", reference: str = "") -> None:
    """The audio tracks of an analysis: its measured audio and waveforms are those of these tracks (TRACKS)."""
    o = d.get("options", {}) if isinstance(d, dict) else {}
    for path, key in ((source or d.get("source", {}).get("path", ""), "source_track"),
                      (reference or d.get("reference", {}).get("path", ""), "reference_track")):  # fmt: skip
        if path:
            TRACKS[str(Path(path))] = int(o.get(key) or 0)


def waveform(path: str, reference: str = "") -> tuple:
    """Waveform of a video for the editor, at the real level of its audio: for every 10 ms the lowest and the
    highest sample of the track with all its channels (int8 pairs, full scale = ±127; audio.wavepeaks: not the mix
    the sync is measured on, which adds the channels up and looked clipped where the audio does not clip), on the
    timeline of the audio of the analysis. Kept in the reference's work folder (made in the analysis; for an
    analysis made before, once here from the original). Returns (bytes, speed of that audio), or (b"", 0) if there
    is none. Closer, the editor asks for the real samples (samples())."""
    import numpy as np

    from ..audio import wavepeaks
    from ..playback import editcache

    p = Path(path)
    tg = Path(reference) if reference else p
    cache = audio_cache(p, ".measure_audio.npz", tg)
    if not p.is_file() or not cache.is_file():
        return b"", 0.0
    key = (str(cache), cache.stat().st_mtime)
    if key not in PEAKS:
        try:
            with np.load(cache) as d:  # (only what it needs: the speed and the track of the audio of the analysis)
                speed, track = float(d["speed"]), int(d["track"])
        except (OSError, ValueError, KeyError):
            return b"", 0.0
        # kept in the work folder (small: 2 bytes per 10 ms), made again when the audio of the analysis changes
        mm = wavepeaks.load(audio_cache(p, wavepeaks.SUFFIX, tg), p, speed)
        if mm is None:
            with editcache.HEAVY:  # (the editor's one-off jobs, one at a time)
                try:
                    mm = wavepeaks.from_original(p, track, speed)
                except (OSError, ValueError, subprocess.SubprocessError):
                    mm = None
            if mm is None:
                return b"", 0.0
            try:
                wavepeaks.save(p, track, speed, mm, tg)
            except OSError:
                pass
        PEAKS[key] = (mm.tobytes(), speed)
        if len(PEAKS) > 2:  # one film at a time is enough (the two versions of the open analysis)
            PEAKS.pop(next(iter(PEAKS)))
    return PEAKS[key]


SAMPLES = {}
SAMPLES_RATE = 48000  # the real waveform of the editor, at the sample


def samples(path: str, reference: str, t0: float, dur: float) -> tuple:
    """The real wave of a video between t0 and t0 + dur (in the timeline of the audio of the analysis, i.e.
    with its speed corrected), each of its channels as it is (the real level; int16 at 48 kHz, interleaved),
    decoded from the original: the editor asks for it when it is zoomed in closer than the 10 ms of waveform().
    Where it is exactly is found with the mix of its channels, as the audio of the analysis (_lag). Returns
    (bytes, the exact start, channels)."""
    p = Path(path)
    cache = audio_cache(p, ".measure_audio.npz", reference)
    if not p.is_file() or not cache.is_file():
        return b"", t0, 1
    begin = max(0.0, t0)
    key = (str(p), str(cache), begin, round(dur, 3))
    if key not in SAMPLES:
        if len(SAMPLES) > 120:
            SAMPLES.pop(next(iter(SAMPLES)))
        x, sr8, track, speed = _measure_audio(cache)
        data = _decode_window(p, track, speed, begin / speed, dur / speed)
        shown = _decode_window(p, track, speed, begin / speed, dur / speed, channels=True)
        SAMPLES[key] = (shown, float(begin + _lag(str(p), data, x, sr8, begin)),  # (a plain float for the header)
                        _CHANNELS.get((str(p), track), 1))  # fmt: skip
    return SAMPLES[key]


_MEASURE = {}
_LAGS = {}


def _measure_audio(cache: Path):
    """The audio of the analysis (8 kHz, the timeline of every offset), kept while it is open."""
    import numpy as np

    k = (str(cache), cache.stat().st_mtime)
    if k not in _MEASURE:
        if len(_MEASURE) > 1:
            _MEASURE.clear()
        with np.load(cache) as d:
            _MEASURE[k] = (d["x"], int(d["sr"]), int(d["track"]), float(d["speed"]))
    return _MEASURE[k]


def _lag(key: str, data: bytes, x, sr8: int, u0: float) -> float:
    """How far the decoded piece is from the same sound in the audio of the analysis (s): that one decided
    every offset and is what the export plays (decoded whole, with its timestamps corrected), and a piece
    decoded on its own can be some ms away from it. Found by correlation, to a fraction of its samples; where
    it cannot be found (silence), the last one found nearby in that film."""
    import numpy as np

    y = np.frombuffer(data, np.int16).astype(np.float32) / 32767
    k = SAMPLES_RATE // sr8
    y = y[: len(y) // k * k].reshape(-1, k).mean(axis=1)
    m, i0 = int(0.06 * sr8), int(round(u0 * sr8))
    ref = x[max(0, i0 - m) : i0 + len(y) + m]
    lag = None
    if len(y) > sr8 // 4 and len(ref) > len(y) and np.std(y) > 1e-3:
        c = np.correlate(ref, y, mode="valid")
        j = int(np.argmax(c))
        r = c[j] / (np.linalg.norm(y) * np.linalg.norm(ref[j : j + len(y)]) + 1e-9)
        if r > 0.6:
            f = 0.0
            if 0 < j < len(c) - 1:  # the peak between two samples
                d = c[j - 1] - 2 * c[j] + c[j + 1]
                f = 0.5 * (c[j - 1] - c[j + 1]) / d if d else 0.0
            # (each mean of k samples stands for the middle of them: (k - 1) / 2 samples later)
            lag = (j + f - (i0 - max(0, i0 - m))) / sr8 - (k - 1) / 2 / SAMPLES_RATE
    known = _LAGS.setdefault(key, {})
    if lag is not None:
        known[round(u0)] = lag
        return lag
    near = sorted(known, key=lambda t: abs(t - u0))
    return known[near[0]] if near and abs(near[0] - u0) < 120 else 0.0


_START = {}
_CHANNELS = {}  # (video, track) -> channels of the track (the close-up waveform)


def clip_peaks(path: str, reference: str, ranges: list) -> list:
    """The peak of the original audio of a video in each range [u0, u1] (s, in the timeline of the audio of
    the analysis), all its channels, in dBFS (None: silence or not read): the editor's Audio gain window.
    Decoded from the original, only those ranges; nothing is kept on disk."""
    import math
    import subprocess

    import numpy as np

    from ..playback import editcache
    p = Path(path)
    cache = audio_cache(p, ".measure_audio.npz", reference)
    if not p.is_file() or not cache.is_file():
        return [None] * len(ranges)
    _x, _sr8, track, speed = _measure_audio(cache)
    if str(p) not in _START:
        from ..audio.extraction import audio_info

        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=start_time", "-of", "csv=p=0", str(p)],
                             capture_output=True, text=True).stdout.strip()  # fmt: skip
        try:
            _START[str(p)] = (float(out or 0), int(audio_info(p, track)[0]))
        except (ValueError, TypeError):
            _START[str(p)] = (0.0, 48000)
    start = _START[str(p)][0]
    peaks = []
    with editcache.HEAVY:  # (the editor's one-off jobs, one at a time)
        for u0, u1 in ranges:
            t0, length = start + max(0.0, float(u0)) / speed, max(0.0, float(u1) - max(0.0, float(u0))) / speed
            if length <= 0:
                peaks.append(None)
                continue
            seek = max(0.0, t0 - 2.0)
            cmd = ["ffmpeg", "-v", "error", "-ss", f"{seek:.3f}", "-copyts", "-i", str(p), "-map", f"0:a:{track}", "-vn",
                   "-af", f"atrim=start={t0:.6f}:duration={length:.6f}", "-f", "f32le", "-"]  # fmt: skip
            try:
                raw = np.frombuffer(subprocess.run(cmd, capture_output=True, timeout=600).stdout, np.float32)
            except (OSError, subprocess.SubprocessError):
                raw = np.zeros(0, np.float32)
            m = float(np.max(np.abs(raw))) if len(raw) else 0.0
            peaks.append(round(20 * math.log10(m), 2) if m > 1e-6 else None)
    return peaks


def _decode_window(p: Path, track: int, speed: float, begin: float, length: float, channels: bool = False) -> bytes:
    """Decodes [begin, begin + length] s of the video's track (its own timeline, from the start of the file),
    exactly at the sample (a seek a little before, the timestamps kept as they are with -copyts and atrim at
    the exact time), and puts it on the timeline of the audio of the analysis: SAMPLES_RATE samples per
    second of time·speed (interpolated here: ffmpeg's speed filters lose or add a few ms on a short piece).
    All its channels mixed (the mix the audio of the analysis is measured on), or, with channels, each channel as
    it is (int16 interleaved: the real level, what the editor draws)."""
    import subprocess

    import numpy as np

    from ..audio.extraction import audio_info

    if str(p) not in _START:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=start_time", "-of", "csv=p=0", str(p)],
            capture_output=True, text=True,
        ).stdout.strip()  # fmt: skip
        try:
            _START[str(p)] = (float(out or 0), int(audio_info(p, track)[0]))
        except (ValueError, TypeError):
            _START[str(p)] = (0.0, 48000)
    start, sr = _START[str(p)]
    if channels and (str(p), track) not in _CHANNELS:
        try:
            _CHANNELS[(str(p), track)] = int(audio_info(p, track)[1])
        except (ValueError, TypeError, OSError):
            return b""
    ch = _CHANNELS.get((str(p), track), 1)
    t0 = start + begin
    seek = max(0.0, t0 - 2.0)
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{seek:.3f}", "-copyts", "-i", str(p), "-map", f"0:a:{track}", "-vn",
           "-af", f"atrim=start={t0:.6f}:duration={length + 0.01:.6f},asetpts=PTS-STARTPTS"]  # fmt: skip
    cmd += ([] if channels else ["-ac", "1"]) + ["-f", "f32le", "-"]
    # (in floating point, as the audio of the analysis: mixed down to integers, ffmpeg lowers a track of several
    # channels so that the mix cannot clip, 5.1 about three times)
    try:
        raw = np.frombuffer(subprocess.run(cmd, capture_output=True, timeout=30).stdout, np.float32)
    except (OSError, subprocess.SubprocessError):
        return b""
    k = ch if channels else 1
    raw = raw[: len(raw) // k * k].reshape(-1, k)
    if not len(raw):
        return b""
    n = int(length * speed * SAMPLES_RATE)
    pos = np.arange(n) / (SAMPLES_RATE * speed) * sr  # where each output sample falls in the decoded piece
    y = np.stack([np.interp(pos, np.arange(len(raw)), raw[:, c]) for c in range(k)], axis=1) * 32767
    return np.clip(np.round(y), -32767, 32767).astype(np.int16).tobytes()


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
    """One frame of a video at time t (from its first picture: video.origin), as JPEG (square pixels)."""
    from ..video.origin import video_start

    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{video_start(path) + max(t, 0):.3f}", "-i", str(path), "-frames:v", "1", "-vf",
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
    """Source time that corresponds to reference time t, and whether it is inside a synced segment (outside one,
    the offset of the nearest earlier segment is used)."""
    fps_t, fps_s = float(analysis["reference"]["fps"]), float(analysis["source"]["fps"])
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


def compare_frames(source: str, reference: str, t: float, analysis: str = "") -> dict:
    """'Ver': the reference frame at t and the source frame the analysis pairs with it."""
    import base64

    found = find_analysis(analysis, reference, source, TRACKS.get(str(Path(source)), 0) if source else 0,
                          TRACKS.get(str(Path(reference)), 0) if reference else 0)  # fmt: skip
    out = {"t": t, "reference": None, "source": None, "inside": False}
    d = json.loads(Path(found["path"]).read_text(encoding="utf-8")) if found["ok"] else None
    t_grab = t
    if d:  # the whole frame at t: ffmpeg gives the frames that start at the time asked or later, so half a
        # frame before the start of the frame (asking for a time inside it gave the next one)
        fps_t = float(d["reference"]["fps"])
        n = int(t * fps_t + 1e-6)
        t = n / fps_t
        t_grab = max(0.0, (n - 0.5) / fps_t)
        out["t"] = t
    # a frame that cannot be read (e.g. a time after the end of the video) leaves its box empty, with a short
    # explanation in the window, instead of the ffmpeg error
    try:
        img = _grab_frame(Path(reference), t_grab)
        out["reference"] = "data:image/jpeg;base64," + base64.b64encode(img).decode()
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
