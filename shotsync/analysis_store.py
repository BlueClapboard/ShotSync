"""Saving and loading the analysis ('analysis.<source id>.json' in the '<reference>.shotsync' folder, next to the
reference video).

The name identifies the pair of videos: the same reference can be analysed against several sources, each with its
own analysis. The id comes from the name and size of the source video (moving the films to another folder does
not change it)."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from . import state
from .audio.sync import AudioSegment
from .errors import ShotSyncError
from .i18n import _t
from .log import log
from .utils import write_text_whole
from .video.reader import Video
from .video.segments import Segment

ANALYSIS_VERSION = 3  # 2: new video (complete shots) and audio (waveform) engines; 3: "target" renamed "reference"
# options that change the result of the analysis (if they change, the analysis has to be repeated)
ANALYSIS_OPTIONS = (
    "source_track",
    "reference_track",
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


def source_id(source: Path) -> str:
    """8 characters that identify the source video: from its name and size."""
    source = Path(source)
    size = source.stat().st_size if source.is_file() else 0
    return hashlib.sha1(f"{source.name}|{size}".encode("utf-8")).hexdigest()[:8]


def tracks_tag(source_track=0, reference_track=0) -> str:
    """The audio tracks of an analysis in its name: 'a<source>-<reference>', counted from 1 as the window shows them
    (several analyses of the same videos with different audio tracks, e.g. two dubbings)."""
    return f"a{int(source_track or 0) + 1}-{int(reference_track or 0) + 1}"


def analysis_path(args: argparse.Namespace) -> Path:
    """Where the analysis of this pair of videos and audio tracks is saved: 'analysis.<source id>.<tracks>.json' in
    the reference's work folder ('<reference>.shotsync', see video.reader.work_dir)."""
    from .video.reader import work_dir

    tag = tracks_tag(getattr(args, "source_track", 0), getattr(args, "reference_track", 0))
    return work_dir(Path(args.reference)) / f"analysis.{source_id(args.source)}.{tag}.json"


def find_saved(source: Path, reference: Path, source_track=0, reference_track=0) -> Path | None:
    """The saved analysis of this pair of videos and audio tracks, or None:
    - the one with this pair's name, in the reference's work folder (or next to the reference, where it was
      saved before there was a work folder);
    - else one of this reference whose source has the same size (the source video was renamed);
    - else the old single one of the reference ('<reference>.analysis.json'), only if it was made with this source
      (same name and size).
    One from before the tracks were in the name ('analysis.<source id>.json') counts when the tracks it was made
    with (kept inside) are these."""
    from .video.reader import work_dir

    source, reference = Path(source), Path(reference)
    if not source.is_file():
        return None
    st, tt = int(source_track or 0), int(reference_track or 0)
    sid, tag = source_id(source), tracks_tag(st, tt)
    folder = work_dir(reference)

    def saved(p: Path) -> dict:
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError, AttributeError):
            return {}

    def same_tracks(d: dict) -> bool:
        o = d.get("options", {}) if isinstance(d, dict) else {}
        return int(o.get("source_track") or 0) == st and int(o.get("reference_track") or 0) == tt

    for p in (folder / f"analysis.{sid}.{tag}.json", reference.with_name(f"{reference.stem}.analysis.{sid}.{tag}.json")):
        if p.is_file():
            return p
    for p in (folder / f"analysis.{sid}.json", reference.with_name(f"{reference.stem}.analysis.{sid}.json")):
        if p.is_file() and same_tracks(saved(p)):
            return p
    size = source.stat().st_size
    others = sorted(folder.glob("analysis.*.json")) + sorted(
        reference.parent.glob(f"{glob_escape(reference.stem)}.analysis.*.json")
    )
    for p in others:
        if p.name.endswith(".original.json"):
            continue
        d = saved(p)
        if d.get("source", {}).get("size") == size and same_tracks(d):
            return p
    old = reference.with_name(reference.stem + ".analysis.json")
    if old.is_file():
        d = saved(old)
        s = d.get("source", {})
        if s.get("size") == size and s.get("name") == source.name and same_tracks(d):
            return old
    return None


def glob_escape(text: str) -> str:
    """A file name as a literal inside a glob pattern ([ ] * ? are taken as they are)."""
    return "".join(f"[{c}]" if c in "[]*?" else c for c in text)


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
    reference: Video,
    speed_factor: float,
    ratio: float,
    segments: list,
    diffs: list,
    segs: list,
    audio_speed: float,
    reference_gain: float,
    analyse_audio: bool,
) -> Path:
    """Saves the analysis in the reference's work folder, to generate outputs later without analysing again. Returns the path, or None if it could not be saved."""
    json_path = analysis_path(args)
    try:  # the markers put in the editor stay when the films are analysed again
        previous = find_saved(args.source, args.reference, args.source_track, args.reference_track)
        old = json.loads(Path(previous).read_text(encoding="utf-8")) if previous else {}
        markers, ref_markers = old.get("markers", []), old.get("ref_markers", [])  # (V1, A2: the reference's own)
    except (OSError, ValueError, AttributeError):
        markers, ref_markers = [], []
    data = dict(
        format="shotsync.analysis",
        version=ANALYSIS_VERSION,
        source=dict(_fingerprint(source.path), fps=source.fps, frames=len(source), ivtc=bool(source.ivtc)),
        reference=dict(_fingerprint(reference.path), fps=reference.fps, frames=len(reference), ivtc=bool(reference.ivtc)),
        options={k: getattr(args, k) for k in ANALYSIS_OPTIONS},
        speed=speed_factor,
        audio_speed=audio_speed,
        ratio=ratio,
        reference_gain=reference_gain,
        loudness=state.run.loudness,
        eq=state.run.eq,
        source_polarity=state.run.source_polarity,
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
                reference_start=t.n(t.a0, ratio) / reference.fps,
                reference_end=(t.n(t.a1, ratio) + 1) / reference.fps,
                frames=t.a1 - t.a0 + 1,
                offset_seconds=t.offset_frames / reference.fps,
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
                # the two syncs the editor chooses from (Original / Waveform: audio/sync.picture_offsets)
                **({"A_picture": g.A_picture} if g.A_picture is not None else {}),
                **({"A_wave": g.A_wave} if g.A_wave is not None else {}),
                **({"inherited": g.inherited} if g.inherited else {}),
            )
            for g in segs
        ],
        differences=diffs,
        splices=list(state.run.splices),
        audio_found=list(state.run.audio_found),
        markers=markers,
        **({"ref_markers": ref_markers} if ref_markers else {}),
        # the noise level of the film's audio: the editor measures the clips with it, as the analysis did
        **({"audio_noise": float(state.run.measure_audio["noise"])} if state.run.measure_audio.get("noise") else {}),
    )
    try:
        json_path.parent.mkdir(exist_ok=True)
        write_text_whole(json_path, json.dumps(data, ensure_ascii=False, indent=1, default=_to_json))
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
    for which, r in (("source", args.source), ("reference", args.reference)):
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
    reference = Video(
        args.reference, float(d["reference"]["fps"]), np.zeros((int(d["reference"]["frames"]), 1, 1), np.uint8)
    )
    source.ivtc, reference.ivtc = bool(d["source"]["ivtc"]), bool(d["reference"]["ivtc"])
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
                xfade_in=None if x.get("xfade_in") is None else float(x["xfade_in"]),
                xfade_out=None if x.get("xfade_out") is None else float(x["xfade_out"]),
                xfade_in_shift=None if x.get("xfade_in_shift") is None else float(x["xfade_in_shift"]),
                xfade_out_shift=None if x.get("xfade_out_shift") is None else float(x["xfade_out_shift"]),
                **{k: str(x[k]) for k in ("fade_in_curve", "fade_out_curve", "xfade_in_curve", "xfade_out_curve") if x.get(k)},
                **{k: float(x[k]) for k in ("A_picture", "A_wave") if x.get(k) is not None},
                **({"inherited": str(x["inherited"])} if x.get("inherited") else {}),
            )
        )
    state.run.splices[:] = d.get("splices", [])
    state.run.audio_found[:] = d.get("audio_found", [])
    state.run.markers[:] = d.get("markers", [])
    # the markers of the clips, at their time in the reference (picture: at a source frame; audio: s = t - A)
    fps_t, ratio = float(d["reference"]["fps"]), float(d.get("ratio", 1.0))
    state.run.clip_markers[:] = [
        {"kind": "video", "t": (ratio * float(m["a"]) + float(x["offset_frames"])) / fps_t, "text": m.get("text", "")}
        for x in d.get("segments", []) for m in x.get("markers", [])
    ] + [
        {"kind": "audio", "t": float(m["s"]) + float(x["A"]), "text": m.get("text", "")}
        for x in d.get("audio", []) for m in x.get("markers", [])
    ]  # fmt: skip
    state.run.gap_gains[:] = d.get("gap_gains", [])
    state.run.loudness = d.get("loudness") or None
    state.run.eq = d.get("eq") or None
    state.run.source_polarity = d.get("source_polarity")
    state.run.gap_eq[:] = d.get("gap_eq", [])
    state.run.gap_offsets[:] = d.get("gap_offsets", [])  # (reference audio clips moved: audio/refpieces)
    state.run.ref_cuts[:] = [float(c) for c in d.get("ref_cuts", [])]
    state.run.blank_ranges[:] = [[float(a), float(b)] for a, b in d.get("blank_ranges", [])]
    state.run.forced_subs = d.get("forced_subs") or None  # (the S1 track of the editor: output/forced_subs)
    log.info(
        _t("  source {0:.3f} fps, reference {1:.3f} fps; {2} video segments, {3} audio clips").format(
            source.fps, reference.fps, len(segments), len(segs)
        )
    )
    return (
        source,
        reference,
        float(d["speed"]),
        ratio,
        segments,
        d["differences"],
        segs,
        float(d["audio_speed"]),
        float(d["reference_gain"]),
        bool(d["audio_analysed"]),
    )
