"""Shared helpers: timecodes, tables, progress, ffmpeg/ffprobe calls, track listing and difference labels."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

from . import events
from .errors import ShotSyncError
from .i18n import _t
from .log import log, progress

ANALYSIS_WIDTH = 64  # width each frame is reduced to for the analysis
ANCHOR_THRESHOLD = 0.90  # minimum similarity for an anchor of the global search
CUT_THRESHOLD = 0.35  # change between consecutive frames to count as a shot cut
OUTPUT_SR = 48000  # sample rate of all exported audio


def table(header, rows, right_align=()):
    """Text table with aligned columns (each as wide as its longest value); right_align: columns aligned to
    the right (numbers)."""
    rows = [[str(c) for c in f] for f in rows]
    an = [max([len(header[i])] + [len(f[i]) for f in rows]) for i in range(len(header))]

    def line(cs):
        return (
            " "
            + " │ ".join(
                (c.rjust(an[i]) if i in right_align else c.ljust(an[i])) for i, c in enumerate(cs)
            ).rstrip()
        )

    return "\n".join([line(header), "─" + "─┼─".join("─" * a for a in an) + "─"] + [line(f) for f in rows])


def timecode(seg: float) -> str:
    """HH:MM:SS.mmm from seconds."""
    sign = "-" if seg < 0 else ""
    h, rest = divmod(abs(seg), 3600)
    m, s = divmod(rest, 60)
    return f"{sign}{int(h):02d}:{int(m):02d}:{s:06.3f}"


def ffprobe(path: Path, inputs: str, stream: str = "v:0") -> dict:
    """ffprobe fields of a stream (or of the format) as a dict."""
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            stream,
            "-show_entries",
            inputs,
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    streams = json.loads(out.stdout).get("streams", [])
    if not streams:
        raise RuntimeError(_t("{0}: track {1} does not exist").format(path, stream))
    return streams[0]


_DURATIONS = {}


def duration(path: Path) -> float:
    """Duration of a media file in seconds (cached)."""
    path = str(path)
    if path not in _DURATIONS:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
            capture_output=True,
            text=True,
        )
        try:
            _DURATIONS[path] = float(out.stdout.strip())
        except ValueError:
            _DURATIONS[path] = 0.0
    return _DURATIONS[path]


def progress_bar(label: str, done: float, total: float, begin_t: float = None) -> None:
    """Writes on the same line: label, percentage and estimated time left."""
    import time

    pct = 100.0 * done / total if total else 0.0
    pct = min(100.0, max(0.0, pct))
    rest = ""
    if begin_t and done > 0 and pct < 100:
        remains = (time.time() - begin_t) / done * (total - done)
        rest = _t(", ~{0} min {1:02d} s left").format(int(remains // 60), int(remains % 60))
    progress(f"\r  {label}: {pct:5.1f} %{rest}        ")
    events.progress(label, pct / 100)


def ffmpeg_with_progress(cmd: list, label: str, out_dur: float, capture: bool = False, report=None):
    """Runs ffmpeg showing the percentage (reads its -progress output). Returns the output if capture is
    set. report: instead of showing it, given to that function (0-1), e.g. for work in the background."""
    import threading
    import time

    cmd = [cmd[0], "-progress", "pipe:2", "-nostats"] + cmd[1:]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    errors, begin_t = [], time.time()
    drawn = [False]

    def read_state() -> None:
        for line in iter(proc.stderr.readline, b""):
            text_line = line.decode("utf-8", "replace").strip()
            if text_line.startswith("out_time_us=") or text_line.startswith("out_time_ms="):
                try:
                    if report is not None:
                        report(min(1.0, int(text_line.split("=")[1]) / 1e6 / max(out_dur, 1e-6)))
                    else:
                        progress_bar(label, int(text_line.split("=")[1]) / 1e6, out_dur, begin_t)
                        drawn[0] = True
                except ValueError:
                    pass
            elif text_line and not re.match(
                r"^[a-z0-9_]+=", text_line
            ):  # everything that is not a progress line
                errors.append(text_line)

    thread = threading.Thread(target=read_state, daemon=True)
    thread.start()
    data = proc.stdout.read() if capture else None
    proc.wait()
    thread.join()
    if proc.returncode != 0:
        if drawn[0]:
            log.info("")
        if proc.returncode in (-13, 4294967283):  # EACCES: the output file is in use
            raise RuntimeError(
                _t(
                    "cannot write {0}: it is open in another program (a video editor?). Close it and try again"
                ).format(Path(cmd[-1]).name)
            )
        if errors:  # the reason given by ffmpeg, so that it shows in the log
            log.info(_t("  ffmpeg says: ") + " | ".join(errors[-5:]))
        raise subprocess.CalledProcessError(proc.returncode, cmd, stderr="\n".join(errors))
    if report is None:
        progress_bar(label, 1, 1)
        log.info("")
    return data


def fraction(text: str) -> float:
    """Value of a fraction such as '24000/1001' (0 if the denominator is 0)."""
    num, _, den = text.partition("/")
    return float(num) / float(den) if den and float(den) else 0.0


def list_tracks(path: Path, kind: str):
    """Tracks of one kind ('a' or 's') with their language, title and forced/default flags."""
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            kind,
            "-show_entries",
            "stream=index,codec_name:stream_tags=language,title:stream_disposition=forced,default",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    res = []
    for k, st in enumerate(json.loads(out.stdout).get("streams", [])):
        tags = {c.lower(): v for c, v in st.get("tags", {}).items()}
        disp = st.get("disposition", {})
        res.append(
            dict(
                n=k,
                codec=st.get("codec_name", ""),
                language=tags.get("language", "und"),
                title=tags.get("title", ""),
                forced=bool(disp.get("forced")),
                default=bool(disp.get("default")),
            )
        )
    return res


def check_tracks(args: argparse.Namespace) -> None:
    """Before starting: check that the requested audio tracks exist (otherwise ffmpeg fails much later, in
    the middle of the analysis or the export, with an unclear error)."""
    errors = []
    for path, n, option, what in (
        (args.source, args.source_track, "--source-track", _t("(source audio)")),
        (args.reference, args.reference_track, "--reference-track", _t("(reference audio)")),
    ):
        if n is None:
            continue
        items_list = list_tracks(path, "a")
        if not 0 <= n < len(items_list):
            exists = ", ".join(
                f"{p['n']} ({p['language']}{', ' + p['codec'] if p['codec'] else ''}"
                f"{', ' + p['title'] if p['title'] else ''})"
                for p in items_list
            ) or _t("none")
            errors.append(
                _t("  {0} {1}: track {2} does not exist in {3}. Audio tracks available: {4}").format(
                    option, n, what, Path(path).name, exists
                )
            )
    if errors:
        raise ShotSyncError(_t("Wrong audio track (tracks are numbered from 0):\n") + "\n".join(errors))


def _fps_text(fps: float) -> str:
    """Frame rate as a short text (23.976, 25...)."""
    for n, d in ((24000, 1001), (30000, 1001), (60000, 1001)):
        if abs(fps - n / d) < 0.01:
            return f"{n}/{d}"
    return f"{fps:.6f}".rstrip("0").rstrip(".")


# Kinds of difference between the two versions (stored as codes in the saved analysis).
DIFF_KINDS = {
    "missing_from_source": ("MATERIAL MISSING FROM THE SOURCE", "missing from source"),
    "extra_in_source": ("EXTRA MATERIAL IN THE SOURCE", "extra in source"),
    "repeated_in_source": (
        "EXTRA MATERIAL IN THE SOURCE (repeated frames)",
        "extra in source (repeated frames)",
    ),
    "replaced": ("REPLACED MATERIAL", "replaced"),
    "black_longer": ("BLACK OF DIFFERENT LENGTH (longer in the reference)", "black longer in reference"),
    "black_shorter": ("BLACK OF DIFFERENT LENGTH (shorter in the reference)", "black shorter in reference"),
}


def diff_label(kind: str, short: bool = False) -> str:
    """Text shown for a difference kind, in the interface language."""
    labels = DIFF_KINDS.get(kind)
    return _t(labels[1] if short else labels[0]) if labels else kind


# --- files written so that a cut (cancel, crash) never leaves half of one under its real name ----------------

def cache_errors() -> tuple:
    """What reading a kept file can raise when it is incomplete or damaged: it is then made again."""
    import zipfile

    return (OSError, KeyError, ValueError, EOFError, zipfile.BadZipFile)


def part_path(path: Path) -> Path:
    """Where a file is written before it gets its name: next to it, marked with this process (clean_parts)."""
    path = Path(path)
    return path.with_name(f"{path.name}.part{__import__('os').getpid()}{path.suffix}")


def save_npz(path: Path, **arrays) -> None:
    """np.savez, written whole under another name and then renamed."""
    import os

    import numpy as np

    tmp = part_path(path)
    try:
        np.savez(tmp, **arrays)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def write_text_whole(path: Path, text: str, encoding: str = "utf-8") -> None:
    """Path.write_text, written whole under another name and then renamed."""
    import os

    tmp = part_path(path)
    try:
        tmp.write_text(text, encoding=encoding)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def pid_alive(pid: int) -> bool:
    """Whether a process with that id is running (on Windows and elsewhere)."""
    import os

    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


_PART = re.compile(r"\.part(\d+)(\.[^.]+)?$")


def clean_parts(folder: Path, pid: int | None = None) -> None:
    """Deletes the files half written (part_path) in a folder: those of process pid, or of any process that is
    no longer running."""
    try:
        items = list(Path(folder).iterdir())
    except OSError:
        return
    for f in items:
        m = _PART.search(f.name)
        if not m or not f.is_file():
            continue
        owner = int(m.group(1))
        if (pid is not None and owner == pid) or (pid is None and not pid_alive(owner)):
            f.unlink(missing_ok=True)


TEMP_PREFIX = ".shotsync_tmp_"
OWNER = "owner.pid"


def clean_temp_dirs(*bases) -> None:
    """Deletes the temporary folders of runs that ended without cleaning them (cancelled, crashed, the computer
    turned off): those whose program is no longer running (an older one without its owner: after a day)."""
    import shutil
    import time

    for base in bases:
        try:
            items = list(Path(base).glob(TEMP_PREFIX + "*"))
        except OSError:
            continue
        for d in items:
            if not d.is_dir():
                continue
            try:
                owner = int((d / OWNER).read_text().strip())
                orphan = not pid_alive(owner)
            except (OSError, ValueError):
                try:
                    orphan = time.time() - d.stat().st_mtime > 86400
                except OSError:
                    orphan = False
            if orphan:
                shutil.rmtree(d, ignore_errors=True)
