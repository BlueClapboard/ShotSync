"""Video decoding with ffmpeg, frame signatures and active picture area."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .. import state
from ..cpuuse import section
from ..i18n import _t
from ..log import log, progress
from ..utils import (
    ANALYSIS_WIDTH,
    CUT_THRESHOLD,
    _fps_text,
    cache_errors,
    duration,
    ffprobe,
    fraction,
    progress_bar,
    save_npz,
    timecode,
)
from .hwdec import hw, native
from .origin import video_start


@dataclass
class Video:
    """A decoded video: reduced greyscale frames, signatures and detected cuts."""

    path: Path
    fps: float
    frames: np.ndarray  # (N, height, width) uint8, greyscale, reduced
    signatures: np.ndarray = None  # (N, D) float32, normalised
    valid: np.ndarray = None  # False on flat frames (black, white...)
    detail: np.ndarray = None  # how much picture each frame has (1: the limit of valid; flat < 1)
    cuts: np.ndarray = None  # indices of the frames that start a new shot

    def __len__(self):
        """Number of frames."""
        return len(self.frames)

    def tc(self, frame: int) -> str:
        """Timecode of a frame."""
        return timecode(frame / self.fps)

    def sim(self, i: int, other: "Video", j: int) -> float:
        """Similarity between my frame i and frame j of the other video (-1 if it does not exist)."""
        if not (0 <= i < len(self) and 0 <= j < len(other)):
            return -1.0
        if not self.valid[i] or not other.valid[j]:
            # Two flat frames (e.g. black) count as equal; a single one does not.
            return 1.0 if (not self.valid[i] and not other.valid[j]) else 0.0
        return float(self.signatures[i] @ other.signatures[j])


def _actual_frame_rate(path: Path) -> float:
    """Counts the frames actually encoded (packets) in three 20 s chunks."""
    dur = duration(path)
    counts = []
    for frac in (0.15, 0.5, 0.8):
        t0 = dur * frac
        out = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-read_intervals",
                f"{t0:.3f}%+25",
                "-show_entries",
                "packet=pts_time",
                "-of",
                "csv=p=0",
                str(path),
            ],
            capture_output=True,
            text=True,
        ).stdout
        pts = [float(x.strip().strip(",")) for x in out.split() if x.strip().strip(",") not in ("", "N/A")]
        inside = [p for p in pts if t0 + 2 <= p < t0 + 22]  # exactly 20 s
        if len(inside) > 100:
            counts.append(len(inside) / 20)
    return float(np.median(counts)) if counts else 0.0


def fps_of(path: Path) -> float:
    """Frame rate from the metadata. Exception: NTSC MPEG-2 video with "soft" telecine (by flags), which
    some programs label as 29.97 although the MPEG-2 stream carries 23.976 frames per second and only
    tells the player to repeat fields. ffmpeg decodes it at 23.976 and no IVTC is needed (decimate would
    remove good frames)."""
    info = ffprobe(path, "stream=avg_frame_rate,r_frame_rate")
    meta = fraction(info.get("avg_frame_rate", "0/0")) or fraction(info.get("r_frame_rate", "0/0"))
    if abs(meta - 30000 / 1001) < 0.02 or abs(meta - 30) < 0.02:
        if path in state.run.soft_pulldown:
            return 24000 / 1001
        actuals = _actual_frame_rate(path)
        if abs(actuals - 24000 / 1001) < 0.3:
            state.run.soft_pulldown.add(path)
            return 24000 / 1001
    return meta


def work_dir(reference: Path) -> Path:
    """'<reference>.shotsync': the folder next to the reference video where the program keeps what it computes from
    the two videos (signatures, audio for measuring...) and the analyses. The outputs are not kept there."""
    reference = Path(reference)
    return reference.with_name(reference.stem + ".shotsync")


def _cache_name(path: Path, reference: Path) -> str:
    """Name of a video's file in the work folder: its file name (a source with the same file name as the
    reference, in another folder, gets 'source.' in front)."""
    if path.name == reference.name and path.resolve() != reference.resolve():
        return "source." + path.name
    return path.name


def cache_file(path: Path, suffix: str, reference: Path | None = None) -> Path:
    """File to read what was computed from a video in an earlier analysis: in the reference's work folder
    (reference: by default the reference video of this run), or else the old place next to the video, if there is
    one there. Without a reference: next to the video. Writing always goes to the work folder: see cache_write."""
    path = Path(path)
    old = path.with_name(path.name + suffix)
    reference = Path(reference) if reference else state.run.reference
    if reference is None:
        return old
    new = work_dir(reference) / (_cache_name(path, reference) + suffix)
    return old if not new.exists() and old.exists() else new


def track_suffix(suffix: str, track) -> str:
    """The name of what is computed from one audio track of a video: '.a<track><suffix>', counted from 1 as the
    window shows them (e.g. '.a2.measure_audio.npz' for the second track)."""
    return f".a{int(track or 0) + 1}{suffix}"


def cache_file_track(path: Path, suffix: str, track, reference: Path | None = None) -> Path:
    """Like cache_file, for what is computed from one audio track: its own file or, if there is none, the one
    from before the track was in the name (it keeps inside the track it was made from: the reader checks it)."""
    new = cache_file(path, track_suffix(suffix, track), reference)
    if new.exists():
        return new
    old = cache_file(path, suffix, reference)
    if old.exists() and suffix.endswith(".npz"):  # (it says which track it is from: only if it is this one)
        try:
            import numpy as np

            with np.load(old) as d:
                if "track" in d.files and int(d["track"]) != int(track or 0):
                    return new
        except (OSError, ValueError):
            return new
    return old if old.exists() else new


def cache_write(path: Path, suffix: str, reference: Path | None = None) -> Path:
    """File to keep what was computed from a video, in the reference's work folder (created if needed)."""
    path = Path(path)
    reference = Path(reference) if reference else state.run.reference
    if reference is None:
        return path.with_name(path.name + suffix)
    folder = work_dir(reference)
    folder.mkdir(exist_ok=True)
    return folder / (_cache_name(path, reference) + suffix)


def read_video(
    path: Path, ivtc: bool = False, audio_track: int | None = None, audio_copy: Path | None = None
) -> Video:
    """Decodes the whole video to greyscale at a reduced size, keeping the real aspect ratio. With ivtc=True
    (29.97 NTSC with telecine) it first recovers the original film frames (23.976) with fieldmatch +
    decimate, so they can be compared one to one.

    audio_track/audio_copy: in the same reading of the file, that audio track is also copied as it is
    (without decoding it) to audio_copy, so the audio analysis does not have to read the whole video file
    again (a Blu-ray of 30 GB on a hard disk: several minutes). It is registered in state.run.audio_copies
    only if the reading went through in one go."""
    cache = cache_file(path, ".signatures.ivtc.npz" if ivtc else ".signatures.npz")
    data = None
    if cache.exists() and cache.stat().st_mtime > path.stat().st_mtime:
        progress(_t("  {0}: reading cache...").format(path.name))
        try:  # (damaged or incomplete: read again)
            with np.load(cache) as d:
                data = {"fps": d["fps"], "frames": d["frames"]}
        except cache_errors():
            data = None
    if data is not None:
        fps_cached, cached_frames = float(data["fps"]), data["frames"]
        expected_frames = duration(path) * fps_cached
        if (
            ivtc
            or path in state.run.soft_pulldown
            or abs(len(cached_frames) - expected_frames) <= max(12, 0.0005 * expected_frames)
        ):
            log.info(_t(" done"))
            return Video(path, fps_cached, cached_frames)
        log.info(
            _t(
                " has {0} frames and the video lasts {1:.0f}: it was made by counting encoded frames, not time; reading again"
            ).format(len(cached_frames), expected_frames)
        )

    fps = fps_of(path)
    # iw*sar corrects the non-square pixels of anamorphic SD video. The corrected width is rounded to an even
    # number: with a non-standard pixel aspect ratio (e.g. 816:817 in some 1920x816 H.264 files) iw*sar gives
    # an odd width (1917), which some ffmpeg versions do not scale correctly in 4:2:0. It is converted to
    # greyscale first (the only thing used), so there is no chroma to scale.
    vfilter = f"format=gray,scale='trunc(iw*sar/2)*2':ih,scale={ANALYSIS_WIDTH}:-2:flags=area"
    if ivtc:
        vfilter = "fieldmatch,yadif=deint=interlaced,decimate," + vfilter
        fps = 24000 / 1001
    vfilter = native(path) + vfilter  # the card's frames in the video's own pixel format (video.hwdec)
    # Timestamps 1, 2, 3... s: rawvideo does not use them, but this way ffmpeg does not complain about
    # repeated timestamps (happens with MPEG-2 flag-based telecine).
    vfilter += ",setpts=N/TB"
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        *hw(),  # decoded on the graphics card if it can (video.hwdec)
        "-i",
        str(path),
        "-map",
        "0:v:0",
        "-an",
        "-sn",
        "-vf",
        vfilter,
        "-fps_mode",
        "passthrough",
        "-f",
        "rawvideo",
        "-",
    ]
    k = cmd.index("0:v:0") + 1
    first = subprocess.run(cmd[:k] + ["-frames:v", "1"] + cmd[k:], capture_output=True, check=True)
    height = len(first.stdout) // ANALYSIS_WIDTH
    size = height * ANALYSIS_WIDTH

    copy = None
    if audio_track is not None and audio_copy is not None:
        copy = [
            "-map",
            f"0:a:{audio_track}",
            "-c:a",
            "copy",
            "-vn",
            "-sn",
            "-f",
            "matroska",
            "-y",
            str(audio_copy),
        ]
    with section(_t("decoding the videos (signatures)")):
        frames = _decode_with_resume(path, cmd, size, height, fps, copy)
    if copy and _decode_with_resume.copied:
        state.run.audio_copies[(str(path), audio_track)] = audio_copy
    expected_frames = duration(path) * fps
    if (
        not ivtc
        and path not in state.run.soft_pulldown
        and abs(len(frames) - expected_frames) > max(12, 0.0005 * expected_frames)
    ):
        # The decoded frames do not fill the video duration: an XviD/DivX file with "packed B-frames" has
        # empty frames (N-VOP) that the decoder skips, and everything after them would end up early
        # compared with what an editor shows (more than 100 frames at the end of a feature). It is read
        # again with one frame every 1/fps s.
        log.info(
            _t(
                "  {0}: {1} frames decoded for a duration of {2:.0f} (empty or skipped frames): reading again following the video timestamps"
            ).format(path.name, len(frames), expected_frames)
        )
        i = cmd.index("-vf") + 1
        cmd[i] = f"fps={_fps_text(fps)}," + cmd[i]
        with section(_t("decoding the videos (signatures)")):
            frames = _decode_with_resume(path, cmd, size, height, fps)
    try:
        log.info(_t("  saving cache of {0}...").format(path.name))
        save_npz(cache_write(path, ".signatures.ivtc.npz" if ivtc else ".signatures.npz"), fps=fps, frames=frames)
    except OSError:
        pass
    return Video(path, fps, frames)


class FfmpegCrashed(RuntimeError):
    """ffmpeg stopped unexpectedly while decoding."""

    def __init__(self, text: str, detail, read_count) -> None:
        """Message, details and number of frames read before the crash."""
        super().__init__(text)
        self.detail = detail
        self.read_count = read_count


RESUME_OVERLAP = 24  # frames read again when resuming, to align the join


def _decode_with_resume(path: Path, cmd: list, size: int, height: int, fps: float, copy: list | None = None):
    """Decodes the whole video. If ffmpeg crashes halfway (a Windows exception such as 0xC0000005, which
    does not depend on the file: each time at a different point), it does not start over: it resumes from
    where it stopped (-ss slightly earlier) and the join is aligned by comparing the repeated frames. If
    it crashes again without progressing, it continues on a single thread.

    copy: a second output for ffmpeg (the audio track copied as it is, see read_video), only in the first
    attempt: if it has to resume, that copy is incomplete and is not used (_decode_with_resume.copied).
    """
    _decode_with_resume.copied = False
    read_count = np.zeros((0, height, ANALYSIS_WIDTH), np.uint8)
    expected_frames = max(1, int(duration(path) * fps))
    single_thread = False
    no_progress = 0
    for attempt in range(12):
        pos = len(read_count)
        c = list(cmd)
        if single_thread:
            for opt in ("-threads", "-filter_threads"):  # the thread limit of video.hwdec, replaced by 1
                while opt in c[: c.index("-i")]:
                    k = c.index(opt)
                    del c[k : k + 2]
            i = c.index("-i") + 2  # after "-i path" (the graphics card options, video.hwdec, come before it)
            c = c[:3] + ["-threads", "1"] + c[3:i] + ["-threads", "1", "-filter_threads", "1"] + c[i:]
        begin = max(0, pos - RESUME_OVERLAP)
        if begin > 0:
            c = c[:3] + ["-ss", f"{video_start(path) + begin / fps:.6f}"] + c[3:]  # (video.origin)
        with_copy = bool(copy) and attempt == 0
        if with_copy:
            c = c + copy
        try:
            chunk = _decode(path, c, size, height, fps, expected_frames, already=begin)
            broken = None
            _decode_with_resume.copied = with_copy and _decode.clean
        except FfmpegCrashed as e:
            chunk, broken = e.read_count, e
        if begin > 0 and len(chunk):
            chunk = _join_reads(read_count, chunk, begin)
        read_count = np.concatenate([read_count, chunk]) if len(chunk) else read_count
        if broken is None:
            return read_count
        progress = len(read_count) - pos
        log.info(f"  {broken.detail}")
        no_progress = no_progress + 1 if progress < fps else 0
        if no_progress >= 2 and single_thread:
            break
        if no_progress >= 1 and not single_thread:
            single_thread = True
            log.info(_t("  continuing from there, decoding on a single thread..."))
        else:
            log.info(_t("  continuing from frame {0} (without starting over)...").format(len(read_count)))
    raise RuntimeError(
        _t(
            "ffmpeg could not read {0}: it keeps crashing around frame {1}. Try another ffmpeg version"
        ).format(path, len(read_count))
    )


def _join_reads(read_count, chunk, begin: float):
    """The chunk starts near frame 'start' (seeking with -ss may land one or two frames earlier or later).
    It finds where it fits with what has already been read and returns only the new frames."""
    pos = len(read_count)
    n = min(12, len(chunk), pos - max(0, begin - 4))
    best, j_best = None, begin
    for j in range(max(0, begin - 4), min(pos - n, begin + 4) + 1):
        d = np.abs(read_count[j : j + n].astype(np.int16) - chunk[:n].astype(np.int16)).mean()
        if best is None or d < best:
            best, j_best = d, j
    return chunk[pos - j_best :]


def _decode(
    path: Path, cmd: list, size: int, height: int, fps: float, expected_frames: int, already: int = 0
):
    """Runs the decoding ffmpeg and reads its frames, showing the progress. Raises FfmpegCrashed if ffmpeg crashes."""
    import threading
    import time

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    errors = []
    reader = threading.Thread(
        target=lambda: errors.extend(
            text_line.decode("utf-8", "replace").strip() for text_line in proc.stderr
        ),
        daemon=True,
    )
    reader.start()
    blocks, total = [], 0
    begin_t = time.time()
    while data := proc.stdout.read(size * 2000):
        n = len(data) // size
        blocks.append(np.frombuffer(data[: n * size], np.uint8).reshape(n, height, ANALYSIS_WIDTH))
        total += n
        progress_bar(_t("reading {0}").format(path.name), already + total, expected_frames, begin_t)
    proc.wait()
    _decode.clean = (
        proc.returncode == 0
    )  # (an error at the very end is tolerated below, but not for the copy)
    reader.join(timeout=5)
    progress_bar(_t("reading {0}").format(path.name), min(already + total, expected_frames), expected_frames)
    log.info("")
    errors = [e for e in errors if e]
    read_count = np.concatenate(blocks) if blocks else np.zeros((0, height, ANALYSIS_WIDTH), np.uint8)
    if proc.returncode != 0 or not blocks:
        code = proc.returncode
        if code is not None and code < 0 and os.name == "nt":
            code &= 0xFFFFFFFF
        detail = _t("ffmpeg exited with code {0} ({1:#x}) around frame {2} of about {3} ({4:.1f} %)").format(
            code, code, already + total, expected_frames, 100 * (already + total) / expected_frames
        )
        if errors:
            detail += _t("\n  ffmpeg says: ") + " | ".join(errors[-6:])
        # ffmpeg crashed: Windows exception (0xC0000005...) or a signal on Linux/macOS
        broken = code is not None and (code >= 0xC0000000 or (os.name != "nt" and code < 0))
        if already + total >= 0.98 * expected_frames and blocks:
            # an error at the end of the file (a damaged packet, a truncated tail): what was read is valid
            log.warning(_t("  WARNING: {0}\n  continuing with the frames read").format(detail))
            return read_count
        if broken:
            raise FfmpegCrashed(_t("ffmpeg could not read {0}").format(path), detail, read_count)
        raise RuntimeError(_t("ffmpeg could not read {0}\n  {1}").format(path, detail))
    if errors:
        log.info(
            _t("  (ffmpeg warnings while reading {0}: ").format(path.name) + " | ".join(errors[-3:]) + ")"
        )
    return read_count


def active_area(frames: np.ndarray):
    """Detects black bars by looking at the brightness of each row and column."""
    sample = frames[:: max(1, len(frames) // 400)]
    maximum = np.percentile(sample, 98, axis=0)
    rows = np.where(maximum.max(axis=1) > 30)[0]
    cols = np.where(maximum.max(axis=0) > 30)[0]
    if len(rows) < 4 or len(cols) < 4:
        return 0, frames.shape[1], 0, frames.shape[2]
    return rows[0] + 1, rows[-1], cols[0] + 1, cols[-1]  # 1 px margin


def compute_signatures(video: Video, trim, mode: str) -> None:
    """Normalised signature of every frame inside the active picture area (or its central square in 'center' mode), and the cuts."""
    video.trim, video.mode = trim, mode  # to compare with another framing (_framing_similarity)
    y0, y1, x0, x1 = trim
    active_frames = video.frames[:, y0:y1, x0:x1]
    if mode == "center":
        # Central square: what a 4:3 and a 16:9 share in almost every shot.
        h, w = active_frames.shape[1:]
        side = min(h, w)
        oy, ox = (h - side) // 2, (w - side) // 2
        active_frames = active_frames[:, oy : oy + side, ox : ox + side]
        size = (16, 16)
    else:
        size = (24, 14)
    signatures = np.empty((len(active_frames), size[0] * size[1]), np.float32)
    for i, f in enumerate(active_frames):
        if i % 5000 == 0:
            progress_bar(_t("analysing picture of {0}").format(video.path.name), i, len(active_frames))
        p = cv2.resize(f, size, interpolation=cv2.INTER_AREA).astype(np.float32)
        signatures[i] = cv2.GaussianBlur(p, (3, 3), 0).ravel()
    # Remove the mean and normalise: brightness and contrast do not matter (a fade to black only "scales" the
    # image and still matches).
    signatures -= signatures.mean(axis=1, keepdims=True)
    rules_ = np.linalg.norm(signatures, axis=1, keepdims=True)
    progress_bar(_t("analysing picture of {0}").format(video.path.name), 1, 1)
    log.info("")
    video.detail = (rules_[:, 0] / (2.0 * np.sqrt(signatures.shape[1]))).astype(np.float32)
    video.valid = video.detail > 1.0
    video.signatures = signatures / np.maximum(rules_, 1e-6)
    # Shot changes: frames very different from the previous one.
    change = np.zeros(len(signatures), np.float32)
    both = video.valid[1:] & video.valid[:-1]
    change[1:] = np.where(both, 1 - np.einsum("ij,ij->i", video.signatures[1:], video.signatures[:-1]), 0)
    video.cuts = np.where(change > CUT_THRESHOLD)[0]
