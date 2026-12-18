"""Final MKV with mkvmerge: the target plus the synced audio and subtitles."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

from ..errors import ShotSyncError
from ..i18n import _t
from ..log import log
from ..utils import list_tracks, progress_bar
from ..video.reader import Video


def find_mkvmerge():
    """mkvmerge: the one carried by the program (its 'tools' folder is put first in the PATH, see
    shotsync/__init__.py), the one in the PATH or the one in the usual install location."""
    import shutil

    candidates = [
        shutil.which("mkvmerge"),
        r"C:\Program Files\MKVToolNix\mkvmerge.exe",
        r"C:\Program Files (x86)\MKVToolNix\mkvmerge.exe",
        "/Applications/MKVToolNix.app/Contents/MacOS/mkvmerge",
    ]
    for c in candidates:
        if c and Path(c).exists():
            return str(c)
    return None


def create_mkv(out: Path, target: Video, audio: Path, args: argparse.Namespace, subs) -> None:
    """Final MKV with mkvmerge: everything from the target (video, audio, subtitles, chapters, fonts, tags)
    + the synchronised audio + the synchronised subtitles, with language, title and forced flag copied
    from the source."""
    mkvmerge = find_mkvmerge()
    if not mkvmerge:
        raise ShotSyncError(
            _t(
                'mkvmerge not found. Install MKVToolNix (https://mkvtoolnix.download). The synchronised audio and subtitles have already been saved.'
            )
        )
    info = json.loads(
        subprocess.run([mkvmerge, "-J", str(target.path)], capture_output=True, text=True, check=True).stdout
    )
    pa = dict(list_tracks(args.source, "a")[args.source_track])
    if args.audio_language:
        pa["language"] = args.audio_language

    cmd = [mkvmerge, "-o", str(out)]
    # 1) The whole target; its audio tracks stop being default (the source audio will be).
    for t in info.get("tracks", []):
        if t.get("type") == "audio":
            cmd += ["--default-track-flag", f"{t['id']}:no"]
    cmd.append(str(target.path))
    # 2) The synchronised audio.
    cmd += [
        "--language",
        f"0:{pa['language']}",
        "--track-name",
        f"0:{pa['title'] or 'Synced source'}",
        "--default-track-flag",
        "0:yes",
        str(audio),
    ]
    # 3) The synchronised subtitles (the text ones written as UTF-8; an .idx brings its .sub).
    for f, p in subs:
        if Path(f).suffix.lower() not in (".sup", ".idx"):  # (picture subtitles have no text)
            cmd += ["--sub-charset", "0:UTF-8"]
        cmd += ["--language", f"0:{p['language']}"]
        if p["title"]:
            cmd += ["--track-name", f"0:{p['title']}"]
        cmd += [
            "--forced-display-flag",
            f"0:{'yes' if p['forced'] else 'no'}",
            "--default-track-flag",
            f"0:{'yes' if p['default'] else 'no'}",
            str(f),
        ]
    # 4) Track order: target video, synchronised audio (from the source), target audio, synchronised subtitles
    # (from the source or added manually), target subtitles. File 0 = target, 1 = audio, 2.. = subtitles.
    target_tracks = info.get("tracks", [])
    order = [f"0:{t['id']}" for t in target_tracks if t.get("type") == "video"]
    order.append("1:0")
    order += [f"0:{t['id']}" for t in target_tracks if t.get("type") == "audio"]
    order += [f"{k + 2}:0" for k in range(len(subs))]
    order += [f"0:{t['id']}" for t in target_tracks if t.get("type") == "subtitles"]
    order += [f"0:{t['id']}" for t in target_tracks if t.get("type") not in ("video", "audio", "subtitles")]
    cmd += ["--track-order", ",".join(order)]
    log.info("  " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
    # --gui-mode: mkvmerge reports progress with lines like "#GUI#progress 45%"
    import time

    proc = subprocess.Popen(cmd + ["--gui-mode"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    warnings, errors, begin_t = [], [], time.time()
    for line in iter(proc.stdout.readline, b""):
        text_line = line.decode("utf-8", "replace").strip()
        if text_line.startswith("#GUI#progress"):
            try:
                progress_bar("mkvmerge", float(text_line.split()[-1].rstrip("%")), 100, begin_t)
            except ValueError:
                pass
        elif text_line.startswith("#GUI#warning"):
            warnings.append(text_line.replace("#GUI#warning", "").strip())
        elif text_line.startswith("#GUI#error"):
            errors.append(text_line.replace("#GUI#error", "").strip())
    proc.wait()
    # mkvmerge: 0 = ok, 1 = ok with warnings, 2 = error
    if proc.returncode in (0, 1):
        progress_bar("mkvmerge", 1, 1)
    log.info("")
    if warnings:
        log.info(_t("  mkvmerge finished with warnings:\n    ") + "\n    ".join(warnings))
    if proc.returncode not in (0, 1):
        raise ShotSyncError(_t("mkvmerge failed:\n") + "\n".join(errors))
