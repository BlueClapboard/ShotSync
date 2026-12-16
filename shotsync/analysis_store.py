"""Saving and loading the analysis ('<target>.analysis.json')."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from . import state
from .audio.sync import AudioSegment
from .errors import ShotSyncError
from .i18n import _t
from .log import log
from .video.reader import Video
from .video.segments import Segment

ANALYSIS_VERSION = 2  # 2: new video (complete shots) and audio (waveform) engines
# options that change the result of the analysis (if they change, the analysis has to be repeated)
ANALYSIS_OPTIONS = (
    "source_track",
    "target_track",
    "framing",
    "speed",
    "ivtc",
    "analog",
    "no_audio",
    "splice_max",
    "splice_search",
    "no_unverified",
    "correct_drift",
)


def analysis_path(args: argparse.Namespace) -> Path:
    """'<target>.analysis.json' next to the target video."""
    return args.target.with_name(args.target.stem + ".analysis.json")


def _to_json(x):
    """JSON conversion for numpy numbers."""
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (np.floating,)):
        return float(x)
    if isinstance(x, (np.bool_,)):
        return bool(x)
    if isinstance(x, Path):
        return str(x)
    raise TypeError(type(x))


def _fingerprint(path: Path) -> dict:
    """Name, size and path of a video, to check later that it is the same file."""
    st = Path(path).stat()
    return dict(path=str(Path(path).resolve()), name=Path(path).name, size=st.st_size)


def save_analysis(
    args: argparse.Namespace,
    source: Video,
    target: Video,
    speed_factor: float,
    ratio: float,
    segments: list,
    diffs: list,
    segs: list,
    audio_speed: float,
    target_gain: float,
    analyse_audio: bool,
) -> Path:
    """Saves the analysis next to the target video, to generate outputs later without analysing again. Returns the path, or None if it could not be saved."""
    json_path = analysis_path(args)
    try:  # the markers put in the editor stay when the films are analysed again
        markers = json.loads(Path(json_path).read_text(encoding="utf-8")).get("markers", [])
    except (OSError, ValueError, AttributeError):
        markers = []
    data = dict(
        format="shotsync.analysis",
        version=ANALYSIS_VERSION,
        source=dict(_fingerprint(source.path), fps=source.fps, frames=len(source), ivtc=bool(source.ivtc)),
        target=dict(_fingerprint(target.path), fps=target.fps, frames=len(target), ivtc=bool(target.ivtc)),
        options={k: getattr(args, k) for k in ANALYSIS_OPTIONS},
        speed=speed_factor,
        audio_speed=audio_speed,
        ratio=ratio,
        target_gain=target_gain,
        audio_analysed=bool(analyse_audio),
        segments=[
            dict(
                a0=t.a0,
                a1=t.a1,
                offset_frames=t.offset_frames,
                shots=t.shots,
                confidence=t.confidence,
                source_start=t.a0 / source.fps,
                source_end=(t.a1 + 1) / source.fps,
                target_start=t.n(t.a0, ratio) / target.fps,
                target_end=(t.n(t.a1, ratio) + 1) / target.fps,
                frames=t.a1 - t.a0 + 1,
                offset_seconds=t.offset_frames / target.fps,
                non_matching_shots=[list(x) for x in getattr(t, "interleaved", [])],
                different_length_shots=[list(x) for x in getattr(t, "different_length", [])],
            )
            for t in segments
        ],
        audio=[
            dict(
                start=g.start,
                end=g.end,
                A=g.A,
                measured=g.measured,
                method=g.method,
                confidence=g.confidence,
                visual=g.visual,
                source_start=(g.start - g.A) / audio_speed,
                source_end=(g.end - g.A) / audio_speed,
            )
            for g in segs
        ],
        differences=diffs,
        splices=list(state.run.splices),
        markers=markers,
    )
    try:
        json_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=1, default=_to_json), encoding="utf-8"
        )
    except (OSError, TypeError, ValueError) as e:
        log.info(_t("\n(the analysis could not be saved: {0})").format(e))
        return None
    return json_path


def load_analysis(path: Path, args: argparse.Namespace):
    """What a previous analysis left, as it is: segments, differences, audio clips with their delay, speeds
    and volume. The videos do not need to be read (only their frame counts)."""
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ShotSyncError(_t("Cannot read the analysis {0}: {1}").format(path, e))
    if d.get("format") != "shotsync.analysis":
        raise ShotSyncError(_t("{0} is not an analysis saved by ShotSync").format(path))
    if int(d.get("version", 1)) < ANALYSIS_VERSION:
        raise ShotSyncError(
            _t(
                "{0} was made with the previous synchronisation system: it has to be analysed again (turn off 'Use a saved analysis')"
            ).format(Path(path).name)
        )
    log.info(_t("\nSAVED ANALYSIS: {0} (not analysed again)").format(Path(path).name))
    for which, r in (("source", args.source), ("target", args.target)):
        h = d[which]
        try:
            size = Path(r).stat().st_size
        except OSError:
            raise ShotSyncError(_t("Video not found: {0}").format(r))
        if size != h["size"]:
            log.warning(
                _t(
                    "  WARNING: the {0} video ({1}) is not the one that was analysed ({2}): the result may not match"
                ).format(which, Path(r).name, h["name"])
            )
    different = [
        k for k in ANALYSIS_OPTIONS if k in d.get("options", {}) and d["options"][k] != getattr(args, k)
    ]
    if different:
        log.warning(
            _t(
                "  WARNING: these options differ from the ones used for the analysis and are not applied (analyse again for them to count): "
            )
            + ", ".join("--" + k.replace("_", "-") for k in different)
        )
    source = Video(
        args.source, float(d["source"]["fps"]), np.zeros((int(d["source"]["frames"]), 1, 1), np.uint8)
    )
    target = Video(
        args.target, float(d["target"]["fps"]), np.zeros((int(d["target"]["frames"]), 1, 1), np.uint8)
    )
    source.ivtc, target.ivtc = bool(d["source"]["ivtc"]), bool(d["target"]["ivtc"])
    ratio = float(d["ratio"])
    state.run.ratio = ratio
    segments = []
    for x in d["segments"]:
        t = Segment(
            int(x["a0"]),
            int(x["a1"]),
            float(x["offset_frames"]),
            shots=int(x.get("shots", 0)),
            confidence=float(x.get("confidence", 0)),
        )
        t.interleaved = [tuple(v) for v in x.get("non_matching_shots", [])]
        t.different_length = [tuple(v) for v in x.get("different_length_shots", [])]
        segments.append(t)
    segs = []
    for x in d["audio"]:
        segs.append(
            AudioSegment(
                float(x["start"]),
                float(x["end"]),
                float(x["A"]),
                measured=x.get("measured"),
                method=x.get("method", ""),
                confidence=float(x.get("confidence", 0)),
                visual=bool(x.get("visual")),
                gain_db=float(x.get("gain_db") or 0.0),
                fade_in=None if x.get("fade_in") is None else float(x["fade_in"]),
                fade_out=None if x.get("fade_out") is None else float(x["fade_out"]),
            )
        )
    state.run.splices[:] = d.get("splices", [])
    state.run.markers[:] = d.get("markers", [])
    state.run.gap_gains[:] = d.get("gap_gains", [])
    log.info(
        _t("  source {0:.3f} fps, target {1:.3f} fps; {2} video segments, {3} audio clips").format(
            source.fps, target.fps, len(segments), len(segs)
        )
    )
    return (
        source,
        target,
        float(d["speed"]),
        ratio,
        segments,
        d["differences"],
        segs,
        float(d["audio_speed"]),
        float(d["target_gain"]),
        bool(d["audio_analysed"]),
    )
