"""Project media: video copied or re-encoded for editing applications, audio in the project format, background export."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path

from ..audio.extraction import DITHER_16, _audio_filters, analyse_mix, audio_info
from ..i18n import _t
from ..log import log
from ..utils import (
    _fps_text,
    duration,
    ffmpeg_with_progress,
    fraction,
    timecode,
)
from ..video.reader import Video


# Project for video editing applications (Final Cut Pro 7 XML format, XMEML)
def _rate(fps: float):
    """(timebase, ntsc) of a frame rate, as the FCP7 XML format describes it."""
    for nominal, actual_ in ((24, 24000 / 1001), (30, 30000 / 1001), (60, 60000 / 1001)):
        if abs(fps - actual_) < 0.01:
            return nominal, True
    return int(round(fps)), False


def _url(path: Path) -> str:
    """file:// URL of a path, as editing applications write it."""
    from urllib.parse import quote

    p = Path(path).resolve().as_posix()
    if not p.startswith("/"):
        p = "/" + p  # D:/folder -> /D:/folder
    # as editing applications write it: D%3a
    return "file://localhost" + quote(p, safe="/[]").replace("%3A", "%3a")


def _xml_escape(text: str) -> str:
    """Text escaped for XML."""
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _video_info(path: Path) -> dict:
    """Codec, size, pixel aspect ratio and frame rate of a video (cached)."""
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_name,width,height,sample_aspect_ratio,avg_frame_rate,r_frame_rate,field_order",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
    )
    st = (json.loads(out.stdout or "{}").get("streams") or [{}])[0]
    sar = st.get("sample_aspect_ratio") or "1:1"
    try:
        n, d = (int(x) for x in sar.split(":"))
        sar_f = n / d if n and d else 1.0
    except ValueError:
        sar_f = 1.0
    w, h = int(st.get("width") or 0), int(st.get("height") or 0)
    field_order = {"tt": "upper", "tb": "upper", "bb": "lower", "bt": "lower"}.get(
        st.get("field_order", ""), "none"
    )
    return dict(
        codec=st.get("codec_name", ""),
        width=w,
        height=h,
        sar=sar_f,
        display_width=round(w * sar_f),
        fps=fraction(st.get("avg_frame_rate") or st.get("r_frame_rate") or "0/1"),
        field_order=field_order,
    )


def _editor_par(inf: dict) -> float:
    """Pixel aspect ratio used by editing applications for each kind of video (SD video uses the Rec. 601
    one)."""
    h, sar = inf["height"], inf["sar"]
    if abs(sar - 1) < 0.01:
        return 1.0
    if h == 576:
        return 1.4587 if sar > 1.2 else 1.0940
    if h in (480, 486):
        return 1.2121 if sar > 1.0 else 0.9091
    return sar


def _fcp_aspect(inf: dict):
    """(width, height, pixelaspectratio, anamorphic) as written in the project."""
    w, h, sar = inf["width"], inf["height"], inf["sar"]
    if abs(sar - 1) < 0.01:
        return w, h, "square", False
    if h == 576:
        return w, h, "PAL-601", sar > 1.2  # 16:9 anamorphic (64:45) or 4:3 (16:15)
    if h in (480, 486):
        return w, h, "NTSC-601", sar > 1.0
    return inf["display_width"], h, "square", False  # others: described directly with their visible width


def _bad_timestamps(path: Path, expected_dur: float, expected_fps: float = None):
    """None if the copied video has the right duration (and frame rate); otherwise, what is wrong."""
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=r_frame_rate,avg_frame_rate:format=duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
    )
    try:
        d = json.loads(out.stdout)
        dur = float(d["format"]["duration"])
        st = d["streams"][0]
        # the average (frames / duration): in an MPG, r_frame_rate may give the old frame rate
        fps = fraction(st.get("avg_frame_rate", "0/0")) or fraction(st["r_frame_rate"])
    except (ValueError, KeyError, IndexError, TypeError):
        return _t("the copied video cannot be read")
    if expected_dur and abs(dur - expected_dur) > max(2.0, 0.003 * expected_dur):
        return _t("the copy lasts {0} instead of {1}").format(timecode(dur), timecode(expected_dur))
    if expected_fps and abs(fps / expected_fps - 1) > 0.002:
        return _t("the copy runs at {0:.3f} fps instead of {1:.3f}").format(fps, expected_fps)
    return None


CONTAINERS = ["auto", "same", "mp4", "mov", "mkv", "avi", "mxf", "m2ts", "ts", "mpg", "webm"]
CONTAINER_EXT = {
    "mpeg": "mpg",
    "m2v": "mpg",
    "vob": "mpg",
    "mts": "m2ts",
    "m2t": "ts",
    "m4v": "mp4",
    "qt": "mov",
}


def project_video(
    source: Path,
    out_base: Path,
    args: argparse.Namespace,
    scale: float = 1.0,
    reference_fps: float = None,
    ivtc: bool = False,
    label: str = _t("video"),
    mode: str = "copy",
    container_name: str = "auto",
):
    """Video for the editing application. 'copy': the same video without re-encoding (-c copy) in a
    container the application can open. If the source is sped up (PAL), it is slowed down WITHOUT
    re-encoding: -itsscale changes the timestamps of each frame and *_metadata rewrites the frame rate
    stored in the video stream itself; it is the same as changing the footage speed in the editor.
    Returns (file, resulting fps)."""
    info = _video_info(source)
    dur = duration(source) * scale
    prev_item = ["-itsscale", f"{scale:.10f}"] if abs(scale - 1) > 1e-9 else []
    if mode == "copy" and ivtc:
        log.info(
            _t(
                "  {0}: needs IVTC (removing frames), which cannot be done without re-encoding; copied at 29.97 as it is (the editor will show repeated frames)"
            ).format(label)
        )
        prev_item, reference_fps = [], info["fps"]
    if mode == "copy":
        container = container_name
        mpeg = info["codec"] in ("mpeg2video", "mpeg1video")
        if container == "same":
            ext = Path(source).suffix.lower().lstrip(".")
            container = CONTAINER_EXT.get(ext, ext)
            if container not in CONTAINERS[2:]:
                log.info(
                    _t(
                        "  {0}: the container of {1} ({2}) is not suitable for the project; using the automatic one"
                    ).format(label, Path(source).name, ext or "?")
                )
                container = "auto"
        if container == "auto":
            container = {"h264": "mp4", "hevc": "mp4"}.get(info["codec"], "mpg" if mpeg else "mov")
        elif not mpeg and container == "mpg":
            container = "mp4" if info["codec"] in ("h264", "hevc") else "mov"
            log.info(
                _t("  {0}: MPG only supports MPEG-1/2 and this video is {1}; using {2}").format(
                    label, info["codec"], container.upper()
                )
            )
        bsf = []
        if prev_item and reference_fps:
            fr = _fps_text(reference_fps)
            if info["codec"] == "mpeg2video":
                bsf = ["-bsf:v", f"mpeg2_metadata=frame_rate={fr}"]
            elif info["codec"] == "h264":
                n, _, d = fr.partition("/")
                d = d or "1"
                bsf = ["-bsf:v", f"h264_metadata=tick_rate={int(n) * 2}/{d}:fixed_frame_rate_flag=1"]
            elif info["codec"] == "hevc":
                n, _, d = fr.partition("/")
                d = d or "1"
                bsf = ["-bsf:v", f"hevc_metadata=tick_rate={n}/{d}"]
        reference = Path(f"{out_base}.{container}")
        # Plain copy (-c copy). Only if the source is sped up is it slowed down with -itsscale and, if
        # possible, the frame rate stored in the video stream itself is rewritten too.
        meta = bsf[1] if bsf else None
        attempts = [["-bsf:v", meta]] if meta else []
        if not (mpeg and prev_item):
            # a slowed-down MPEG-2 without its internal frame rate rewritten would still say 25 fps (and some
            # editors would set it to 25): in that case, re-encoding is better
            attempts.append([])
        final_fps = reference_fps or info["fps"]
        if args.project_no_media:
            return reference, final_fps
        failure = None
        # With -itsscale, the output frame rate is also set with -r and the frames are passed through
        # unchanged (-fps_mode passthrough): otherwise some containers (AVI, MP4...) keep the old frame rate
        # in the header and the video plays wrong in the editor.
        speed = ["-r", _fps_text(reference_fps), "-fps_mode", "passthrough"] if prev_item and reference_fps else []
        # XviD/DivX with "packed B-frames": they are unpacked. This way there are no empty frames (N-VOP) and
        # every editor shows each frame in its place (with packing, some decoders show it one frame late).
        if info["codec"] == "mpeg4":
            attempts = [i + ["-bsf:v", "mpeg4_unpack_bframes"] for i in attempts] + attempts
        for attempt in attempts:
            cmd = (
                ["ffmpeg", "-v", "error", "-y"]
                + prev_item
                + [
                    "-i",
                    str(source),
                    "-map",
                    "0:v:0",
                    "-an",
                    "-sn",
                    "-dn",
                    "-map_chapters",
                    "-1",
                    "-c:v",
                    "copy",
                ]
                + attempt
                + speed
                + [str(reference)]
            )
            try:
                ffmpeg_with_progress(
                    cmd, _t("copying the {0} without re-encoding ({1})").format(label, container.upper()), dur
                )
                # check that the copy has the right duration (and frame rate)
                failure = _bad_timestamps(reference, dur, final_fps if attempt else None)
                if not failure:
                    return reference, final_fps
                log.info(_t("  {0}: {1}; retrying another way").format(label, failure))
            except subprocess.CalledProcessError as e:
                failure = (e.stderr or "").strip().splitlines()[-1:] or [_t("ffmpeg failed")]
                failure = failure[0]
            try:
                reference.unlink()
            except OSError:
                pass
        # It never re-encodes on its own: only if a codec is requested with --project-*-video
        which = "source" if "source" in label else "reference"
        raise RuntimeError(
            _t("the {0} ({1}) cannot be copied to {2} without re-encoding").format(
                label, info["codec"], container.upper()
            )
            + (f" ({failure})" if failure else "")
            + _t(
                ". Try another container (--project-{0}-container) or choose a codec to re-encode it (--project-{1}-video prores, dnxhr, h264, gpu-h264 or gpu-hevc)"
            ).format(which, which)
        )
    vfilter = ["fieldmatch,yadif=deint=interlaced,decimate"] if ivtc else []
    if mode == "prores":
        reference, enc = Path(f"{out_base}.mov"), [
            "-c:v",
            "prores_ks",
            "-profile:v",
            "2",
            "-pix_fmt",
            "yuv422p10le",
        ]
    elif mode == "dnxhr":
        reference, enc = Path(f"{out_base}.mov"), [
            "-c:v",
            "dnxhd",
            "-profile:v",
            "dnxhr_hq",
            "-pix_fmt",
            "yuv422p",
        ]
    elif mode.startswith("gpu-"):
        reference, enc, gpu_name = Path(f"{out_base}.mp4"), *gpu_encoder(mode[4:], args)
        mode = _t("{0} on the GPU, {1}").format(mode[4:].upper(), gpu_name)
    else:
        reference, enc = Path(f"{out_base}.mp4"), [
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "16",
            "-pix_fmt",
            "yuv420p",
        ]
    if args.project_no_media:
        return reference, (reference_fps or info["fps"])
    cmd = (
        ["ffmpeg", "-v", "error", "-y"]
        + prev_item
        + ["-i", str(source), "-map", "0:v:0", "-an", "-sn", "-dn", "-map_chapters", "-1"]
    )
    if vfilter:
        cmd += ["-vf", ",".join(vfilter)]
    if reference_fps and prev_item and not ivtc:
        cmd += ["-r", _fps_text(reference_fps), "-fps_mode", "passthrough"]
    elif reference_fps and ivtc:
        cmd += ["-r", _fps_text(reference_fps)]
    ffmpeg_with_progress(cmd + enc + [str(reference)], _t("re-encoding the {0} ({1})").format(label, mode), dur)
    return reference, (reference_fps or info["fps"])


VIDEO_MODES = ["copy", "prores", "dnxhr", "h264", "gpu-h264", "gpu-hevc"]
_TESTED_GPUS = {}
GPUS = {  # vendor -> (name, codec -> ffmpeg encoder)
    "nvidia": ("NVIDIA NVENC", {"h264": "h264_nvenc", "hevc": "hevc_nvenc"}),
    "amd": ("AMD AMF", {"h264": "h264_amf", "hevc": "hevc_amf"}),
    "intel": ("Intel Quick Sync", {"h264": "h264_qsv", "hevc": "hevc_qsv"}),
    "apple": ("Apple VideoToolbox", {"h264": "h264_videotoolbox", "hevc": "hevc_videotoolbox"}),
}


def _gpu_works(encoder: str) -> bool:
    """ffmpeg having it is not enough (there may be no GPU or driver): a few frames are encoded."""
    if encoder not in _TESTED_GPUS:
        r = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=black:s=640x360:r=24:d=0.5",
                "-pix_fmt",
                "nv12" if encoder.endswith("_qsv") else "yuv420p",
                "-c:v",
                encoder,
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
        )
        _TESTED_GPUS[encoder] = r.returncode == 0
    return _TESTED_GPUS[encoder]


def gpu_encoder(codec: str, args: argparse.Namespace):
    """ffmpeg parameters to encode on the GPU (constant quality, like a CRF). If none works, it is an error:
    it never falls back to the CPU on its own."""
    marks = list(GPUS) if args.project_gpu == "auto" else [args.project_gpu]
    q = args.project_gpu_quality
    for marker in marks:
        name_, encoders_ = GPUS[marker]
        c = encoders_[codec]
        if not _gpu_works(c):
            continue
        if marker == "nvidia":
            enc = [
                "-c:v",
                c,
                "-preset",
                "p6",
                "-tune",
                "hq",
                "-rc",
                "vbr",
                "-cq",
                str(q),
                "-b:v",
                "0",
                "-pix_fmt",
                "yuv420p",
            ]
        elif marker == "amd":
            enc = ["-c:v", c, "-quality", "quality", "-rc", "cqp", "-qp_i", str(q), "-qp_p", str(q + 2)]
            if codec == "h264":
                enc += ["-qp_b", str(q + 4)]
            enc += ["-pix_fmt", "yuv420p"]
        elif marker == "apple":
            # VideoToolbox: constant quality 1-100 (higher = better); the CRF-like value is mapped to it
            enc = ["-c:v", c, "-q:v", str(max(1, min(100, round(100 - 2 * q)))), "-pix_fmt", "yuv420p"]
        else:
            enc = ["-c:v", c, "-preset", "slower", "-global_quality", str(q), "-pix_fmt", "nv12"]
        if codec == "hevc":
            enc += ["-tag:v", "hvc1"]  # this way more editors and players recognise it (e.g. QuickTime)
        return enc, name_
    raise RuntimeError(
        (
            _t(
                "there is no GPU that ffmpeg can use to encode {0} (NVIDIA NVENC, AMD AMF, Intel Quick Sync or Apple VideoToolbox)"
            ).format(codec.upper())
            if args.project_gpu == "auto"
            else _t(
                "ffmpeg cannot encode {0} with {1} (GPU, driver or an ffmpeg build without that support?)"
            ).format(codec.upper(), GPUS[args.project_gpu][0])
        )
        + _t(". Choose another mode for the project video")
    )


def match_source_layout_filters(args: argparse.Namespace) -> list:
    """Filters that convert the reference audio to the SAME channels and the same ACTUAL layout as the source audio:
    - mono source audio (1 channel, or 2 identical channels, or a 5.1 with only the centre): the reference audio is downmixed to mono and placed in those same channels (in both if it is mono in 2 channels);
    - stereo source audio (even inside a container with more channels): the reference audio as stereo, in its channels;
    - multichannel source audio: the reference audio downmixed to that same channel layout.
    It is the same as what is done when covering the unmatched ranges in the built audio."""
    _, channels, layout = audio_info(args.source, args.source_track)
    mix = analyse_mix(args.source, args.source_track)
    lay = layout or f"{channels}c"
    if mix.effective == "mono":
        f = ["aformat=channel_layouts=mono"]
        if channels > 1:
            f.append(f"pan={lay}|" + "|".join(f"c{c}=c0" for c in mix.active_channels))
        return f
    if mix.effective == "stereo":
        f = ["aformat=channel_layouts=stereo"]
        if channels != 2 or list(mix.active_channels) != [0, 1]:
            a, b = mix.active_channels[:2]
            f.append(f"pan={lay}|c{a}=c0|c{b}=c1")
        return f
    return [f"aformat=channel_layouts={lay}"]


def project_audio(
    source: Path, track: int, speed: float, out_base: Path, args: argparse.Namespace, label: str, adapt=()
):
    """Audio for the project in the chosen format. The source audio already has its speed corrected, and its
    pitch as chosen with --pitch (as in the final result)."""
    hz, bits = args.project_hz, args.project_bits
    filters = _audio_filters(source, track, hz, speed, "raw", args.pitch == "keep") + list(adapt)
    fmt = args.project_audio_format
    if fmt in ("wav", "aiff") and bits == 16:
        filters.append(DITHER_16)
    if fmt == "wav":
        reference = Path(f"{out_base}.wav")
        enc = ["-c:a", {16: "pcm_s16le", 24: "pcm_s24le", 32: "pcm_f32le"}[bits], "-rf64", "auto"]
    elif fmt == "aiff":
        reference = Path(f"{out_base}.aif")
        enc = ["-c:a", {16: "pcm_s16be", 24: "pcm_s24be", 32: "pcm_f32be"}[bits], "-f", "aiff"]
    else:
        reference = Path(f"{out_base}.m4a")
        enc = ["-c:a", "aac", "-b:a", args.project_bitrate]
    if args.project_no_media:
        return reference
    cmd = (
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(source),
            "-map",
            f"0:a:{track}",
            "-vn",
            "-af",
            ",".join(filters),
        ]
        + enc
        + [str(reference)]
    )
    ffmpeg_with_progress(cmd, label, duration(source) * speed)
    return reference


# Project formats: (default folder name, file extension, description)
PROJECT_FORMATS = {
    "fcp7xml": ("FCP7XML", ".xml", _t("Final Cut Pro 7 XML (Premiere Pro, DaVinci Resolve)")),
    "fcpxml": ("FCPXML", ".fcpxml", "FCPXML (Final Cut Pro, DaVinci Resolve)"),
    "otio": ("OTIO", ".otio", _t("OpenTimelineIO (DaVinci Resolve and others)")),
    "aaf": ("AAF", ".aaf", "AAF (Avid Media Composer, Pro Tools, Premiere Pro, DaVinci Resolve)"),
}


def media_base(base: Path, path: Path, fmt_name: str = "fcp7xml") -> Path:
    """Name (without extension) of a project media file: that of its video + '.<format>', in the project
    folder (e.g. 'film.mkv' -> '<folder>/film.aaf', then '.mp4', '.wav'...; the source audio also with its
    track: 'film.aaf.a2.wav')."""
    return Path(base).parent / (Path(path).stem + "." + fmt_name)


def _project_job(
    key: str,
    base: Path,
    args: argparse.Namespace,
    path: Path,
    ivtc: bool = False,
    speed_factor: float = 1.0,
    fps: float = None,
):
    """A project media file: (parameters that define it, function, args, kwargs, label)."""
    reference = media_base(base, path, args.project_format)
    if key == "source_audio":  # (with its track: two dubbings of the same source are not named the same)
        reference = reference.with_name(f"{reference.name}.a{int(args.source_track or 0) + 1}")
    if key == "reference_video":
        mode, container = args.project_reference_video, args.project_reference_container
        return (
            (str(path), ivtc, mode, container, args.project_gpu, args.project_gpu_quality),
            project_video,
            (path, reference, args),
            dict(ivtc=ivtc, reference_fps=None, label=_t("reference video"), mode=mode, container_name=container),
            _t("reference video"),
        )
    if key == "source_video":
        mode, container = args.project_source_video, args.project_source_container
        return (
            (
                str(path),
                ivtc,
                round(speed_factor, 12),
                round(fps, 9),
                mode,
                container,
                args.project_gpu,
                args.project_gpu_quality,
            ),
            project_video,
            (path, reference, args),
            dict(
                scale=speed_factor,
                reference_fps=(fps / speed_factor) if abs(speed_factor - 1) > 1e-9 else None,
                ivtc=ivtc,
                label=_t("source video"),
                mode=mode,
                container_name=container,
            ),
            _t("source video"),
        )
    if key == "source_audio":
        from .. import state
        from ..audio.polarity import effective

        from ..audio.extraction import trim_of

        sign = effective(getattr(args, "source_polarity", "auto"), state.run.source_polarity)
        trim = trim_of(state.run.loudness)  # (it clips: lowered as a whole, as in the final audio)
        adapt = (["volume=-1"] if sign < 0 else []) + ([f"volume={trim:.4f}dB"] if trim else [])
        return (
            (str(path), args.source_track, round(speed_factor, 12)) + ((-1,) if sign < 0 else ()) + ((("trim", trim),) if trim else ()),
            project_audio,
            (
                path,
                args.source_track,
                speed_factor,
                reference,
                args,
                _t("source audio (speed and pitch corrected)")
                if args.pitch != "keep"
                else _t("source audio (speed corrected, pitch kept)"),
            ),
            dict(adapt=adapt) if adapt else {},  # (its phase inverted: audio/polarity; lowered if it clips)
            "source_audio",
        )
    if key == "reference_audio":
        # the reference audio, with the same channels and the same layout as the source audio (otherwise they
        # cannot be mixed)
        adapt = match_source_layout_filters(args)
        return (
            (str(path), args.reference_track, tuple(adapt)),
            project_audio,
            (path, args.reference_track, 1.0, reference, args, _t("reference audio")),
            dict(adapt=adapt),
            _t("reference audio"),
        )
    raise ValueError(key)


def _project_media(key: str, base: Path, args: argparse.Namespace, **kw):
    """Exports a project media file."""
    _, fn, a, k, _ = _project_job(key, base, args, **kw)
    return fn(*a, **k)


def prepare_project_media(
    base: Path,
    source: Video,
    reference: Video,
    args: argparse.Namespace,
    audio_speed: float,
    speed_factor: float,
):
    """Many video editing applications do not open MKV. Next to the project, these are prepared:
    - the reference and source video, copied without re-encoding (or re-encoded, if requested); the source already at the reference speed if it was sped up (without re-encoding);
    - the source audio with speed and pitch corrected, and the reference audio, in the chosen format."""
    log.info(
        _t("  source video: {0} ({1}); reference video: {2} ({3}); audio: {4}").format(
            args.project_source_video,
            args.project_source_container,
            args.project_reference_video,
            args.project_reference_container,
            args.project_audio_format,
        )
        + (f" {args.project_bits} bits" if args.project_audio_format != "aac" else f" {args.project_bitrate}")
        + f", {args.project_hz} Hz"
    )
    reference_video_media, reference_fps = _project_media(
        "reference_video", base, args, path=reference.path, ivtc=getattr(reference, "ivtc", False)
    )
    reference_audio_media = _project_media("reference_audio", base, args, path=reference.path)
    source_video_media, source_fps = _project_media(
        "source_video",
        base,
        args,
        path=source.path,
        ivtc=getattr(source, "ivtc", False),
        speed_factor=speed_factor,
        fps=source.fps,
    )
    source_audio_media = _project_media(
        "source_audio", base, args, path=source.path, speed_factor=audio_speed
    )
    return dict(
        reference_video=reference_video_media,
        source_video=source_video_media,
        source_fps=source_fps,
        source_audio=source_audio_media,
        reference_audio=reference_audio_media,
    )


# Other project formats (FCPXML, OpenTimelineIO, AAF), from the same model
def _uri(path: Path) -> str:
    """file:///D:/folder/file.mp4 (with special characters encoded)."""
    return Path(os.path.abspath(str(path))).as_uri()


def _fit_size(seen_width, seen_height, W, H):
    """Size (px) of an image fitted whole into W x H without distortion (as editing applications do)."""
    if not seen_width or not seen_height:
        return W, H
    if seen_width / seen_height < W / H:
        return H * seen_width / seen_height, H
    return W, W * seen_height / seen_width
