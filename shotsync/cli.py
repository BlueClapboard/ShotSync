"""Command-line options."""

import argparse
from pathlib import Path

from . import __version__
from .i18n import LANGUAGES, _t
from .output.audio_export import CODECS
from .project.media import CONTAINERS, PROJECT_FORMATS, VIDEO_MODES


def build_parser() -> argparse.ArgumentParser:
    """All the program options (the graphical launcher also uses them to build its form)."""
    p = argparse.ArgumentParser(
        prog="shotsync",
        description=_t("Compares two versions of a video frame by frame and synchronises the audio."),
    )
    p.add_argument("--version", action="version", version=f"ShotSync {__version__}")
    p.add_argument(
        "--lang",
        choices=LANGUAGES,
        default=None,
        help=_t("language of the messages: en (English, default) or es (Spanish)"),
    )
    p.add_argument(
        "source",
        metavar="SOURCE",
        type=Path,
        help=_t("source version (e.g. an earlier edit, an SD copy, a TV broadcast or an analogue source)"),
    )
    p.add_argument(
        "reference",
        metavar="REFERENCE",
        type=Path,
        help=_t("reference version (e.g. a restored or high-definition edit)"),
    )
    p.add_argument("--csv", type=Path, help=_t("save the report as CSV"))
    p.add_argument("--snapshots", type=Path, help=_t("folder for snapshots of each difference"))
    p.add_argument(
        "--framing",
        choices=["auto", "center", "full"],
        default="auto",
        help=_t("'center' compares only the central square (4:3 vs 16:9)"),
    )
    p.add_argument(
        "--audio",
        type=Path,
        nargs="?",
        const=Path("__DEFAULT__"),
        help=_t(
            "save the synced audio as a file, in the --codec format. Without a name: '<reference>.synced.audio.a<n>.<language>.<ext>' (n: the source audio track, from 1)"
        ),
    )
    p.add_argument(
        "--source-track",
        dest="source_track",
        metavar="N",
        type=int,
        default=0,
        help=_t("source audio track (0 = first)"),
    )
    p.add_argument(
        "--reference-track",
        dest="reference_track",
        metavar="N",
        type=int,
        default=0,
        help=_t("reference audio track to compare with"),
    )
    p.add_argument(
        "--no-waveform-sync",
        dest="waveform_sync",
        action="store_false",
        help=_t(
            "do not sync the audio by its waveform: the source audio gets the same offset as the picture of each segment (by default it is synced by waveform)"
        ),
    )
    p.add_argument(
        "--codec",
        choices=list(CODECS),
        default="wav",
        help=_t(
            "format of the synced audio saved as a separate file (--audio): wav (default), flac, ac3, eac3, dts, aac, opus or mp3. Does not affect the MKV (see --codec-mkv)"
        ),
    )
    p.add_argument(
        "--bitrate",
        help=_t(
            "bitrate for --codec, e.g. 192k, 448k, 640k (by default, one suited to the codec and the channel count)"
        ),
    )
    p.add_argument(
        "--codec-mkv",
        choices=list(CODECS),
        default="wav",
        help=_t(
            "format of the audio inside the final MKV: wav (default), flac, ac3, eac3, dts, aac, opus or mp3. Does not affect the separate audio file (see --codec)"
        ),
    )
    p.add_argument(
        "--bitrate-mkv",
        help=_t("bitrate for --codec-mkv (by default, one suited to the codec and the channel count)"),
    )
    p.add_argument(
        "--splice-max",
        type=float,
        default=0.5,
        help=_t(
            "unmatched ranges up to this many seconds are NOT covered with the reference audio: the source audio on both sides is spliced at the nearest quietest point (default 0.5; 0 = always the reference audio). Longer unmatched ranges are covered with the reference audio"
        ),
    )
    p.add_argument(
        "--splice-search",
        type=float,
        default=0.5,
        help=_t(
            "seconds around each join between source audio clips in which to search for the quietest point to splice (default 0.5; 0 = the audio cut falls exactly on the picture cut)"
        ),
    )
    p.add_argument(
        "--reference-fade",
        dest="reference_fade",
        type=float,
        default=80,
        help=_t("crossfade (ms) at joins with the reference audio (default 80; 0 = hard cut)"),
    )
    p.add_argument(
        "--crossfade",
        type=float,
        default=10,
        help=_t("crossfade (ms) between source audio clips (default 10; 0 = hard cut)"),
    )
    p.add_argument(
        "--pitch",
        choices=["keep", "speed"],
        default="keep",
        help=_t(
            "pitch correction of the source audio when its speed is changed (e.g. PAL 25 fps -> 23.976): with correction the pitch is kept (keep, default) or without it the pitch changes with the speed (speed)"
        ),
    )
    p.add_argument(
        "--silent-gaps",
        dest="silent_gaps",
        action="store_true",
        help=_t("leave the unmatched ranges silent instead of covering them with the reference audio"),
    )
    p.add_argument(
        "--source-polarity",
        dest="source_polarity",
        choices=["auto", "normal", "inverted"],
        default="auto",
        help=_t(
            "polarity of the source audio in the outputs: auto (inverted if the analysis finds its phase inverted against the reference audio, default), normal or inverted"
        ),
    )
    p.add_argument(
        "--reference-eq",
        dest="reference_eq",
        choices=["auto", "off"],
        default="auto",
        help=_t(
            "equalization of the reference audio where it covers an unmatched range: auto (it sounds like the source audio around it, default) or off"
        ),
    )
    p.add_argument(
        "--subs-output",
        nargs="?",
        const="__DEFAULT__",
        metavar="FOLDER",
        help=_t(
            "save the synced subtitles (the source's embedded subtitles and those from --sub / --reference-sub) as separate files in this folder, each in its own format (text as SRT/ASS, PGS as .sup, VobSub as .idx + .sub). Without a folder: next to the reference. Names: '<reference>.synced.sub<n>.<language>[.forced].<ext>' for embedded track n, '<reference>.synced.<file name>.<ext>' for a file (.2, .3... if two would be named the same)"
        ),
    )
    p.add_argument("--subs", action="store_true", help=_t("also sync the source subtitles (text: SRT/ASS; pictures: PGS/VobSub)"))
    p.add_argument(
        "--sub",
        action="append",
        default=[],
        metavar="FILE",
        help=_t(
            "external subtitle file (SRT/ASS/VTT, PGS .sup or VobSub .idx with its .sub next to it) synced with the source; can be repeated. Language and forced flag are read from the name (film.spa.forced.srt) or given like this: file.srt:spa:forced"
        ),
    )
    p.add_argument(
        "--reference-sub",
        dest="reference_sub",
        action="append",
        default=[],
        metavar="FILE",
        help=_t(
            "subtitle file ALREADY synced with the reference: added to the MKV without changing its timing (same format as --sub for language and forced flag)"
        ),
    )
    p.add_argument(
        "--mkv-subs",
        dest="mkv_subs",
        metavar="LIST",
        help=_t(
            "subtitles to put in the MKV, separated by commas: s<n> = embedded track n of the source, f<n> = the n-th --sub file, t<n> = the n-th --reference-sub file (e.g. s0,f1). Without it: all of them. Empty (\"\"): none. The reference's own subtitles stay in the MKV (unless --mkv-tracks leaves them out)"
        ),
    )
    p.add_argument(
        "--srt-subs",
        dest="srt_subs",
        metavar="LIST",
        help=_t(
            "subtitles to save as separate files with --subs-output, separated by commas, like --mkv-subs. Without it: all of them. Empty (\"\"): none"
        ),
    )
    p.add_argument(
        "--external-subs-only",
        action="store_true",
        help=_t("sync only the external --sub files, not the ones embedded in the source"),
    )
    p.add_argument(
        "--mkv",
        type=Path,
        nargs="?",
        const=Path("__DEFAULT__"),
        help=_t(
            "create the final MKV: the reference + the synced audio and subtitles. Without a name: '<reference>.synced.a<n>.mkv' (n: the source audio track, from 1), next to the reference. Only the MKV is saved (the separate audio and subtitles only if requested with --audio and --subs). This is the default output if none is requested"
        ),
    )
    p.add_argument(
        "--project",
        nargs="?",
        const="__DEFAULT__",  # text: keeps the trailing slash
        help=_t(
            "export a project for video editing applications, in the --project-format format, with its video and audio media. It can be given a folder (everything is saved inside, named after the reference) or a name. With nothing: in a folder named after the format next to the reference (e.g. 'AAF/<reference>.synced.a<n>.aaf'). The media are named after their video + the format (e.g. '<source>.aaf.mp4', '<reference>.aaf.wav')"
        ),
    )
    p.add_argument(
        "--project-format",
        choices=list(PROJECT_FORMATS),
        default="fcp7xml",
        help=_t(
            "project format: fcp7xml (Final Cut Pro 7 XML: Premiere Pro, DaVinci Resolve; default), fcpxml (Final Cut Pro, DaVinci Resolve), otio (OpenTimelineIO) or aaf (Avid, Pro Tools, Premiere Pro, DaVinci Resolve; requires the pyaaf2 library)"
        ),
    )
    p.add_argument(
        "--project-effects",
        action="store_true",
        help=_t(
            "the project with the audio effects of the final audio: the level of each clip (the reference audio matched to the source audio, the gains set in the editor), the fades and the crossfades. Not the equalization: no project format has a common way of describing it. Without it, the project carries no effects (they are made in the editor)"
        ),
    )
    p.add_argument(
        "--project-no-media",
        action="store_true",
        help=_t(
            "do not generate the project video and audio media: only the project, which points to those already in the folder (from a previous run, with the same settings)"
        ),
    )
    project_video_help = {
        "source": (
            _t(
                "how the source video is passed to the project: copy (no re-encoding, -c copy; default) or re-encode to ProRes 422, DNxHR HQ or H.264 (on the CPU), or to H.264 or HEVC on the GPU (gpu-h264, gpu-hevc: NVIDIA, AMD, Intel or Apple)"
            ),
            _t(
                "container of the source video if it is copied: auto (MP4 for H.264/HEVC, MPG for MPEG-2, MOV for the rest), same (the same as the file), mp4, mov, mkv (not every editor opens it), avi, mxf, m2ts, ts, mpg (MPEG-1/2 only) or webm (VP8/VP9/AV1 only)"
            ),
        ),
        "reference": (
            _t(
                "how the reference video is passed to the project: copy (no re-encoding, -c copy; default) or re-encode to ProRes 422, DNxHR HQ or H.264 (on the CPU), or to H.264 or HEVC on the GPU (gpu-h264, gpu-hevc: NVIDIA, AMD, Intel or Apple)"
            ),
            _t(
                "container of the reference video if it is copied: auto (MP4 for H.264/HEVC, MPG for MPEG-2, MOV for the rest), same (the same as the file), mp4, mov, mkv (not every editor opens it), avi, mxf, m2ts, ts, mpg (MPEG-1/2 only) or webm (VP8/VP9/AV1 only)"
            ),
        ),
    }
    for which, (video_help, container_help) in project_video_help.items():
        p.add_argument(
            f"--project-{which}-video",
            dest=f"project_{which}_video",
            choices=VIDEO_MODES,
            default="copy",
            help=video_help,
        )
        p.add_argument(
            f"--project-{which}-container",
            dest=f"project_{which}_container",
            choices=CONTAINERS,
            default="auto",
            help=container_help,
        )
    p.add_argument(
        "--project-gpu",
        choices=["auto", "nvidia", "amd", "intel", "apple"],
        default="auto",
        help=_t(
            "GPU for gpu-h264/gpu-hevc: auto (the first one that works: NVIDIA NVENC, AMD AMF, Intel Quick Sync or Apple VideoToolbox), nvidia, amd, intel or apple"
        ),
    )
    p.add_argument(
        "--project-gpu-quality",
        type=int,
        default=19,
        help=_t("GPU encoding quality (like CRF: lower = better and larger; default 19)"),
    )
    p.add_argument(
        "--project-audio-format",
        choices=["wav", "aiff", "aac"],
        default="wav",
        help=_t("format of the project audio media (source audio and reference audio): wav, aiff or aac"),
    )
    p.add_argument(
        "--project-hz",
        type=int,
        choices=[44100, 48000, 96000],
        default=48000,
        help=_t("sample rate of the project audio media (default 48000)"),
    )
    p.add_argument(
        "--project-bits",
        type=int,
        choices=[16, 24, 32],
        default=24,
        help=_t("bit depth of the project audio media in WAV/AIFF (32 = floating point; default 24)"),
    )
    p.add_argument(
        "--project-bitrate", default="320k", help=_t("bitrate if --project-audio-format aac (default 320k)")
    )
    p.add_argument(
        "--project-pip-size",
        type=int,
        default=35,
        help=_t("size of the source picture-in-picture over the reference: %% of the screen width (default 35)"),
    )
    p.add_argument(
        "--project-pip-corner",
        choices=["bottom-right", "bottom-left", "top-right", "top-left"],
        default="bottom-right",
        help=_t("corner where the source picture-in-picture goes (default bottom-right)"),
    )
    p.add_argument(
        "--speed",
        default="auto",
        help=_t(
            "speed of the source relative to the reference. auto (default): the metadata one (if they differ only by the 0.1 %% of NTSC, the video decides whether it is the same speed); fps: the metadata one without exception (e.g. PAL 25/23.976); same: same speed; or a number (1.04271 or 25/23.976)"
        ),
    )
    p.add_argument(
        "--ivtc",
        choices=["auto", "yes", "no"],
        default="auto",
        help=_t(
            "remove the telecine from 29.97 NTSC to compare film frames (auto: if the other version runs at 23.976/24/25)"
        ),
    )
    p.add_argument(
        "--no-unverified",
        dest="no_unverified",
        action="store_true",
        help=_t(
            "do not put the source audio in the unchecked ranges (ranges with the same offset on both sides that neither the picture nor the audio check): the reference audio plays there"
        ),
    )
    p.add_argument(
        "--no-correct-drift",
        dest="correct_drift",
        action="store_false",
        help=_t(
            "do not correct the drift of the source audio: by default, after syncing, if the source audio runs slightly slower or faster than the reference by a constant factor (the same slope in every segment) its speed is corrected and the audio sync is repeated; if it is not constant, nothing is changed"
        ),
    )
    p.add_argument(
        "--analog",
        action="store_true",
        help=_t(
            "analogue source (tape or broadcast capture). Same method as with a digital source; only the tolerances change: shot changes within ±2 frames, more picture noise, 1-2 frame capture skips grouped together and audio searched further away"
        ),
    )
    p.add_argument(
        "--audio-language", help=_t("language code of the source audio (e.g. spa) if it does not carry one")
    )
    p.add_argument(
        "--analysis",
        type=Path,
        nargs="?",
        const=Path("__DEFAULT__"),
        help=_t(
            "do not analyse: use a previously saved analysis (each analysis is saved automatically as 'analysis.<id>.json' in the '<reference>.shotsync' folder next to the reference, the id identifying the source video) and directly generate the audio, subtitles, MKV or project. Without a name: the one of this pair of videos"
        ),
    )
    p.add_argument(
        "--analysis-only",
        action="store_true",
        help=_t("only analyse and show the report, without generating audio, subtitles or MKV"),
    )
    p.add_argument(
        "--hw-decode",
        choices=["auto", "off"],
        default="auto",
        help=_t("hardware video decoding: auto (the graphics card when it supports the format, default) or off (the processor)"),
    )
    p.add_argument(
        "--gpu-compute",
        choices=["auto", "off"],
        default="auto",
        help=_t("GPU calculations (CUDA, NVIDIA with CuPy): auto (when available, default) or off"),
    )
    p.add_argument(
        "--priority",
        choices=["normal", "low"],
        default="normal",
        help=_t("priority of the analysis: normal (default) or low (gives way to the other programs)"),
    )
    p.add_argument(
        "--bits",
        type=int,
        choices=[16, 24],
        default=16,
        help=_t(
            "bit depth of the separate synced audio file if it is WAV or FLAC (default 16). Does not affect the MKV (see --bits-mkv)"
        ),
    )
    p.add_argument(
        "--bits-mkv",
        type=int,
        choices=[16, 24],
        default=16,
        help=_t("bit depth of the MKV audio if it is WAV or FLAC (default 16)"),
    )
    p.add_argument(
        "--flac-level",
        type=int,
        choices=list(range(13)),
        default=5,
        metavar="0-12",
        help=_t(
            "FLAC compression level of the separate synced audio file (0 = fastest, 12 = smallest; default 5). The sound is the same at every level"
        ),
    )
    p.add_argument(
        "--flac-level-mkv",
        type=int,
        choices=list(range(13)),
        default=5,
        metavar="0-12",
        help=_t("FLAC compression level of the MKV audio (0 = fastest, 12 = smallest; default 5)"),
    )
    p.add_argument(
        "--mkv-tracks",
        dest="mkv_tracks",
        metavar="JSON",
        help=_t(
            'tracks of the final MKV in order, as JSON: [{"id": "tv0"}, {"id": "sync", "name": "Spanish"}, {"id": "ta1", "on": false}, ...]. ids: tv<n>, ta<n>, ts<n> = video, audio, subtitle track n of the reference; sync = the synced audio; s<n>, f<n>, t<n> = the synced subtitles (as --mkv-subs). Each one can carry on (include it), name, lang, default and forced. Without it: reference video, synced audio, synced subtitles, reference audio, reference subtitles'
        ),
    )
    return p
