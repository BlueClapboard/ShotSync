"""Program flow: analysis (speed, video, audio), report and outputs (audio, subtitles, MKV, project)."""

from __future__ import annotations

import argparse
import csv
import os
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from . import events, resources, state
from .analysis_store import analysis_path, find_saved, load_analysis, save_analysis
from .audio.mixing import build_audio, quick_global_gain, splice_joins
from .audio.sync import (
    audio_engine,
    clip_to_source_audio,
    one_offset_per_segment,
    picture_A,
    picture_offsets,
    place_unused_audio,
    prefetch_audio,
    refine_offsets,
    segments_from_video,
)
from .cli import build_parser
from .cpuuse import section
from .errors import ShotSyncError
from .i18n import _t
from .log import log, setup_logging
from .output import forced_subs
from .output.audio_export import CODECS, check_encoders, encode_audio
from .output.mkv import create_mkv
from .output.snapshots import snapshots
from .output.subtitles import project_subtitles, sync_subtitles
from .project.fcp7xml import export_project
from .project.media import (
    PROJECT_FORMATS,
    media_base,
    prepare_project_media,
)
from .utils import (
    check_tracks,
    diff_label,
    list_tracks,
    table,
    timecode,
)
from .utils import duration as media_duration
from .video.alignment import _prefetched, confirm_gap, global_alignment
from .video.doubtful import sure_frames, trim_doubtful
from .video.engine import differences, merge_segments, sort_segments, source_used_once, video_engine
from .video.motion import refine_by_motion
from .video.origin import picture_origin, video_start
from .video.reader import (
    active_area,
    compute_signatures,
    fps_of,
    read_video,
)
from .video.rescale import changes_at_cuts, continue_offsets, extend_segments
from .video.segments import different_length_shots, trim_segment_starts
from .video.shots import detect_shots
from .video.timing import FILM_RATES, forced_speed, global_anchors, time_scale
from .video.unmatched import fill_unmatched_shots


def off_frame_edges(segs: list, blank_ranges: list, fps: float) -> int:
    """How many edges of the audio (its clips, and the silences left in the editor) fall between two frames (moved
    by samples in the editor's audio units): a project places its clips on whole frames. A clip that starts with the
    source audio itself (its first frame) is not counted: the project starts it on its first whole frame anyway."""
    edges = {round(g.end, 6) for g in segs} | {round(float(t), 6) for r in blank_ranges for t in r}
    edges |= {round(g.start, 6) for g in segs if g.start - g.A >= 1 / fps}  # (not where the source audio begins)
    return sum(1 for t in edges if abs(t * fps - round(t * fps)) > 0.5 * fps / 48000)

def chosen_subs(text: str | None):
    """--mkv-subs / --srt-subs: which subtitles (ids s<n>, f<n>, t<n>) are wanted. Not given: all of them."""
    if text is None:
        return lambda _id: True
    wanted = {x.strip().lower() for x in text.split(",") if x.strip()}
    return lambda sub_id: sub_id in wanted


def forced_subtitles(args: argparse.Namespace, reference, segs: list, dest, subs: list):
    """The forced subtitles made in the editor (S1, output/forced_subs): of the subtitles it was made from, the
    lines where the reference audio plays, with the changes made there by hand. (file, track info), or None."""
    recipe = state.run.forced_subs
    if not recipe or dest is None:
        return None
    origin = recipe.get("origin") or {}
    what = (_t("reference track {0}").format(origin.get("n")) if origin.get("kind") == "track"
            else Path(str(origin.get("path") or "")).name)  # fmt: skip
    try:
        parsed = forced_subs.read_origin(origin, args.reference)
    except ValueError:
        log.info(_t("  forced subtitles ({0}): picture subtitles cannot be used, skipped").format(what))
        return None
    except (OSError, subprocess.CalledProcessError) as e:
        log.info(_t("  forced subtitles ({0}): they cannot be read ({1}), skipped").format(what, e))
        return None
    fps = reference.fps
    duration = len(reference) / fps
    ranges = forced_subs.reference_ranges([(sg.start, sg.end) for sg in segs], state.run.blank_ranges, duration, 0.5 / fps)
    chosen = forced_subs.choose(parsed["lines"], ranges, recipe.get("rule"), recipe.get("edits"), 1.0 / fps)
    name = forced_subs.file_name(f"{args.reference.stem}.synced", origin, parsed["kind"])
    out = forced_subs.unique(Path(dest) / name, [f for f, _p in subs])
    n = forced_subs.write(chosen, parsed, out)
    info = forced_subs.track_info(origin, n)
    info["title"] = _t("Forced subtitles")
    log.info(_t("  forced subtitles ({0}, {1}): {2} lines where the reference audio plays -> {3}").format(
        what, info["language"], n, out.name))  # fmt: skip
    return out, info


def temp_dir(args: argparse.Namespace) -> Path:
    """Temporary folder next to the output (same drive), deleted automatically at the end; everything temporary
    of the run goes in it. The window is told where it is (event temp_dir): if the run is cancelled (ended at
    once, without cleaning), the window deletes it. Folders left by runs that ended without cleaning (cancelled,
    crashed, the computer turned off) are deleted here, and the files they left half written in the work folder."""
    if state.run.temp_dir is None:
        import atexit
        import os
        import shutil

        from .utils import OWNER, TEMP_PREFIX, clean_parts, clean_temp_dirs
        from .video.reader import work_dir

        base = (args.mkv or args.reference).resolve().parent
        clean_temp_dirs(base, tempfile.gettempdir())
        work = work_dir(args.reference)
        clean_parts(work)
        try:
            state.run.temp_dir = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX, dir=base))
        except OSError:  # a folder that cannot be written (read only): the system temporary folder
            state.run.temp_dir = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
        try:
            (state.run.temp_dir / OWNER).write_text(str(os.getpid()))
        except OSError:
            pass
        atexit.register(shutil.rmtree, state.run.temp_dir, ignore_errors=True)
        events.emit("temp_dir", path=str(state.run.temp_dir), work=str(work), pid=os.getpid())
    return state.run.temp_dir


PHASE_NAMES = {
    "read": "reading the videos",
    "video": "matching the shots",
    "refine": "frame-by-frame alignment",
    "audio": "audio",
    "output": "outputs",
}
_PHASE = {"name": None, "start": None, "begin": None}


class _step:
    """A step of the analysis that has no progress of its own: the interface shows what it is doing (so it does
    not look stuck) and the log how long it took."""

    def __init__(self, label: str):
        self.label = label

    def __enter__(self):
        import time

        self.t0 = time.monotonic()
        events.progress(self.label, 0.0)

    def __exit__(self, *exc):
        import time

        log.info(_t("  time of {0}: {1}").format(self.label, _duration(time.monotonic() - self.t0)))
        return False


def phase(name: str | None) -> None:
    """Start of a phase of the run (None: the end): tells the interface and writes in the log how long the
    previous one took."""
    import time

    from . import cpuuse

    now, cpu = time.monotonic(), cpuuse._counters()
    if _PHASE["begin"] is None:
        _PHASE["begin"] = now
    if _PHASE["name"] is not None:
        c0 = _PHASE.get("cpu")
        load = f"{100 * (cpu[0] - c0[0]) / max(1, cpu[1] - c0[1]):.0f} %" if cpu and c0 else "?"
        log.info(
            _t("  time of {0}: {1}").format(_t(PHASE_NAMES[_PHASE["name"]]), _duration(now - _PHASE["start"]))
            + _t(" (processor: {0} on average)").format(load)
        )
    if name is None:
        if _PHASE["begin"] is not None and _PHASE["name"] is not None:
            log.info(_t("  total time: {0}").format(_duration(now - _PHASE["begin"])))
            parts = cpuuse.report()
            if parts:
                log.info(_t("  processor use by part (the whole computer's average load while it runs):"))
                for part, sec, part_load, n in parts:
                    log.info(_t("    {0}: {1}, processor {2}").format(part, _duration(sec), part_load))
        _PHASE.update(name=None, start=None, begin=None, cpu=None)
        return
    _PHASE.update(name=name, start=now, cpu=cpu)
    events.emit("phase", name=name)


def _duration(seconds: float) -> str:
    m, s = divmod(int(round(seconds)), 60)
    return f"{m} min {s:02d} s" if m else f"{s} s"


def run() -> None:
    """One complete run: analysis (or a saved analysis) and the requested outputs."""
    args = build_parser().parse_args()
    resources.configure(args)  # Performance settings: decoding, GPU, threads, priority
    state.run.reference = Path(args.reference)  # what is computed from the videos is kept in '<reference>.shotsync'
    # no waveform: the audio is not measured; the source audio follows the picture offset
    args.no_audio = not args.waveform_sync
    # the master is built with the highest bit depth any output requests; each output is written with its own
    state.run.bits = max(
        [args.bits] + ([args.bits_mkv] if args.mkv and args.codec_mkv in ("wav", "flac") else [])
    )
    check_encoders(args.codec, args.codec_mkv)
    if args.analog:
        state.run.match_threshold = 0.65
    # Only the requested outputs are saved. With no output option: only the MKV. Whatever is needed to build
    # the MKV (audio, subtitles) is created in a temporary folder that is deleted at the end.
    if not args.analysis_only and not any([args.mkv, args.audio, args.subs, args.subs_output, args.project]):
        args.mkv = Path("__DEFAULT__")
    args.wants_audio = args.audio is not None
    if args.subs_output is not None:
        args.subs = True
    args.wants_subs = args.subs
    check_tracks(args)
    language = args.audio_language or list_tracks(args.source, "a")[args.source_track]["language"]
    # the automatic names carry the source audio track (counted from 1, as the window and the analysis name):
    # two dubbings of the same source synced to the same reference are not named the same
    track = f"a{args.source_track + 1}"
    if args.mkv:
        if args.mkv == Path("__DEFAULT__"):
            args.mkv = args.reference.with_name(f"{args.reference.stem}.synced.{track}.mkv")
        if args.mkv.suffix.lower() != ".mkv":
            args.mkv = args.mkv.with_name(args.mkv.name + ".mkv")
    if args.project is not None:
        text = args.project
        if text == "__DEFAULT__":
            # default: a folder named after the format next to the reference video (created if it does not exist)
            args.project = (
                args.reference.parent / PROJECT_FORMATS[args.project_format][0] / f"{args.reference.stem}.synced.{track}"
            )
        elif Path(text).is_dir() or text.endswith(("/", "\\")):
            # a folder: everything (project, video and audio) inside, named after the reference
            args.project = Path(text) / f"{args.reference.stem}.synced.{track}"
        else:
            args.project = Path(text)
        if args.project.suffix.lower() in (".xml", PROJECT_FORMATS[args.project_format][1]):
            args.project = args.project.with_suffix("")
        args.project.resolve().parent.mkdir(parents=True, exist_ok=True)
    temp_dir(args)  # (made now, before any work: everything temporary of the run goes in it)
    if args.audio == Path("__DEFAULT__"):
        args.audio = args.reference.with_name(
            f"{args.reference.stem}.synced.audio.{track}.{language}" + CODECS[args.codec]["ext"]
        )
    # The requested audio is saved in the --codec format; the WAV master is temporary unless the requested
    # format is WAV or the project needs it.
    args.final_audio = None
    if args.audio is not None:
        if args.codec == "wav" and args.audio.suffix.lower() not in (".wav", ".flac"):
            args.audio = args.audio.with_name(args.audio.name + ".wav")
        if args.codec == "wav" and args.bits != state.run.bits:
            # the master has more bits (the MKV requests them): the separate audio is written afterwards, with
            # its own
            args.final_audio, args.audio = args.audio, None
        elif args.codec != "wav":
            ext = CODECS[args.codec]["ext"]
            args.final_audio = (
                args.audio
                if args.audio.suffix.lower() == ext
                else args.audio.with_name(
                    args.audio.stem + ext
                    if args.audio.suffix.lower()
                    in (".wav", ".flac", ".ac3", ".eac3", ".dts", ".m4a", ".opus", ".mp3")
                    else args.audio.name + ext
                )
            )
            args.audio = None  # the WAV master is decided below
    # The project does not need the built audio (it carries the source and reference audio separately): it is
    # only built if another output requests it (MKV or encoded audio).
    master_needed = args.mkv or args.final_audio is not None
    if args.audio is None and master_needed and not args.analysis_only:
        if args.project is not None:  # the project links to it: it is saved next to it
            args.audio = args.project.with_name(f"{args.reference.stem}.synced.audio.{track}.{language}.wav")
        else:
            args.audio = temp_dir(args) / f"audio.{language}.wav"

    log.info(_t("Reading videos..."))
    from .cuda import gpu

    log.info(
        _t("  performance: hardware decoding {0}, GPU calculations {1}, {2} priority").format(
            _t("automatic") if resources.hw_decode() else _t("off"),
            _t("on (CuPy)") if gpu() is not None else (_t("off") if not resources.gpu_compute() else _t("not available")),
            _t("low") if os.environ.get(resources.PRIORITY) == "low" else _t("normal"),
        )
    )
    fa, fn = fps_of(args.source), fps_of(args.reference)

    def needs_ivtc(f, other):
        is_ntsc = abs(f - 30000 / 1001) < 0.02
        film_rate = any(abs(other - c) < 0.02 for c in FILM_RATES)
        return args.ivtc == "yes" and is_ntsc or (args.ivtc == "auto" and is_ntsc and film_rate)

    ivtc_src, ivtc_ref = needs_ivtc(fa, fn), needs_ivtc(fn, fa)
    for r in (args.source, args.reference):
        if r in state.run.soft_pulldown:
            log.info(
                _t(
                    "  {0}: the metadata says 29.97, but it is 23.976 with flag-based telecine (soft pulldown): using 23.976 without IVTC"
                ).format(r.name)
            )
    for r, iv in ((args.source, ivtc_src), (args.reference, ivtc_ref)):
        if iv:
            log.info(
                _t("  {0}: 29.97 NTSC with telecine -> recovering the film frames (IVTC)").format(r.name)
            )
    if args.analysis is not None:
        if args.analysis == Path("__DEFAULT__"):
            args.analysis = find_saved(args.source, args.reference, args.source_track, args.reference_track) or analysis_path(args)
        (
            source,
            reference,
            speed_factor,
            ratio,
            segments,
            diffs,
            segs,
            audio_speed,
            reference_gain,
            analyse_audio,
        ) = load_analysis(args.analysis, args)
        events.emit(
            "start",
            duration=round(len(reference) / reference.fps, 3),
            saved=True,
            fps=reference.fps,
            source_fps=source.fps,
        )
        events.emit(
            "video",
            final=True,
            segments=events.segments_payload(segments, ratio, reference.fps),
            differences=events.differences_payload(diffs, reference.fps),
        )
        events.emit("audio", final=True, ranges=events.audio_payload(segs))
    else:
        phase("read")
        if events.enabled():  # the interface needs the length to show how far the reading has got
            events.emit("start", duration=round(media_duration(args.reference), 3), saved=False)
        # one video after the other (both at the same time from the same hard disk is much slower); in the same
        # reading, the audio track the audio analysis will use is copied, so the video files are read only once
        copies = {}
        if not args.no_audio:
            copies = {
                "source": (args.source_track, temp_dir(args) / "source_audio.mka"),
                "reference": (args.reference_track, temp_dir(args) / "reference_audio.mka"),
            }
        source = read_video(args.source, ivtc_src, *copies.get("source", (None, None)))
        reference = read_video(args.reference, ivtc_ref, *copies.get("reference", (None, None)))
        events.emit(
            "start",
            duration=round(len(reference) / reference.fps, 3),
            saved=False,
            fps=reference.fps,
            source_fps=source.fps,
        )
        source.ivtc, reference.ivtc = ivtc_src, ivtc_ref
        ra, rn = active_area(source.frames), active_area(reference.frames)
        asp_a = (ra[3] - ra[2]) / (ra[1] - ra[0])
        asp_n = (rn[3] - rn[2]) / (rn[1] - rn[0])
        mode = (
            args.framing
            if args.framing != "auto"
            else ("full" if abs(asp_a / asp_n - 1) < 0.08 else "center")
        )
        log.info(
            _t("  source: {0:.3f} fps, {1} frames, active aspect ratio {2:.2f}").format(
                source.fps, len(source), asp_a
            )
        )
        log.info(
            _t("  reference: {0:.3f} fps, {1} frames, active aspect ratio {2:.2f}").format(
                reference.fps, len(reference), asp_n
            )
        )
        log.info(_t("  comparing in '{0}' mode").format(mode))
        with section(_t("signatures from the frames")):
            compute_signatures(source, ra, mode)
            compute_signatures(reference, rn, mode)

        # STEP 1: speed. The metadata gives the possibilities and the video decides.
        log.info(_t("\nSTEP 1 - SPEED"))
        with section(_t("comparing the signatures (coarse map)")):
            coarse = global_anchors(source, reference)
        if len(coarse) < 5:
            raise ShotSyncError(_t("Not enough matches found. Is it the same video?"))
        if args.speed == "auto":
            speed_factor, how = time_scale(coarse, source.fps, reference.fps)
        else:
            speed_factor, how = forced_speed(args.speed, source.fps, reference.fps)
        state.run.ratio = speed_factor * reference.fps / source.fps  # reference frames per source frame
        ratio = state.run.ratio
        log.info(_t("  source {0:.3f} fps, reference {1:.3f} fps: {2}").format(source.fps, reference.fps, how))
        # a picture that starts after the start of its file (video.origin): the frames count from it, the audio
        # and 'ffmpeg -ss' from the start of the file
        state.run.picture_origin = picture_origin(source.path, reference.path, speed_factor)
        for video, text in ((source, _t("  the source picture starts {0:.3f} s after the start of its file (taken into account)")),
                            (reference, _t("  the reference picture starts {0:.3f} s after the start of its file (taken into account)"))):  # fmt: skip
            if video_start(video.path) > 1e-6:
                log.info(text.format(video_start(video.path)))
        if abs(ratio - 1) < 1e-6:
            log.info(_t("  same frames in both: the video is aligned frame by frame"))
        else:
            log.info(
                _t(
                    "  {0:.5f} reference frames per source frame (duplicated or dropped frames): a 1-frame difference is tolerated"
                ).format(ratio)
            )
        if abs(speed_factor - 1) > 1e-6:
            log.info(
                (
                    _t("  source audio: slowed down to x{0:.6f}, also correcting the pitch")
                    if speed_factor > 1
                    else _t("  source audio: sped up to x{0:.6f}, also correcting the pitch")
                ).format(1 / speed_factor)
                if args.pitch != "keep"
                else (
                    _t("  source audio: slowed down to x{0:.6f}, keeping its pitch")
                    if speed_factor > 1
                    else _t("  source audio: sped up to x{0:.6f}, keeping its pitch")
                ).format(1 / speed_factor)
            )
        else:
            log.info(_t("  the source audio does not need a speed change"))
        if not args.no_audio:  # the audio for the audio analysis is extracted while the picture is analysed
            prefetch_audio(args, speed_factor)

        # STEP 2: video engine.
        log.info(_t("\nSTEP 2 - VIDEO: segments of matching complete shots"))
        phase("video")
        segments = sort_segments(video_engine(source, reference, ratio, args), ratio)
        sure = sure_frames(segments, reference, ratio)  # (the whole shots matched: what this video is sure of)
        segments = source_used_once(segments, source, reference, ratio)
        phase("refine")
        segments = different_length_shots(
            segments,
            source,
            reference,
            ratio,
            detect_shots(source)[0],
            reference.shots,
            getattr(video_engine, "extend_rules", None),
        )
        segments = trim_segment_starts(segments, source, reference, ratio, reference.shots)
        segments = global_alignment(segments, source, reference, ratio)
        with _step(_t("extending the segments")):
            segments = extend_segments(segments, source, reference, ratio)
        with _step(_t("continuing the offsets of the segments")):
            segments = continue_offsets(segments, source, reference, ratio)
        with _step(_t("checking the motion of the picture")):
            segments = refine_by_motion(segments, source, reference, ratio)
        # the later steps place shots and edges by offset: no source frame used twice at the end either (the
        # segments next to the one taken out take its frames where their picture matches)
        before = len(segments)
        segments = source_used_once(segments, source, reference, ratio)
        if len(segments) < before:
            with _step(_t("extending the segments")):
                segments = extend_segments(segments, source, reference, ratio)
            with _step(_t("continuing the offsets of the segments")):
                segments = continue_offsets(segments, source, reference, ratio)
        # the offset changes only at a cut: a change inside a shot goes to one of its cuts (whole shot)
        segments = changes_at_cuts(segments, source, reference, ratio)
        # reference shots left without picture: looked for in the free source (and their offset goes on next to them)
        # a shot that loses its picture when the source frames used twice are resolved (its place was another
        # segment's) is looked for again in the free source that is left, while something changes
        with _step(_t("looking for the picture of the shots without it")):

            def placed(segs):
                return tuple(sorted((t.a0, t.a1, round(float(t.offset_frames), 3)) for t in segs if t.a1 >= t.a0))

            seen = {placed(segments)}
            while True:
                filled = fill_unmatched_shots(segments, source, reference, ratio, sure)
                if placed(filled) == placed(segments):
                    break  # nothing new found
                segments = sort_segments(source_used_once(filled, source, reference, ratio), ratio)
                now = placed(segments)
                if now in seen:
                    break  # the same as after an earlier round: nothing more to find
                seen.add(now)
        # the frames added frame by frame that are doubtful for this video must match in the detail too
        with _step(_t("checking the doubtful frames added frame by frame")):
            segments = trim_doubtful(segments, source, reference, ratio, sure)
        # the last check of the picture: no source frame used twice, not even at the join of two segments
        segments = sort_segments(source_used_once(segments, source, reference, ratio, joins=True), ratio)
        log.info(
            _t("  {0} synced segments, {1} shots matched").format(
                len(segments), sum(t.shots for t in segments)
            )
        )
        refr = [
            r
            for r in state.run.reframed
            if any(t.n(t.a0, ratio) <= r[0] and r[1] <= t.n(t.a1, ratio) for t in segments)
        ]
        if refr:
            log.info(
                _t(
                    "  {0} shots matched by correcting the framing (source zoomed in or shifted relative to the reference) or by comparing only the detail (very dark picture)"
                ).format(len(refr))
            )
        with _step(_t("looking for the differences")):
            diffs = differences(segments, source, reference, ratio)
        with _step(_t("checking the ranges between segments")):
            confirm_gaps(segments, source, reference, ratio)
        events.emit(
            "video",
            final=True,
            segments=events.segments_payload(segments, ratio, reference.fps),
            differences=events.differences_payload(diffs, reference.fps),
        )

        # STEP 3: audio analysis.
        phase("audio")
        analyse_audio = not args.no_audio
        if not args.waveform_sync:
            log.info(
                _t(
                    "\nSTEP 3 - AUDIO: waveform sync disabled; the source audio gets the picture offset of each segment"
                )
            )
        audio_speed = speed_factor
        reference_gain = 1.0
        segs = segments_from_video(segments, reference, not args.no_unverified)
        if analyse_audio:
            try:
                log.info(_t("\nSTEP 3 - AUDIO: checking by waveform against the reference audio"))
                segs, reference_gain, x_src8, audio_speed = audio_engine(segments, reference, args, speed_factor)
            except (subprocess.CalledProcessError, RuntimeError) as e:
                log.info(
                    _t(
                        "  the audio could not be analysed ({0}); continuing with the synced segments only"
                    ).format(e)
                )
                analyse_audio = False
                segs = segments_from_video(segments, reference, not args.no_unverified)
        if not args.no_unverified:
            before = len(segments)
            state.run.edit_gaps.clear()
            segments = merge_segments(segments, ratio, source, reference)
            if len(segments) < before:
                diffs = differences(segments, source, reference, ratio)
                log.info(
                    _t(
                        "\n  {0} synced segments -> {1} after merging those with the same offset on both sides of an unchecked range"
                    ).format(before, len(segments))
                )
        if analyse_audio and state.run.edit_gaps:
            # an edit difference (a clearly different picture between two segments with the same offset) is not
            # an unverified range: its source audio goes. Short (up to --splice-max) the source audio on both
            # sides is spliced at the quietest point (splice_joins); longer, the reference audio plays there
            fps = reference.fps
            gaps = [(n0 / fps, (n1 + 1) / fps) for n0, n1 in state.run.edit_gaps]
            segs = [
                g
                for g in segs
                if not (g.measured == "unverified" and any(g.start >= a - 1e-3 and g.end <= b + 1e-3 for a, b in gaps))
            ]
        if analyse_audio:
            segs = one_offset_per_segment(segs, segments, reference.fps)
            segs = refine_offsets(segs)
            # source audio nothing uses, placed in its gap of the reference if it matches there (in film order)
            ma = state.run.measure_audio
            if ma.get("x_src") is not None and ma.get("x_ref") is not None:
                cuts_t = [p_.start / reference.fps for p_ in getattr(reference, "shots", []) if p_.start > 0]
                segs = place_unused_audio(segs, ma["x_src"], ma["x_ref"], ma.get("sr", 8000), reference.fps, cuts_t)
                segs = refine_offsets(segs)  # (the clips placed there too: every clip with the one measurement)
            segs = splice_joins(segs, args, x_src8, reference.fps)
            # the two syncs of each clip, for the editor (Original / Waveform)
            segs = picture_offsets(segs, segments, reference.fps, audio_speed / speed_factor)
            if state.run.splices:
                n_quiet = sum(1 for e in state.run.splices if e["silence"])
                log.info(
                    _t(
                        "  {0} joins between source ranges moved to the nearest quietest point ({1} in silence)"
                    ).format(len(state.run.splices), n_quiet)
                )
        events.emit(
            "video",
            final=True,
            segments=events.segments_payload(segments, ratio, reference.fps),
            differences=events.differences_payload(diffs, reference.fps),
        )
        events.emit("audio", final=True, ranges=events.audio_payload(segs))
        state.run.loudness = None
        if analyse_audio:  # the overall baseline of the level of the reference audio (export and editor use it)
            from .audio.reference_level import measure_baseline

            try:
                with _step(_t("measuring the loudness of the audio")):
                    state.run.loudness = measure_baseline(segs, args, audio_speed)
            except (subprocess.CalledProcessError, OSError, ValueError) as e:
                log.info(_t("  the loudness of the audio could not be measured ({0})").format(e))
            if state.run.loudness:
                if state.run.loudness.get("source_trim_db"):  # (it clips: lowered as a whole, extraction.source_trim)
                    log.info(_t("  the source audio clips (peak {0:+.1f} dBFS): lowered {1:.1f} dB")
                             .format(state.run.loudness["source_peak_db"], -state.run.loudness["source_trim_db"]))  # fmt: skip
                log.info(_t("  reference audio level: {0:+.1f} dB so that its overall loudness matches the source audio")
                         .format(state.run.loudness["gain_db"]))  # fmt: skip
            state.run.eq = None
            try:  # the overall baseline of its equalization (audio/eq: the same profiles, already read)
                from .audio import eq
                from .audio.reference_level import spectrum_profile

                with _step(_t("measuring the spectrum of the audio")):
                    common = sorted((g.start, g.end, g.A) for g in segs if g.A is not None and g.end > g.start)
                    sp_s = spectrum_profile(args.source, args.source_track, audio_speed, _t("measuring the spectrum of the source audio"))
                    sp_t = spectrum_profile(args.reference, args.reference_track, 1.0, _t("measuring the spectrum of the reference audio"))
                    state.run.eq = eq.baseline(common, sp_s, sp_t)
            except (subprocess.CalledProcessError, OSError, ValueError) as e:
                log.info(_t("  the spectrum of the audio could not be measured ({0})").format(e))
        saved = save_analysis(
            args,
            source,
            reference,
            speed_factor,
            ratio,
            segments,
            diffs,
            segs,
            audio_speed,
            reference_gain,
            analyse_audio,
        )
        if saved:
            log.info(
                _t(
                    "\n  analysis saved to {0} (to generate outputs later without repeating it: --analysis)"
                ).format(saved.name)
            )
    segs = clip_to_source_audio(segs, args, audio_speed)
    state.run.audio_plan, state.run.speed = segs, audio_speed
    events.emit("audio", final=True, ranges=events.audio_payload(segs))
    phase("output")

    # report
    log.info(_t("\nSYNCED SEGMENTS"))
    if abs(speed_factor - 1) > 1e-6:
        log.info(_t(" (source times as they are in its video; the offset with the speed already corrected)"))
    rows, notes = [], []
    for k, t in enumerate(segments, 1):
        n0, n1 = t.n(t.a0, ratio), t.n(t.a1, ratio)
        rows.append(
            [
                k,
                f"{reference.tc(n0)}-{reference.tc(n1 + 1)}",
                f"{source.tc(t.a0)}-{source.tc(t.a1 + 1)}",
                f"{t.offset_frames / reference.fps:+.3f} s",
                t.shots,
                t.a1 - t.a0 + 1,
                f"{t.confidence:.2f}",
            ]
        )
        for f0, f1, kk, where in getattr(t, "different_length", []):
            if kk:
                notes.append(
                    _t(
                        "segment {0}: shot of different length {1}-{2}, the same shot as in the source but with another length; {3} frames of the {4} are left out, at its ends"
                    ).format(k, reference.tc(f0), reference.tc(f1 + 1), kk, _t(where))
                )
            else:
                notes.append(
                    _t(
                        "segment {0}: shot of different length {1}-{2}, the same shot as in the source, whole, with its own offset"
                    ).format(k, reference.tc(f0), reference.tc(f1 + 1))
                )
        for f0, f1 in getattr(t, "interleaved", []):
            notes.append(
                _t(
                    "segment {0}: shot {1}-{2} ({3} frames) does not match; included with the same offset because the next shot matches"
                ).format(k, reference.tc(f0), reference.tc(f1 + 1), f1 - f0 + 1)
            )
        A = next((g.A for g in segs if g.start <= (n0 + n1 + 1) / 2 / reference.fps < g.end), None)
        t.audio_ms = A * 1000 if A is not None else picture_A(t, reference.fps) * 1000
    log.info(
        table(
            ["#", _t("REFERENCE"), _t("SOURCE"), _t("OFFSET"), _t("SHOTS"), _t("FRAMES"), _t("CONF.")],
            rows,
            right_align=(0, 3, 4, 5, 6),
        )
    )
    if notes:
        log.info(_t(" Notes:"))
        for n_ in notes:
            log.info(f"   {n_}")

    if analyse_audio:
        log.info(_t("\nSOURCE AUDIO (one clip per synced segment)"))
        # audio clips: consecutive ranges with the same offset (like the project source audio clips)
        chunks = []
        for g in sorted(segs, key=lambda x: x.start):
            u = chunks[-1] if chunks else None
            if u and abs(g.start - u["end"]) < 1e-6 and abs(g.A - u["A"]) <= 1e-6:
                u["end"] = g.end
                u["parts"].append(g)
            else:
                chunks.append(dict(start=g.start, end=g.end, A=g.A, parts=[g]))

        def reliability(tz):
            v = [(g.end - g.start, g.confidence) for g in tz["parts"] if g.measured == "waveform"]
            return sum(d * c for d, c in v) / sum(d for d, _ in v) if v else None

        def duration(x):
            if x < 0.05:
                return "–"
            return f"{int(x // 60)}:{int(round(x % 60)):02d}" if x >= 60 else f"{x:.1f} s"

        def audio_row(name_, tz):
            f = reliability(tz)
            count = {"waveform": 0.0, "image": 0.0, "unverified": 0.0}
            for g in tz["parts"]:
                key = (
                    "waveform"
                    if g.measured == "waveform"
                    else "unverified" if g.measured == "unverified" else "image"
                )
                count[key] += g.end - g.start
            without = duration(count["unverified"])
            return [
                name_,
                f"{timecode(tz['start'])}-{timecode(tz['end'])}",
                f"{tz['A'] * 1000:+.1f} ms",
                f"{f:.1f}" if f is not None else "–",
                duration(count["waveform"]),
                duration(count["image"]),
                without + (" *" if without != "–" else ""),
            ]

        rows, unverified, used = [], [], set()
        for k, t in enumerate(segments, 1):
            v0, v1 = t.n(t.a0, ratio) / reference.fps, (t.n(t.a1, ratio) + 1) / reference.fps
            overlap = [(min(v1, tz["end"]) - max(v0, tz["start"]), i_) for i_, tz in enumerate(chunks)]
            dur, i_ = max(overlap, default=(0, None))
            if i_ is None or dur <= 0:
                rows.append([k, _t("no source audio"), "–", "–", "–", "–", "–"])
                continue
            used.add(i_)
            rows.append(audio_row(k, chunks[i_]))
            z = [g for g in chunks[i_]["parts"] if g.measured == "unverified"]
            if z:
                unverified.append(
                    _t("segment {0}: {1}").format(
                        k, ", ".join(f"{timecode(g.start)} ({g.end - g.start:.1f} s)" for g in z)
                    )
                )
        for i_, tz in enumerate(chunks):
            if i_ not in used:  # source audio outside the synced segments
                rows.append(audio_row(_t("audio only"), tz))
                z = [g for g in tz["parts"] if g.measured == "unverified"]
                if z:
                    unverified.append(
                        _t("audio only {0}: {1}").format(
                            timecode(tz["start"]),
                            ", ".join(f"{timecode(g.start)} ({g.end - g.start:.1f} s)" for g in z),
                        )
                    )
        log.info(
            table(
                [
                    "#",
                    _t("AUDIO IN REFERENCE"),
                    _t("OFFSET"),
                    _t("REL."),
                    _t("WAVEFORM"),
                    _t("PICTURE ONLY"),
                    _t("UNCHECKED"),
                ],
                rows,
                right_align=(0, 2, 3, 4, 5, 6),
            )
        )
        if unverified:
            log.info(_t(" * Unchecked ranges (worth listening to):"))
            for z in unverified:
                log.info(f"   {z}")
        splices = [e_ for e_ in state.run.splices if abs(e_["D"]) >= 0.001]
        if splices:
            log.info(_t("\nSOURCE AUDIO JOINS (offset changes)"))
            log.info(
                table(
                    [_t("IN REFERENCE"), _t("ADJUSTMENT"), _t("LEVEL"), _t("SILENCE?")],
                    [
                        [
                            timecode(e_["t"]),
                            (_t("repeats {0:.0f} ms") if e_["D"] > 0 else _t("skips {0:.0f} ms")).format(
                                abs(e_["D"]) * 1000
                            ),
                            f"{e_['level']:.0f} dB",
                            _t("yes") if e_["silence"] else _t("NO: listening check recommended"),
                        ]
                        for e_ in splices
                    ],
                    right_align=(2,),
                )
            )
        gaps, pos = [], 0.0
        for sg in segs:
            if sg.start - pos > 0.05:
                gaps.append((pos, sg.start))
            pos = max(pos, sg.end)
        end_ref = len(reference) / reference.fps
        if end_ref - pos > 0.05:
            gaps.append((pos, end_ref))
        what = _t("are left silent") if args.silent_gaps else _t("use the reference audio")
        log.info(_t("\nUNMATCHED ({0}) · total {1:.1f} s").format(what, sum(b - a for a, b in gaps)))
        if gaps:
            log.info(
                table(
                    [_t("FROM"), _t("TO"), _t("DURATION")],
                    [[timecode(a), timecode(b), f"{b - a:.2f} s"] for a, b in gaps],
                    right_align=(2,),
                )
            )

    if args.analog:
        small = [d for d in diffs if d["frames_src"] <= 2 and d["frames_ref"] <= 2]
        diffs = [d for d in diffs if not (d["frames_src"] <= 2 and d["frames_ref"] <= 2)]
        if small:
            log.info(
                _t("\nCAPTURE SKIPS: {0} skips of 1-2 frames (frames dropped or duplicated when").format(
                    len(small)
                )
            )
            log.info(
                _t(
                    "  capturing the analogue source). They are not edit cuts: the audio ignores them if it is continuous."
                )
            )
    log.info(_t("\nDIFFERENCES BETWEEN VERSIONS"))
    if not diffs:
        log.info(_t(" None: the edit is identical."))
    else:
        rows = []
        for k, d in enumerate(diffs, 1):
            dest = (
                _t("{0} · {1} fr ({2:.3f} s)").format(
                    reference.tc(d["n0"]), d["frames_ref"], d["frames_ref"] / reference.fps
                )
                if d["frames_ref"] > 0
                else _t("{0} (between 2 frames)").format(reference.tc(d["n0"]))
            )
            orig = (
                _t("{0} · {1} fr ({2:.3f} s)").format(
                    source.tc(d["a0"]), d["frames_src"], d["frames_src"] / source.fps
                )
                if d["frames_src"] > 0
                else "–"
            )
            rows.append([k, diff_label(d["kind"], short=True), dest, orig])
        log.info(table(["#", _t("KIND"), _t("REFERENCE"), _t("SOURCE")], rows, right_align=(0,)))

    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(
                [
                    "kind",
                    "source_frame_start",
                    "source_frame_end",
                    "reference_frame_start",
                    "reference_frame_end",
                    "reference_tc_start",
                    "video_offset_frames",
                    "audio_offset_ms",
                    "shots",
                    "confidence",
                ]
            )
            rows = []
            for t in segments:
                n0, n1 = t.n(t.a0, ratio), t.n(t.a1, ratio)
                rows.append(
                    (
                        n0,
                        [
                            _t("COMMON SEGMENT"),
                            t.a0,
                            t.a1,
                            n0,
                            n1,
                            reference.tc(n0),
                            round(t.offset_frames),
                            f"{t.audio_ms:.1f}",
                            t.shots,
                            f"{t.confidence:.2f}",
                        ],
                    )
                )
            for d in diffs:
                rows.append(
                    (
                        d["n0"] - 0.5,
                        [
                            diff_label(d["kind"]),
                            d["a0"] if d["frames_src"] > 0 else "",
                            d["a1"] if d["frames_src"] > 0 else "",
                            d["n0"],
                            d["n1"] if d["frames_ref"] > 0 else "",
                            reference.tc(d["n0"]),
                            "",
                            "",
                            "",
                            "",
                        ],
                    )
                )
            for _, row in sorted(rows, key=lambda x: x[0]):
                w.writerow(row)
        log.info(_t("\nReport saved to {0}").format(args.csv))
    if args.snapshots and diffs:
        log.info(_t("Generating snapshots..."))
        snapshots(args.snapshots, diffs, source, reference)
        log.info(_t("Snapshots saved to {0}/").format(args.snapshots))
    if args.audio:
        if not analyse_audio:
            log.warning(
                _t("\nWARNING: the audio is built with the video offset, without waveform refinement.")
            )
        log.info(_t("\nBuilding audio..."))
        covered_seconds, reference_gaps_report = build_audio(
            segs, reference, args, audio_speed, reference_gain, args.audio
        )
        what = "silence" if args.silent_gaps else _t("the reference audio")
        is_temp = state.run.temp_dir is not None and state.run.temp_dir in args.audio.resolve().parents
        log.info(
            _t("Audio built{0} ({1:.1f} s of unmatched ranges covered with {2}).").format(
                " (temporal)" if is_temp else " en " + str(args.audio), covered_seconds, what
            )
        )
    if not args.audio:
        reference_gaps_report = []
    subs = []
    if args.sub or args.reference_sub or args.mkv or args.project is not None:
        args.subs = True  # the MKV and the project carry the synced subtitles
    if args.subs:
        log.info(_t("\nSyncing subtitles..."))
        # the separate files (--subs-output, or --subs alone) and the MKV each take the subtitles chosen for
        # them (--srt-subs, --mkv-subs; all of them if not given); the project takes all of them
        srt_folder = None
        if args.subs_output is not None:
            srt_folder = (
                args.reference.resolve().parent if args.subs_output == "__DEFAULT__" else Path(args.subs_output)
            )
            srt_folder.mkdir(parents=True, exist_ok=True)
        elif args.wants_subs:
            srt_folder = (args.mkv or args.final_audio or args.audio or args.reference).resolve().parent
        in_srt, in_mkv = chosen_subs(args.srt_subs), chosen_subs(args.mkv_subs)

        def folder_of(sub_id: str):
            if srt_folder is not None and in_srt(sub_id):
                return srt_folder
            if (args.mkv and in_mkv(sub_id)) or args.project is not None:
                return temp_dir(args)
            return None

        subs = sync_subtitles(
            segments,
            source,
            reference,
            srt_folder or temp_dir(args),
            f"{args.reference.stem}.synced",
            internal=not args.external_subs_only,
            external=args.sub,
            already_synced=args.reference_sub,
            folder_of=folder_of,
        )
        forced = forced_subtitles(args, reference, segs, folder_of(forced_subs.SUB_ID), subs)
        if forced:
            subs.append(forced)
        if not subs:
            chosen = args.srt_subs is not None or args.mkv_subs is not None
            log.info(_t("  no subtitles were chosen") if chosen else _t("  there are no subtitles to sync"))
    if args.project is not None:
        log.info(
            _t("\nCreating the project ({0})...").format(PROJECT_FORMATS[args.project_format][2])
            + (_t(" (without generating the media)") if args.project_no_media else "")
        )
        try:
            media = prepare_project_media(args.project, source, reference, args, audio_speed, speed_factor)
        except RuntimeError as e:
            media = None
            log.info(_t("  ERROR: {0}\n  The project is not created.").format(e))
        if media:
            for k, txt in (
                ("reference_video", _t("reference video")),
                ("source_video", _t("source video")),
                (
                    "source_audio",
                    _t("source audio, with speed and pitch corrected")
                    if args.pitch != "keep"
                    else _t("source audio, with the speed corrected and its pitch kept"),
                ),
                ("reference_audio", _t("reference audio")),
            ):
                missing = args.project_no_media and not Path(media[k]).exists()
                log.info(
                    f"  {media[k].name}  ({txt})"
                    + (
                        _t(
                            "  <- NOT in the folder: the project links it anyway; generate it or the editor will ask for it"
                        )
                        if missing
                        else ""
                    )
                )
            g_project = reference_gain
            if state.run.reference_gain_db is None and state.run.loudness:  # (measured in the analysis)
                state.run.reference_gain_db = float(state.run.loudness["gain_db"])
            total_seconds = len(reference) / reference.fps
            has_unmatched = sum(g.end - g.start for g in segs) < total_seconds - 0.05
            if state.run.reference_gain_db is None and has_unmatched and not args.silent_gaps and analyse_audio:
                # no built audio: the overall level of the reference audio (the only one the project carries) is
                # measured on ranges spread over the film, without preparing the whole audio
                g = quick_global_gain(segs, args, audio_speed)
                if g is not None:
                    state.run.reference_gain_db = float(np.clip(g, -30, 30))
                    log.info(
                        _t(
                            "  reference audio level in the unmatched ranges: {0:+.1f} dB (so that its overall loudness matches the source audio)"
                        ).format(state.run.reference_gain_db)
                    )
            if getattr(args, "project_effects", False) and state.run.mix_plan is None:
                # the effects of the final audio (its levels, fades and crossfades), worked out as for building it
                log.info(_t("  working out the audio effects for the project..."))
                build_audio(segs, reference, args, audio_speed, reference_gain, None)
            off = off_frame_edges(segs, state.run.blank_ranges, reference.fps)
            if off:
                log.warning(
                    _t(
                        "  WARNING: {0} audio edges fall between frames: the project places them on the nearest frame (the exported audio keeps them exact)"
                    ).format(off)
                )
            try:
                xml = export_project(
                    args.project,
                    segs,
                    diffs,
                    segments,
                    source,
                    reference,
                    args,
                    media,
                    args.audio,
                    g_project,
                    reference_gaps_report,
                    speed_factor,
                )
            except RuntimeError as e:
                raise ShotSyncError(_t("  ERROR: {0}\n  The project is not created.").format(e))
            log.info(
                _t("  {0}  (import it into the video editing application: {1})").format(
                    xml.name, PROJECT_FORMATS[args.project_format][2]
                )
            )
            for sub in project_subtitles(media_base(args.project, args.source, args.project_format), subs):
                log.info(
                    _t("  {0}  (synced subtitles: import them and drag them onto the sequence)").format(
                        sub.name
                    )
                )
    # Encoding: the file requested with --audio and the MKV audio
    mkv_audio = args.audio
    if args.final_audio is not None:
        log.info(_t("\nEncoding the audio..."))
        encode_audio(args.audio, args.codec, args.bitrate, args.bits, args, args.final_audio, args.flac_level)
        log.info(_t("  synced audio: {0}").format(args.final_audio))
    if args.mkv:
        codec_mkv, bitrate_mkv, bits_mkv = args.codec_mkv, args.bitrate_mkv, args.bits_mkv
        lossless = codec_mkv in ("wav", "flac")
        if codec_mkv == "wav" and bits_mkv == state.run.bits:
            mkv_audio = args.audio  # the master itself
        elif (
            args.final_audio is not None
            and codec_mkv == args.codec
            and (bits_mkv == args.bits if lossless else bitrate_mkv == args.bitrate)
            and (codec_mkv != "flac" or args.flac_level_mkv == args.flac_level)
        ):
            mkv_audio = args.final_audio  # already done the same way for the separate audio
        else:
            log.info(_t("\nPreparing the audio for the MKV..."))
            mkv_audio = encode_audio(
                args.audio,
                codec_mkv,
                bitrate_mkv,
                bits_mkv,
                args,
                temp_dir(args) / ("mkv_audio" + CODECS[codec_mkv]["ext"]),
                args.flac_level_mkv,
            )
    if args.mkv:
        log.info(_t("\nCreating the final MKV..."))
        create_mkv(args.mkv, reference, mkv_audio, args, [s for s in subs if chosen_subs(args.mkv_subs)(s[1]["id"])])
        log.info(_t("Final MKV: {0}").format(args.mkv))
    if state.run.temp_dir is not None:
        log.info(_t("Deleting temporary files..."))


def confirm_gaps(segments: list, source, reference, ratio: float) -> None:
    """Gaps between two segments with the same offset that the picture confirms (black in both versions, or
    matching): they are not flagged as unverified (state.run.confirmed_gaps)."""
    state.run.confirmed_gaps = {}
    pairs = list(zip(segments, segments[1:]))
    for k, (left, right) in enumerate(pairs):
        events.progress(_t("checking the ranges between segments"), k / max(len(pairs), 1))
        if abs(left.offset_frames - right.offset_frames) >= 0.5:  # not the same offset
            continue
        n0, n1 = left.n(left.a1, ratio) + 1, right.n(right.a0, ratio)
        if n1 <= n0:
            continue
        how = _prefetched(
            confirm_gap, reference, source, n0, n1 - 1, (left.offset_frames, right.offset_frames), ratio
        )
        if how:
            state.run.confirmed_gaps[(n0, n1)] = how
    if state.run.confirmed_gaps:
        values = list(state.run.confirmed_gaps.values())
        log.info(
            _t(
                "  {0} ranges between segments with the same offset checked by the picture ({1} black in both versions, {2} matching picture)"
            ).format(len(values), values.count("black"), values.count("picture"))
        )


def main() -> int:
    """Command-line entry point. Returns the exit code."""
    from . import missing_tools

    setup_logging()
    lost = missing_tools()  # (the portable version: only its own tools, never those of the system)
    if lost:
        log.error(_t("ShotSync's own tools are missing in its folder 'tools': {0}. Install ShotSync again.")
                  .format(", ".join(lost)))
        return 1
    try:
        run()
        phase(None)
    except ShotSyncError as e:
        log.error(str(e))
        phase(None)  # the times and processor use up to here
        return 1
    return 0
