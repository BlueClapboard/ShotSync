"""Final MKV with mkvmerge: the reference plus the synced audio and subtitles."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path

from ..errors import ShotSyncError
from ..i18n import _t
from ..log import log
from ..utils import list_tracks, progress_bar
from ..video.reader import Video


def find_mkvmerge():
    """mkvmerge: the one carried by the program (its 'tools' folder is put first in the PATH, see
    shotsync/__init__.py), the one in the PATH or the one in the usual install location. The portable version
    takes only its own (never one of the system: another version could behave differently)."""
    import shutil

    from .. import own_python, tool_folders

    if own_python():
        where = os.pathsep.join(tool_folders())
        return (shutil.which("mkvmerge", path=where) if where else None) or None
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


REFERENCE_KINDS = {"video": "v", "audio": "a", "subtitles": "s"}  # mkvmerge type -> letter of the track id


def parse_tracks(text) -> list:
    """--mkv-tracks: the tracks of the MKV in order, [{id, on, name, lang, default, forced}] (only id is
    required). ids: tv<n>, ta<n>, ts<n> = video/audio/subtitle track n of the reference (counted by kind); sync =
    the synced audio; s<n>, f<n>, t<n> = the synced subtitles (as --mkv-subs)."""
    if not text:
        return []
    try:
        items = json.loads(text)
    except ValueError as e:
        raise ShotSyncError(_t("--mkv-tracks is not valid JSON: {0}").format(e))
    if not isinstance(items, list) or not all(isinstance(x, dict) and x.get("id") for x in items):
        raise ShotSyncError(_t("--mkv-tracks must be a list of tracks, each with its id"))
    return items


def _flags(spec: dict, n: int, name=None, language=None, default=None, forced=None) -> list:
    """mkvmerge options of track n of one input: what the layout says, otherwise the values given (None:
    leave the input's own)."""
    name = spec.get("name", name)
    language = spec.get("lang", language)
    default = spec.get("default", default)
    forced = spec.get("forced", forced)
    out = []
    if language:
        out += ["--language", f"{n}:{language}"]
    if name is not None:
        out += ["--track-name", f"{n}:{name}"]
    if forced is not None:
        out += ["--forced-display-flag", f"{n}:{'yes' if forced else 'no'}"]
    if default is not None:
        out += ["--default-track-flag", f"{n}:{'yes' if default else 'no'}"]
    return out


def mkv_command(mkvmerge, out: Path, reference_path, reference_tracks: list, audio, pa: dict, subs, layout: list) -> list:
    """The mkvmerge command. By default: reference video, synced audio, synced subtitles, reference audio, reference
    subtitles, the rest of the reference (its chapters, fonts and tags always stay). The layout (--mkv-tracks)
    changes the order, leaves tracks out and sets their name, language and flags; a track it does not name
    keeps its default place and values."""
    spec = {x["id"]: x for x in layout}
    count, tid = {}, {}  # reference tracks: their id in the layout -> mkvmerge track id
    for t in reference_tracks:
        k = REFERENCE_KINDS.get(t.get("type"))
        if k:
            tid[t["id"]] = f"t{k}{count.get(k, 0)}"
            count[k] = count.get(k, 0) + 1
    kept = {t["id"] for t in reference_tracks if spec.get(tid.get(t["id"]), {}).get("on", True)}

    cmd = [mkvmerge, "-o", str(out)]
    # 1) The reference: the tracks left out, and the flags of the ones kept (its audio stops being default).
    for kind, option in (("video", "--video-tracks"), ("audio", "--audio-tracks"), ("subtitles", "--subtitle-tracks")):
        ids = [t["id"] for t in reference_tracks if t.get("type") == kind]
        if ids and any(i not in kept for i in ids):
            keep = [str(i) for i in ids if i in kept]
            cmd += [option, ",".join(keep)] if keep else ["--no-" + ("subtitles" if kind == "subtitles" else kind)]
    for t in reference_tracks:
        if t["id"] in kept and t["id"] in tid:
            cmd += _flags(spec.get(tid[t["id"]], {}), t["id"], default=False if t.get("type") == "audio" else None)
    cmd.append(str(reference_path))
    # 2) The synchronised audio (default track unless the layout says otherwise).
    cmd += _flags(spec.get("sync", {}), 0, pa["title"] or "Synced source", pa["language"], True)
    cmd.append(str(audio))
    # 3) The synchronised subtitles (the text ones written as UTF-8; an .idx brings its .sub).
    subs = [(f, p) for f, p in subs if spec.get(p.get("id"), {}).get("on", True)]
    for f, p in subs:
        if Path(f).suffix.lower() not in (".sup", ".idx"):  # (picture subtitles have no text)
            cmd += ["--sub-charset", "0:UTF-8"]
        cmd += _flags(spec.get(p.get("id"), {}), 0, p["title"] or None, p["language"], p["default"], p["forced"])
        cmd.append(str(f))
    # 4) Track order. File 0 = reference, 1 = audio, 2.. = subtitles.
    place = {tid[t["id"]]: f"0:{t['id']}" for t in reference_tracks if t["id"] in kept and t["id"] in tid}
    place["sync"] = "1:0"
    for k, (_f, p) in enumerate(subs):
        place[p.get("id") or f"sub{k}"] = f"{k + 2}:0"
    default = [i for i in place if i.startswith("tv")] + ["sync"] + [p.get("id") or f"sub{k}" for k, (_f, p) in enumerate(subs)]
    default += [i for i in place if i.startswith("ta")] + [i for i in place if i.startswith("ts")]
    chosen = [x["id"] for x in layout if x["id"] in place]
    order = [place[i] for i in chosen] + [place[i] for i in default if i not in chosen]
    order += [f"0:{t['id']}" for t in reference_tracks if t["id"] not in tid]  # (other kinds: always at the end)
    return cmd + ["--track-order", ",".join(order)]


def create_mkv(out: Path, reference: Video, audio: Path, args: argparse.Namespace, subs) -> None:
    """Final MKV with mkvmerge: everything from the reference (video, audio, subtitles, chapters, fonts, tags)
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
        subprocess.run([mkvmerge, "-J", str(reference.path)], capture_output=True, text=True, check=True).stdout
    )
    pa = dict(list_tracks(args.source, "a")[args.source_track])
    if args.audio_language:
        pa["language"] = args.audio_language

    layout = parse_tracks(getattr(args, "mkv_tracks", None))
    cmd = mkv_command(mkvmerge, out, reference.path, info.get("tracks", []), audio, pa, subs, layout)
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
