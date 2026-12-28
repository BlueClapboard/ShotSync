"""The options of the main window: where each one is shown,
when it makes sense, its value, the subtitles chosen for each output and the command that runs the program.
Only logic, no widgets: ui/analysis draws it; tests/test_options.py checks it against results recorded
before (tests/fixtures)."""

from __future__ import annotations

import copy
import json
import re

from .i18n import T

# --- where each option is shown
EXPORTS = [{'d': 'mkv', 'title': 'Synced MKV', 'opts': ['mkv', 'codec_mkv', 'bitrate_mkv', 'bits_mkv', 'flac_level_mkv', 'mkv_subs']},
 {'d': 'audio', 'title': 'Synced audio', 'opts': ['audio', 'codec', 'bitrate', 'bits', 'flac_level']},
 {'d': 'subs_output', 'title': 'Synced subtitles', 'opts': ['subs_output', 'srt_subs']},
 {'d': 'project',
  'title': 'Project for editing applications',
  'opts': ['project',
           'project_format',
           'project_no_media',
           'project_effects',
           'project_source_video',
           'project_source_container',
           'project_reference_video',
           'project_reference_container',
           'project_gpu',
           'project_gpu_quality',
           'project_audio_format',
           'project_hz',
           'project_bits',
           'project_bitrate',
           'project_pip_size',
           'project_pip_corner']}]
TABS = [('Input', ['analysis', 'audio_language']),
 ('Picture', ['framing', 'speed', 'ivtc', 'analog', 'no_unverified']),
 ('Audio sync', ['waveform_sync', 'correct_drift', 'splice_max', 'splice_search']),
 ('Audio building', ['silent_gaps', 'source_polarity', 'reference_eq', 'reference_fade', 'crossfade']),
 ('Reports', ['csv', 'snapshots']),
 ('Performance', ['hw_decode', 'gpu_compute', 'priority'])]
ON_CARDS = ['source', 'reference', 'source_track', 'reference_track', 'external_subs_only', 'sub', 'reference_sub', 'pitch']
HIDDEN = ['analysis_only', 'subs', 'mkv_tracks']
LABELS = {'hw_decode': 'Hardware decoding',
 'gpu_compute': 'GPU calculations (CUDA)',
 'priority': 'Analysis priority',
 'source': 'Source version',
 'reference': 'Reference version',
 'source_track': 'Source audio track',
 'reference_track': 'Reference audio track',
 'audio_language': 'Source audio language',
 'analysis': 'Another saved analysis',
 'framing': 'Framing',
 'speed': 'Speed',
 'ivtc': 'Remove telecine (IVTC)',
 'analog': 'Analogue source',
 'no_unverified': 'Reference audio in the unchecked ranges',
 'waveform_sync': 'Sync the audio by waveform',
 'correct_drift': 'Correct slow drift',
 'splice_max': 'Splice unmatched ranges up to (s)',
 'splice_search': 'Search for silence to splice (s)',
 'silent_gaps': 'Silent unmatched ranges',
 'reference_eq': 'Equalization of the reference audio',
 'source_polarity': 'Polarity of the source audio',
 'reference_fade': 'Crossfade with the reference audio (ms)',
 'crossfade': 'Crossfade between segments (ms)',
 'mkv': 'File name',
 'audio': 'File name',
 'subs_output': 'Folder',
 'codec': 'Audio codec',
 'bitrate': 'Audio bitrate',
 'codec_mkv': 'Audio codec',
 'bitrate_mkv': 'Audio bitrate',
 'bits_mkv': 'Bit depth',
 'bits': 'Bit depth',
 'mkv_subs': 'Tracks of the MKV',
 'flac_level': 'FLAC compression level',
 'flac_level_mkv': 'FLAC compression level',
 'srt_subs': 'Subtitles to export',
 'subs': 'Sync the source embedded subtitles',
 'sub': 'Source external subtitles',
 'reference_sub': 'Subtitles already matching the reference',
 'external_subs_only': 'External subtitles only',
 'project_format': 'Project format',
 'project': 'Folder',
 'project_no_media': 'Do not generate the media (project only)',
 'project_effects': 'Audio effects (levels, fades and crossfades)',
 'project_source_video': 'Source video',
 'project_source_container': 'Source container',
 'project_reference_video': 'Reference video',
 'project_reference_container': 'Reference container',
 'project_gpu': 'GPU',
 'project_gpu_quality': 'GPU quality',
 'project_audio_format': 'Audio format',
 'project_hz': 'Sample rate',
 'project_bits': 'Bit depth',
 'project_bitrate': 'AAC bitrate',
 'project_pip_size': 'Source size (% of width)',
 'project_pip_corner': 'Source corner',
 'csv': 'CSV report',
 'snapshots': 'Snapshots folder'}
VIDEO_MODES = {'copy': 'Copy without re-encoding (-c copy)',
 'prores': 'ProRes 422 (MOV, CPU)',
 'dnxhr': 'DNxHR HQ (MOV, CPU)',
 'h264': 'H.264 CRF 16 (MP4, CPU)',
 'gpu-h264': 'H.264 on the GPU (MP4)',
 'gpu-hevc': 'HEVC on the GPU (MP4)'}
CONTAINERS = {'auto': 'Automatic (MP4 for H.264/HEVC, MPG for MPEG-2, MOV otherwise)',
 'same': 'Same as the file',
 'mp4': 'MP4',
 'mov': 'MOV (QuickTime)',
 'mkv': 'MKV (not every editor opens it)',
 'avi': 'AVI',
 'mxf': 'MXF',
 'm2ts': 'M2TS (AVCHD / MPEG-TS)',
 'ts': 'TS (MPEG-TS)',
 'mpg': 'MPG (MPEG-1/2 only)',
 'webm': 'WebM (VP8/VP9/AV1 only)'}
PROJECT_FORMATS = {'fcp7xml': 'FCP7 XML (Premiere Pro, DaVinci Resolve)',
 'fcpxml': 'FCPXML (Final Cut Pro, DaVinci Resolve)',
 'otio': 'OTIO · OpenTimelineIO (DaVinci Resolve and others)',
 'aaf': 'AAF (Avid, Pro Tools, Premiere Pro, DaVinci Resolve)'}
CHOICE_NAMES = {
    'hw_decode': {'auto': 'Automatic', 'off': 'Off (processor)'},
    'gpu_compute': {'auto': 'Automatic', 'off': 'Off (processor)'},
    'priority': {'normal': 'Normal', 'low': 'Low (gives way to the other programs)'},
    'pitch': {'keep': 'With pitch correction', 'speed': 'Without pitch correction'},
    'reference_eq': {'auto': 'Automatic (like the source audio)', 'off': 'Off'},
    'source_polarity': {'auto': 'Automatic (as the analysis detects it)', 'normal': 'Normal', 'inverted': 'Inverted'},
    'project_source_video': VIDEO_MODES,
    'project_reference_video': VIDEO_MODES,
    'project_source_container': CONTAINERS,
    'project_reference_container': CONTAINERS,
    'project_pip_corner': {'bottom-right': 'Bottom right', 'bottom-left': 'Bottom left', 'top-right': 'Top right', 'top-left': 'Top left'},
    'project_gpu': {'auto': 'Automatic (the first one that works)',
 'nvidia': 'NVIDIA (NVENC)',
 'amd': 'AMD (AMF)',
 'intel': 'Intel (Quick Sync)',
 'apple': 'Apple (VideoToolbox)'},
    'project_audio_format': {'wav': 'WAV (PCM)', 'aiff': 'AIFF (PCM)', 'aac': 'AAC (M4A)'},
    'project_format': PROJECT_FORMATS,
    'project_hz': {'44100': '44.1 kHz', '48000': '48 kHz', '96000': '96 kHz'},
    'project_bits': {'16': '16 bits', '24': '24 bits', '32': '32-bit floating point'},
    'bits': {'16': '16 bits', '24': '24 bits'},
    'bits_mkv': {'16': '16 bits', '24': '24 bits'},
    'flac_level': {'0': '0 (fastest)', '5': '5 (default)', '12': '12 (smallest)'},
    'flac_level_mkv': {'0': '0 (fastest)', '5': '5 (default)', '12': '12 (smallest)'},
    'ivtc': {'auto': 'Automatic', 'yes': 'Yes', 'no': 'No'},
}
DIALOGS = {'source': 'video',
 'reference': 'video',
 'analysis': 'analysis',
 'csv': 'save:.csv',
 'snapshots': 'folder',
 'mkv': 'save:.mkv',
 'audio': 'save:.wav',
 'project': 'folder',
 'subs_output': 'folder',
 'sub': 'sub',
 'reference_sub': 'sub'}
NAME_HINTS = {'analysis': 'empty = the one of this pair of videos',
 'project': 'empty = folder named after the format next to the reference',
 'subs_output': 'empty = next to the reference',
 'mkv': 'empty = <reference>.synced.a<track>.mkv',
 'audio': 'empty = automatic name next to the reference'}
# the help of the window where the program's own (that of the command line) does not fit the window
UI_HELP = {"analysis": "By default the saved analysis of this pair of videos is used. Choose another file here to use a"
                       " different one (for example, if you replaced the source video with another copy)"}
TRACKS = {'source_track': 'source', 'reference_track': 'reference'}
NO_BITRATE = ['wav', 'flac']
WITH_PIP = ['fcp7xml', 'fcpxml']
DIFF_KINDS = {'missing_from_source': 'Missing from the source',
 'extra_in_source': 'Extra in the source',
 'repeated_in_source': 'Repeated frames in the source',
 'replaced': 'Replaced material',
 'black_longer': 'Longer black in the reference',
 'black_shorter': 'Shorter black in the reference'}
SUB_LISTS = {'mkv_subs': 'mkv', 'srt_subs': 'srt'}
OUTPUTS = ['mkv',
 'audio',
 'subs_output',
 'project',
 'subs',
 'sub',
 'reference_sub',
 'external_subs_only',
 'analysis',
 'analysis_only',
 'mkv_subs',
 'srt_subs']


# when each option makes sense
DEPENDS = {
    "project_pip_size": lambda V: V.get("project_format") in WITH_PIP,
    "project_pip_corner": lambda V: V.get("project_format") in WITH_PIP,
    "project_gpu": lambda V: any(str(m).startswith("gpu") for m in (V.get("project_source_video"), V.get("project_reference_video"))),
    "project_gpu_quality": lambda V: any(str(m).startswith("gpu") for m in (V.get("project_source_video"), V.get("project_reference_video"))),
    "project_source_container": lambda V: V.get("project_source_video") == "copy",
    "project_reference_container": lambda V: V.get("project_reference_video") == "copy",
    "project_bits": lambda V: V.get("project_audio_format") != "aac",
    "project_bitrate": lambda V: V.get("project_audio_format") == "aac",
    "bitrate": lambda V: V.get("codec") not in NO_BITRATE,
    "bits": lambda V: V.get("codec") in NO_BITRATE,
    "bitrate_mkv": lambda V: V.get("codec_mkv") not in NO_BITRATE,
    "bits_mkv": lambda V: V.get("codec_mkv") in NO_BITRATE,
    "flac_level": lambda V: V.get("codec") == "flac",
    "flac_level_mkv": lambda V: V.get("codec_mkv") == "flac",
    "reference_track": lambda V: bool(V.get("waveform_sync")),
    "correct_drift": lambda V: bool(V.get("waveform_sync")),
}
EXPORT_MAIN = [e["d"] for e in EXPORTS]
# the bitrates offered for each codec (kb/s); the first entry of the list is the automatic one, with its value
BITRATES = {
    "ac3": [192, 224, 256, 320, 384, 448, 512, 576, 640],
    "eac3": [192, 256, 384, 448, 640, 768, 1024, 1536],
    "dts": [384, 512, 768, 1024, 1280, 1509],
    "aac": [96, 128, 160, 192, 256, 320, 384, 448, 512],
    "opus": [64, 96, 128, 160, 192, 256, 320, 384, 448, 510],
    "mp3": [128, 160, 192, 224, 256, 320],
}
BITRATE_CODEC = {"bitrate": "codec", "bitrate_mkv": "codec_mkv"}
# the audio format of each output (codec, bit depth, bitrate, FLAC level): it follows the source audio until
# one of them is chosen by hand
AUDIO_FORMATS = {"codec_mkv": ("codec_mkv", "bits_mkv", "bitrate_mkv", "flac_level_mkv"),
                 "codec": ("codec", "bits", "bitrate", "flac_level")}  # fmt: skip
FORMAT_OF = {d: k for k, ds in AUDIO_FORMATS.items() for d in ds}
# DTS is followed only when it is the conventional one (its core): DTS-HD (MA, HRA), DTS:X and DTS Express would
# lose quality written again as the DTS core, so WAV for them
CONVENTIONAL_DTS = ("DTS", "DTS-ES", "DTS 96/24")
SOURCE_CODECS = {"ac3": "ac3", "eac3": "eac3", "aac": "aac", "opus": "opus", "mp3": "mp3", "flac": "flac",
                 "pcm_s16le": "wav", "pcm_s24le": "wav", "pcm_s32le": "wav", "pcm_s16be": "wav", "pcm_s24be": "wav"}  # fmt: skip
# languages offered for the tracks of the MKV (ISO 639-2, as mkvmerge writes them); any other can be typed
LANGUAGE_CODES = ["und", "spa", "eng", "fre", "ger", "ita", "por", "cat", "baq", "glg", "jpn", "chi", "kor", "rus",
                  "dut", "swe", "nor", "dan", "fin", "pol", "cze", "hun", "gre", "tur", "ara", "heb", "hin", "tha",
                  "vie", "ind", "rum", "bul", "hrv", "srp", "slv", "slo", "ukr", "per", "lat", "zxx"]  # fmt: skip


CODEC_NAMES = {"h264": "H.264", "hevc": "HEVC", "mpeg2video": "MPEG-2", "av1": "AV1", "vc1": "VC-1", "subrip": "SRT",
               "ass": "ASS", "ssa": "SSA", "webvtt": "WebVTT", "mov_text": "Text", "hdmv_pgs_subtitle": "PGS",
               "dvd_subtitle": "VobSub", "dvb_subtitle": "DVB", "truehd": "TrueHD", "eac3": "E-AC3", "dts": "DTS"}  # fmt: skip


def codec_name(codec) -> str:
    """A codec as people know it (subrip -> SRT, dvd_subtitle -> VobSub...)."""
    c = str(codec or "")
    return CODEC_NAMES.get(c.lower(), c.upper())


def auto_bitrate(codec: str, channels) -> int | None:
    """The bitrate the program chooses by itself for this codec and channel count (as audio_export does)."""
    from ..output.audio_export import CODECS

    info = CODECS.get(codec) or {}
    br = info.get("br")
    if not br:
        return None
    n = max(1, int(channels or 2))
    if info.get("maxch"):
        n = min(n, info["maxch"])
    return br.get(n, br[max(k for k in br if k <= n)] if any(k <= n for k in br) else min(br.values()))
FORMAT_FOLDERS = {"fcp7xml": "FCP7XML", "fcpxml": "FCPXML", "otio": "OTIO", "aaf": "AAF"}
AUDIO_EXT = {"wav": ".wav", "flac": ".flac", "ac3": ".ac3", "eac3": ".eac3", "dts": ".dts", "aac": ".m4a", "opus": ".opus",
             "mp3": ".mp3"}  # fmt: skip


def kind_of(o: dict) -> str:
    """How the value of an option is stored (kindOf)."""
    if o.get("positional"):
        return "pos"
    if o.get("type") == "bool":
        return "bool"
    if o.get("repeatable"):
        return "list"
    if o.get("optional_value"):
        return "named"  # --mkv [path]
    if o.get("default") is None:
        return "toggle"
    return "value"


def _js_str(v) -> str:
    """The text of a default read from the program, as the command line and the saved settings keep it (true /
    false, numbers without a trailing .0)."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return "" if v is None else str(v)


def initial_value(o: dict):
    c = kind_of(o)
    if c == "pos":
        return ""
    if c == "bool":
        return bool(o.get("default"))
    if c == "list":
        return []
    if c in ("named", "toggle"):
        return {"on": False, "val": o["choices"][0] if o.get("choices") else ""}
    return _js_str(o.get("default"))


def split_sub(x: str):
    """'path[:lang][:forced]' → (path, lang, forced) (splitSub)."""
    m = re.match(r"^(.*?)(?::([a-zA-Z]{2,3}))?(?::(forced))?$", x, re.I)
    if not m:
        return x, "", False
    return m.group(1) or x, m.group(2) or "", bool(m.group(3))


def join_sub(path: str, lang: str, forced: bool) -> str:
    return path + (":" + lang if lang else "") + (":forced" if forced else "")


def q(s) -> str:
    """Quoted for the command line shown (trailing backslashes doubled inside quotes)."""
    s = str(s)
    if re.search(r'[\s"&|<>^]', s) or s == "":
        return '"' + re.sub(r"(\\+)$", r"\1\1", s.replace('"', '\\"')) + '"'
    return s


def file_name(p: str) -> str:
    return re.split(r"[\\/]", p)[-1]


class Options:
    """The values of the options (V), read from the program's own parser (data.program_options)."""

    def __init__(self, options: list):
        self.opts = {o["dest"]: o for o in options}
        for d, text in UI_HELP.items():
            if d in self.opts:
                self.opts[d] = {**self.opts[d], "help": T(text)}
        self.order = [o["dest"] for o in options]
        self.V = {d: initial_value(o) for d, o in self.opts.items()}
        self.V["subs_off"] = {"mkv": [], "srt": []}
        self.V["mkv_layout"] = {"order": [], "edit": {}}
        self.V["format_by_hand"] = []
        self.info = {"source": None, "reference": None}  # what data.probe read of each video
        self.has_analysis = False
        self.forced = None  # the forced subtitles of the analysis (the editor's S1: output/forced_subs), or None
        self.auto_project = None
        self.auto_names = {}  # the automatic file or folder last shown for each output (it follows the videos)

    # --- values
    def is_active(self, d: str) -> bool:
        f = DEPENDS.get(d)
        return f(self.V) if f else True

    def is_used(self, d: str) -> bool:
        o, v = self.opts[d], self.V[d]
        c = kind_of(o)
        if c == "bool":
            return v != bool(o.get("default"))
        if c == "value":
            return str(v) != _js_str(o.get("default"))
        if c in ("named", "toggle"):
            return bool(v["on"])
        if c == "list":
            return len(v) > 0
        return bool(v)

    def changed(self, d: str) -> bool:
        """A value different from the default (its ● and ↺)."""
        o = self.opts[d]
        return kind_of(o) == "value" and str(self.V[d]) != _js_str(o.get("default"))

    def set_value(self, d: str, val) -> None:
        c = kind_of(self.opts[d])
        if c in ("named", "toggle"):
            self.V[d]["val"] = val
            if val != "" and c == "toggle":
                self.V[d]["on"] = True
        else:
            self.V[d] = val

    def reset(self, d: str) -> None:
        self.V[d] = _js_str(self.opts[d].get("default"))

    def reset_all(self) -> None:
        """Back to the default values (keeps the two videos)."""
        a, n = self.V.get("source"), self.V.get("reference")
        for d in self.order:
            self.V[d] = initial_value(self.opts[d])
        self.V["subs_off"] = {"mkv": [], "srt": []}
        self.V["mkv_layout"] = {"order": [], "edit": {}}
        self.V["format_by_hand"] = []
        self.V["source"], self.V["reference"] = a, n

    def load(self, g: dict | None) -> None:
        """The values saved last time (loadSaved): only the known ones, of the same type."""
        V = self.V
        for k, v in (g or {}).items():
            if k in V and type(v) is type(V[k]):
                V[k] = copy.deepcopy(v)
        if "subs" in V:
            V["subs"] = False  # no longer chosen by hand
        if "external_subs_only" in V:
            V["external_subs_only"] = False
        so = V.get("subs_off")
        if not isinstance(so, dict) or not isinstance(so.get("mkv"), list) or not isinstance(so.get("srt"), list):
            V["subs_off"] = {"mkv": [], "srt": []}
        if not isinstance(V.get("format_by_hand"), list):
            V["format_by_hand"] = []
        lay = V.get("mkv_layout")
        if not isinstance(lay, dict) or not isinstance(lay.get("order"), list) or not isinstance(lay.get("edit"), dict):
            V["mkv_layout"] = {"order": [], "edit": {}}
        if not (g and g.get("pitch_default_keep")):
            V["pitch"] = "keep"
        V["pitch_default_keep"] = True
        if "priority" in V and not (g and g.get("priority_default_normal")):
            V["priority"] = "normal"
        V["priority_default_normal"] = True

    # --- subtitles of each output (all ticked unless unticked: V.subs_off keeps the unticked ones)
    def sub_items(self) -> list:
        out = []
        for s in (self.info.get("source") or {}).get("sub_tracks") or []:
            label = [T("Track {0}", s["n"]), s.get("language") or "", "«" + s["title"] + "»" if s.get("title") else "",
                     T("forced") if s.get("forced") else "", codec_name(s.get("codec"))]  # fmt: skip
            out.append({"key": f"s:{s['n']}", "id": f"s{s['n']}", "text": bool(s.get("text")), "label": " · ".join(x for x in label if x)})

        def files(d, c, extra):
            rows = [split_sub(x) for x in self.V.get(d) or []]
            for i, (p, lang, forced) in enumerate(r for r in rows if r[0].strip()):
                label = [T("File"), file_name(p), lang, T("forced") if forced else "", extra]
                out.append({"key": f"{c}:{p}", "id": f"{c}{i + 1}", "text": True, "label": " · ".join(x for x in label if x)})

        files("sub", "f", "")
        files("reference_sub", "t", T("already synced"))
        F = self.forced
        if F and F.get("origin"):  # the forced subtitles made in the editor (S1)
            o = F["origin"]
            src = T("reference track {0}", o.get("n")) if o.get("kind") == "track" else file_name(str(o.get("path") or ""))
            label = [T("Forced subtitles"), o.get("language") or "und", T("from {0}", src), T("made in the editor")]
            out.append({"key": "z:forced", "id": "z1", "text": True, "label": " · ".join(x for x in label if x)})
        return out

    def sub_choice(self, which: str):
        """The ones ticked as the program's list (s<n>, f<n>, t<n>); None when all are ticked."""
        items = [it for it in self.sub_items() if it["text"]]
        off = self.V["subs_off"].get(which) or []
        on = [it for it in items if it["key"] not in off]
        return None if len(on) == len(items) else ",".join(it["id"] for it in on)

    def sub_count(self, which: str) -> str:
        items = [it for it in self.sub_items() if it["text"]]
        off = self.V["subs_off"].get(which) or []
        return T("{0} of {1} subtitles", len([it for it in items if it["key"] not in off]), len(items)) if items else ""

    def toggle_sub(self, which: str, key: str, on: bool) -> None:
        off = [x for x in self.V["subs_off"].get(which) or [] if x != key]
        if not on:
            off.append(key)
        self.V["subs_off"][which] = off

    # --- the audio format of each output: by default the same as the source audio
    def chosen_by_hand(self, d: str) -> None:
        """An option of an output's audio format changed by hand: that output stops following the source."""
        k = FORMAT_OF.get(d)
        if k and k not in self.V["format_by_hand"]:
            self.V["format_by_hand"].append(k)

    def follow_source_audio(self) -> list:
        """The codec and bitrate (or bit depth) of the source audio track, for each output not chosen by hand:
        the same codec if the program can write it (DTS: only the conventional one), its bitrate (the nearest of
        the list), otherwise WAV 16 bits.
        Returns the options changed."""
        audio = (self.info.get("source") or {}).get("audio") or []
        try:
            a = audio[int(self.V.get("source_track") or 0)]
        except (ValueError, IndexError):
            return []
        changed = []
        for k, (codec_d, bits_d, rate_d, _level) in AUDIO_FORMATS.items():
            if k in self.V["format_by_hand"] or codec_d not in self.opts:
                continue
            name = str(a.get("codec") or "").lower()
            codec = SOURCE_CODECS.get(name, "wav")
            known = name in SOURCE_CODECS
            if name == "dts" and str(a.get("profile") or "") in CONVENTIONAL_DTS:
                codec, known = "dts", True
            new = {codec_d: codec}
            if bits_d in self.opts:
                new[bits_d] = "24" if known and codec in NO_BITRATE and (a.get("bits") or 16) > 16 else "16"
            if rate_d in self.opts:
                kb = round((a.get("bitrate") or 0) / 1000)
                rates = BITRATES.get(codec) or []
                if codec in NO_BITRATE or not kb or not rates:
                    new[rate_d] = {"on": False, "val": ""}
                else:
                    new[rate_d] = {"on": True, "val": f"{min(rates, key=lambda r: abs(r - kb))}k"}
            for d, v in new.items():
                if self.V.get(d) != v:
                    self.V[d] = v
                    changed.append(d)
        return changed

    # --- tracks of the MKV: the reference's, the synced audio and the synced subtitles, in order
    def mkv_items(self) -> list:
        """The tracks of the MKV in their order, each {id, kind, source, codec, name, lang, default, forced, on}.
        By default: reference video, synced audio, synced subtitles, reference audio, reference subtitles; the order and
        values changed by hand (V.mkv_layout) on top. The synced subtitles are ticked with subs_off['mkv']."""
        src, ref = self.info.get("source") or {}, self.info.get("reference") or {}
        items = []
        v = ref.get("video")
        if v:
            items.append({"id": "tv0", "kind": "Video", "source": False, "codec": codec_name(v.get("codec")),
                          "name": v.get("title") or "", "lang": v.get("language") or "und", "default": True, "forced": False})
        audio = src.get("audio") or []
        try:
            a = audio[int(self.V.get("source_track") or 0)]
        except (ValueError, IndexError):
            a = {}
        codec = self.V.get("codec_mkv") or "wav"
        given = self.V.get("audio_language")
        given = str(given.get("val") or "").strip() if isinstance(given, dict) and given.get("on") else ""
        items.append({"id": "sync", "kind": "Audio", "source": True, "codec": f"{codec.upper()} {a.get('channels') or ''}ch".strip(),
                      "name": a.get("title") or "Synced source", "lang": given or a.get("language") or "und",
                      "default": True, "forced": False})
        off = self.V["subs_off"].get("mkv") or []
        track = {s["n"]: s for s in src.get("sub_tracks") or []}
        for it in self.sub_items():
            if not it["text"]:
                continue
            s = track.get(int(it["key"][2:])) if it["key"].startswith("s:") else None
            if it["key"].startswith("z:"):  # (the forced subtitles made in the editor)
                o = (self.forced or {}).get("origin") or {}
                ext = str(o.get("path") or "").rsplit(".", 1)[-1] if o.get("kind") == "file" else o.get("codec")
                name, lang, forced, codec = T("Forced subtitles"), o.get("language") or "und", True, codec_name(ext)
            elif s is not None:
                name, lang, forced, codec = s.get("title") or "", s.get("language") or "und", bool(s.get("forced")), codec_name(s.get("codec"))
            else:
                path, lang, forced = split_sub(it["key"].split(":", 1)[1])
                name, codec = re.sub(r"\.[^.\\/]*$", "", file_name(path)), codec_name(path.rsplit(".", 1)[-1])
                lang = lang or "und"
            items.append({"id": it["id"], "kind": "Subtitles", "source": True, "codec": codec, "name": name, "lang": lang,
                          "default": False, "forced": forced, "on": it["key"] not in off, "sub_key": it["key"],
                          **({"editor": True} if it["key"].startswith("z:") else {})})
        for i, t in enumerate(ref.get("audio") or []):
            items.append({"id": f"ta{i}", "kind": "Audio", "source": False,
                          "codec": f"{codec_name(t.get('codec'))} {t.get('channels') or ''}ch".strip(),
                          "name": t.get("title") or "", "lang": t.get("language") or "und", "default": False, "forced": False})
        for i, t in enumerate(ref.get("sub_tracks") or []):
            items.append({"id": f"ts{i}", "kind": "Subtitles", "source": False, "codec": codec_name(t.get("codec")),
                          "name": t.get("title") or "", "lang": t.get("language") or "und",
                          "default": bool(t.get("default")), "forced": bool(t.get("forced"))})
        lay = self.V.get("mkv_layout") or {"order": [], "edit": {}}
        for it in items:
            it.setdefault("on", True)
            it.update({k: v for k, v in (lay["edit"].get(it["id"]) or {}).items() if k in ("name", "lang", "default", "forced", "on")})
        pos = {i: k for k, i in enumerate(lay["order"])}
        order = {it["id"]: k for k, it in enumerate(items)}  # (the default order)
        return sorted(items, key=lambda it: (0, pos[it["id"]]) if it["id"] in pos else (1, order[it["id"]]))

    def mkv_set(self, track_id: str, key: str, value) -> None:
        """A value of one track changed by hand (on, name, lang, default, forced)."""
        it = next((x for x in self.mkv_items() if x["id"] == track_id), None)
        if it is None:
            return
        if key == "on" and it.get("sub_key"):  # a synced subtitle: ticked like in the other outputs
            self.toggle_sub("mkv", it["sub_key"], bool(value))
            return
        self.V["mkv_layout"]["edit"].setdefault(track_id, {})[key] = value

    def mkv_move(self, ids: list) -> None:
        """The new order of the tracks (their ids)."""
        self.V["mkv_layout"]["order"] = list(ids)

    def mkv_reset(self) -> None:
        """Back to the default order and values (the synced subtitles all ticked)."""
        self.V["mkv_layout"] = {"order": [], "edit": {}}
        self.V["subs_off"]["mkv"] = []

    def mkv_tracks_arg(self) -> str | None:
        """--mkv-tracks for the program, or None when nothing was changed by hand."""
        lay = self.V.get("mkv_layout") or {}
        if not lay.get("order") and not lay.get("edit"):
            return None
        keys = ("on", "name", "lang", "default", "forced")
        return json.dumps([{"id": it["id"], **{k: it[k] for k in keys}} for it in self.mkv_items()], ensure_ascii=False)

    # --- export cards
    def export_summary(self, d: str) -> str:
        V = self.V

        def audio(codec, bits, bitrate):
            s = str(V.get(codec) or "").upper()
            if V.get(codec) in NO_BITRATE:
                return s + f" {V.get(bits)} bits"
            b = V.get(bitrate)
            return s + (f" {b['val']}" if b and b.get("on") else "")

        if d == "mkv":
            c = self.sub_count("mkv")
            return audio("codec_mkv", "bits_mkv", "bitrate_mkv") + (" · " + c if c else "")
        if d == "audio":
            return audio("codec", "bits", "bitrate")
        if d == "subs_output":
            c = self.sub_count("srt")
            return "SRT" + (" · " + c if c else "")
        if d == "project":
            name = (PROJECT_FORMATS.get(V.get("project_format")) or V.get("project_format") or "").split(" (")[0]
            return (T(name) + " · " + T("project only" if V.get("project_no_media") else "with its media")
                    + (" · " + T("with the audio effects") if V.get("project_effects") else ""))  # fmt: skip
        return ""

    def selected_exports(self) -> list:
        return [e["d"] for e in EXPORTS if e["d"] in self.opts and self.V[e["d"]]["on"]]

    def tab_options(self, i: int) -> list:
        if i < len(TABS):  # (those the program has: an older one may not have them all)
            return [d for d in TABS[i][1] if d in self.opts]
        placed = {d for t in TABS for d in t[1]} | {d for e in EXPORTS for d in e["opts"]} | set(ON_CARDS) | set(HIDDEN)
        return [d for d in self.order if d not in placed and not self.opts[d].get("positional")]

    def tab_names(self) -> list:
        names = [t[0] for t in TABS]
        if self.tab_options(len(TABS)):
            names.append("Other")
        return names

    def advanced_changed(self) -> bool:
        ds = [d for t in TABS for d in t[1]] + self.tab_options(len(TABS))
        return any(d in self.opts and self.is_used(d) for d in ds)

    # --- the project folder follows the format and the reference until it is changed by hand
    def auto_project_path(self, fmt: str) -> str:
        d = str(self.V.get("reference") or "").strip()
        i = max(d.rfind("\\"), d.rfind("/"))
        if not d or i < 0 or fmt not in FORMAT_FOLDERS:
            return ""
        return d[: i + 1] + FORMAT_FOLDERS[fmt] + d[i]

    def is_auto_path(self, v) -> bool:
        def strip(x):
            return re.sub(r"[\\/]+$", "", str(x or "").strip())

        v = strip(v)
        if v == "" or v == strip(self.auto_project):
            return True
        d = str(self.V.get("reference") or "").strip()
        i = max(d.rfind("\\"), d.rfind("/"))
        return i >= 0 and any(v == d[: i + 1] + n for n in FORMAT_FOLDERS.values())

    def update_project_path(self) -> bool:
        p = self.V.get("project")
        if not isinstance(p, dict):
            return False
        auto = self.auto_project_path(self.V.get("project_format"))
        if not auto or not self.is_auto_path(p["val"]):
            return False
        p["val"] = auto
        self.auto_project = auto
        return True

    # --- the files and folders of the outputs: their automatic ones are shown (and follow the reference, the format
    # and the audio language) until they are changed by hand
    def auto_name(self, d: str) -> str:
        t = str(self.V.get("reference") or "").strip()
        i = max(t.rfind("\\"), t.rfind("/"))
        if not t or i < 0:
            return ""
        folder, name = t[: i + 1], t[i + 1 :]
        stem = name[: name.rfind(".")] if "." in name else name
        if d == "project":
            return self.auto_project_path(self.V.get("project_format"))
        if d == "subs_output":
            return folder
        if d == "mkv":
            return folder + stem + ".synced." + self.track_name() + ".mkv"
        if d == "audio":
            return (folder + stem + ".synced.audio." + self.track_name() + "." + self.audio_language()
                    + AUDIO_EXT.get(self.V.get("codec"), ".wav"))  # fmt: skip
        return ""

    def track_name(self) -> str:
        """The source audio track in the automatic names: 'a<n>', counted from 1 (as the program does)."""
        try:
            return f"a{int(self.V.get('source_track') or 0) + 1}"
        except (TypeError, ValueError):
            return "a1"

    def _auto_mkv(self, v: str) -> bool:
        """The automatic MKV name with any track (or without one, as it was before)."""
        a = self.auto_name("mkv")
        base = a[: a.find(".synced.") + len(".synced")] if ".synced." in a else ""
        return bool(base) and re.fullmatch(re.escape(base) + r"(\.a\d+)?\.mkv", v) is not None

    def audio_language(self) -> str:
        """The language of the synced audio: the one given, else the source track's (as the program does)."""
        given = self.V.get("audio_language")
        given = str(given.get("val") or "").strip() if isinstance(given, dict) and given.get("on") else ""
        if given:
            return given
        audio = (self.info.get("source") or {}).get("audio") or []
        try:
            return audio[int(self.V.get("source_track") or 0)].get("language") or "und"
        except (ValueError, IndexError):
            return "und"

    def is_auto_name(self, d: str, v) -> bool:
        v = str(v or "").strip()
        if d == "project":
            return self.is_auto_path(v)
        if v == "" or v == self.auto_names.get(d) or v == self.auto_name(d):
            return True
        if d == "audio":  # (the automatic name with another track, language or format)
            a = self.auto_name(d)
            base = a[: a.find(".synced.audio.") + len(".synced.audio.")] if ".synced.audio." in a else ""
            rest = v[len(base) :] if base and v.startswith(base) else None
            return rest is not None and re.fullmatch(r"(a\d+\.)?[^.\\/]+\.[A-Za-z0-9]+", rest) is not None
        if d == "mkv":
            return self._auto_mkv(v)
        return False

    def update_auto_names(self) -> list:
        """The outputs whose file or folder is still the automatic one: shown with the current one. Returns
        those changed."""
        changed = []
        for d in ("mkv", "audio", "subs_output", "project"):
            p = self.V.get(d)
            if not isinstance(p, dict):
                continue
            auto = self.auto_name(d)
            if not auto or not self.is_auto_name(d, p["val"]):
                continue
            self.auto_names[d] = auto
            if d == "project":
                self.auto_project = auto
            if p["val"] != auto:
                p["val"] = auto
                changed.append(d)
        return changed

    def video_changed(self, d: str) -> list:
        """A new video: its audio track (and, for the source, the audio language) back to the default, and the
        saved analysis chosen by hand forgotten. Returns the options put back (for the message)."""
        back = []
        k = d + "_track"
        if k in self.opts and self.V[k] != initial_value(self.opts[k]):
            self.V[k] = initial_value(self.opts[k])
            back.append(k)
        if d == "source" and "audio_language" in self.opts:
            self.V["audio_language"] = initial_value(self.opts["audio_language"])
        if "mkv_layout" in self.V:  # (other videos, other tracks)
            self.V["mkv_layout"] = {"order": [], "edit": {}}
        if d == "source":  # (the audio format follows the new source audio again)
            self.V["format_by_hand"] = []
        a = self.V.get("analysis")
        if a and (a["on"] or str(a["val"]).strip()):
            self.V["analysis"] = {"on": False, "val": ""}
        return back

    def forget_output_names(self) -> list:
        """A new reference: the files and folders of the outputs back to their automatic ones (next to the new
        reference), so that nothing is written where the previous film's went. Returns the options changed."""
        back = []
        for d in ("mkv", "audio", "subs_output", "project"):
            v = self.V.get(d)
            if isinstance(v, dict) and str(v.get("val") or "").strip():
                v["val"] = ""
                back.append(d)
        return back

    def audio_tracks(self) -> tuple:
        """The source and reference audio tracks chosen (each pair of tracks has its own analysis)."""

        def track(d):
            try:
                return int(self.V.get(d) or 0)
            except (TypeError, ValueError):
                return 0

        return track("source_track"), track("reference_track")

    def analysis_path(self) -> str:
        a = self.V.get("analysis")
        return (a["val"] if a and a["on"] and a["val"] else "") or ""

    # --- the command (build): mode "analyse" = analysis only; "export" = the outputs chosen
    def build(self, mode: str):
        args, errors = [], []
        V = self.V
        chosen = [] if mode == "analyse" else self.selected_exports()
        unused = {d for e in EXPORTS if e["d"] not in chosen for d in e["opts"]}
        for d in ("source", "reference"):
            if not V.get(d):
                errors.append(T("The source version is missing" if d == "source" else "The reference version is missing"))
            else:
                args.append(V[d])
        for d in self.order:
            o = self.opts[d]
            if o.get("positional") or not self.is_active(d) or not self.is_used(d):
                continue
            if mode == "analyse" and d in OUTPUTS:
                continue
            if d in unused or d in ("analysis", "analysis_only") or d in SUB_LISTS:
                continue
            v, c = V[d], kind_of(o)
            label = T(LABELS.get(d, d))
            if c == "bool":
                args.append(o["flag"])
            elif c == "value":
                if str(v).strip() == "":
                    errors.append(T("{0}: empty", label))
                else:
                    args += [o["flag"], str(v).strip()]
            elif c == "toggle":
                if str(v["val"]).strip() == "":
                    errors.append(T("{0}: the value is missing", label))
                else:
                    args += [o["flag"], str(v["val"]).strip()]
            elif c == "named":
                args.append(o["flag"])
                if str(v["val"]).strip():
                    args.append(str(v["val"]).strip())
            elif c == "list":
                for x in v:
                    if split_sub(x)[0].strip():
                        args += [o["flag"], x]
        for d, which in SUB_LISTS.items():
            if d not in self.opts or ("mkv" if d == "mkv_subs" else "subs_output") not in chosen:
                continue
            c = self.sub_choice(which)
            if c is not None:
                args += [self.opts[d]["flag"], c]
        if "mkv" in chosen and "mkv_tracks" in self.opts:
            t = self.mkv_tracks_arg()
            if t is not None:
                args += [self.opts["mkv_tracks"]["flag"], t]
        if mode == "analyse":
            args.append(self.opts["analysis_only"]["flag"])
        elif self.has_analysis:
            args.append(self.opts["analysis"]["flag"])
            a = V["analysis"]
            if a["on"] and str(a["val"]).strip():
                args.append(str(a["val"]).strip())
        if mode == "export" and not self.selected_exports():
            errors.append(T("Choose at least one output"))
        return args, errors
