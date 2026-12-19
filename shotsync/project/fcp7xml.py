"""Final Cut Pro 7 XML (XMEML) project export and the shared project model used by the other formats."""

from __future__ import annotations

import argparse
import math
from pathlib import Path

from .. import state
from ..audio.extraction import audio_info
from ..audio.sync import AudioSegment
from ..i18n import _t
from ..log import log
from ..utils import diff_label, duration
from ..video.reader import Video
from . import effects as fxmod
from .aaf import write_aaf
from .fcpxml import write_fcpxml
from .media import (
    PROJECT_FORMATS,
    _editor_par,
    _fcp_aspect,
    _rate,
    _url,
    _video_info,
    _xml_escape,
)
from .otio import write_otio

LEVEL_MAX = 6.0  # dB: the most some editors accept as clip level when importing an XML
# the crossfade of each curve (audio/fadecurve) among the editors' audio transitions (the others: constant power)
TRANSITIONS = {"power": ("Cross Fade (+3dB)", "KGAudioTransCrossFade3dB"),
               "gain": ("Cross Fade (0dB)", "KGAudioTransCrossFade0dB")}  # fmt: skip


def export_project(
    base: Path,
    segs: list,
    diffs: list,
    segments: list,
    source: Video,
    reference: Video,
    args: argparse.Namespace,
    media: dict,
    final: Path,
    reference_gain: float,
    reference_gaps_report=(),
    speed_factor: float = 1.0,
):
    """Creates <base>.xml (Final Cut Pro 7 XML format, XMEML, for video editing applications).

    Project tracks:
      V2: source video, one clip per segment, placed at its offset, as picture-in-picture (small, in a corner) over the reference, to check the cuts.
      V1: reference video.
      A1..: the source audio (speed already corrected) cut into the plan ranges, each placed at its delay. This is what gets edited.
      next: the reference audio only in the gaps.
      last (disabled): the final built audio, as an exact reference.
    Markers: each difference, each offset change and the ranges not validated by both methods.

    Note: the editor places clips on whole frames; the exact delay (to the ms) is in the final WAV. The
    maximum difference is half a frame (~21 ms at 23.976 fps)."""
    fps = reference.fps
    tb, ntsc = _rate(fps)
    rate = f"<rate><timebase>{tb}</timebase><ntsc>{'TRUE' if ntsc else 'FALSE'}</ntsc></rate>"
    F = lambda seg: int(round(seg * fps))
    total = len(reference)
    source_audio_file, reference_video_file, reference_audio_file = (
        media["source_audio"],
        media["reference_video"],
        media["reference_audio"],
    )
    source_video_file, src_media_fps = media["source_video"], media["source_fps"]
    # If a media file is missing (no media generated), it is described with its original
    exists = lambda f: Path(f).exists()
    c_src = (
        audio_info(source_audio_file, 0)[1]
        if exists(source_audio_file)
        else audio_info(source.path, args.source_track)[1]
    )
    # the project reference audio ALWAYS has the same channels and the same layout as the source audio (it is
    # exported that way); so does the sequence. Reference audio from another export with other channels cannot be
    # used.
    c_ref = c_src
    if exists(reference_audio_file) and audio_info(reference_audio_file, 0)[1] != c_src:
        raise RuntimeError(
            _t(
                "the reference audio in the folder ({0}) has {1} channels and the source audio {2}: export the media again (without --project-no-media)"
            ).format(Path(reference_audio_file).name, audio_info(reference_audio_file, 0)[1], c_src)
        )
    ref_info = _video_info(reference_video_file if exists(reference_video_file) else reference.path)
    src_info = _video_info(source_video_file if exists(source_video_file) else source.path)
    source_audio_frames = F(
        duration(source_audio_file) if exists(source_audio_file) else duration(source.path) * speed_factor
    )
    src_video_dur = (
        duration(source_video_file) if exists(source_video_file) else duration(source.path) * speed_factor
    )

    def rate_of(f):
        t, n = _rate(f)
        return f"<rate><timebase>{t}</timebase><ntsc>{'TRUE' if n else 'FALSE'}</ntsc></rate>"

    TC = "<string>00:00:00:00</string><frame>0</frame><displayformat>NDF</displayformat>"
    ids, defined = [0], set()
    bits_xml = args.project_bits if args.project_audio_format != "aac" else 16

    def new_id():
        ids[0] += 1
        return f"clipitem-{ids[0]}"

    def file_entry(fid, path: Path, dur, rate_f, media):
        """The first time, the complete file; afterwards, only the reference (as the format requires)."""
        if fid in defined:
            return f'<file id="{fid}"/>'
        defined.add(fid)
        return (
            f'<file id="{fid}"><name>{_xml_escape(Path(path).name)}</name><pathurl>{_url(path)}</pathurl>'
            f"{rate_f}<duration>{dur}</duration><timecode>{rate_f}{TC}</timecode><media>{media}</media></file>"
        )

    def audio_media(channels: int):
        sc = (
            f"<samplecharacteristics><depth>{bits_xml}</depth><samplerate>{args.project_hz}"
            f"</samplerate></samplecharacteristics>"
        )
        if channels == 2:  # as the format describes it: one block per channel, left and right
            return "".join(
                f"<audio>{sc}<channelcount>1</channelcount><layout>stereo</layout><audiochannel>"
                f"<sourcechannel>{i}</sourcechannel><channellabel>{side}</channellabel>"
                f"</audiochannel></audio>"
                for i, side in ((1, "left"), (2, "right"))
            )
        # 5.1 (and the rest): a single block with all its channels
        return f"<audio>{sc}<channelcount>{channels}</channelcount></audio>"

    def video_media(inf, rate_f):
        w, h, par, anamorphic = _fcp_aspect(inf)
        return (
            f"<video><samplecharacteristics>{rate_f}<width>{w}</width><height>{h}</height>"
            f"<anamorphic>{'TRUE' if anamorphic else 'FALSE'}</anamorphic><pixelaspectratio>{par}</pixelaspectratio>"
            f"<fielddominance>{inf['field_order']}</fielddominance></samplecharacteristics></video>"
        )

    capped = []  # (the levels over +6 dB: some editors do not accept more as clip level when importing an XML)

    def level(g_db):
        if g_db is None or abs(g_db) <= 0.05:
            return ""
        if g_db > LEVEL_MAX:
            capped.append(g_db)
            g_db = LEVEL_MAX
        return (
            "<filter><effect><name>Audio Levels</name><effectid>audiolevels</effectid>"
            "<effectcategory>audiolevels</effectcategory><effecttype>audiolevels</effecttype>"
            '<mediatype>audio</mediatype><parameter authoringApp="PremierePro"><parameterid>level</parameterid>'
            "<name>Level</name><valuemin>0</valuemin><valuemax>3.98109</valuemax>"
            f"<value>{10 ** (min(g_db, 12.0) / 20):.6f}</value></parameter></effect></filter>"
        )

    audio_tracks = []
    OUTPUTS_51 = [False]
    # the sequence always has the channels of the source audio: mono 1, stereo 2, 5.1 6...; the reference audio
    # has those same channels and the same layout
    N_OUTPUTS = max(1, int(c_src))
    # time units per second of the fine positions (pproTicks; editors that do not use them ignore them)
    TICKS = 254016000000

    def ticks(t_in, frames):
        """Exact in and out points (finer than a frame), in the pproTicks format."""
        if t_in is None:
            return ""
        a = int(round(t_in * TICKS))
        return f"<pproTicksIn>{a}</pproTicksIn><pproTicksOut>{a + int(round(frames / fps * TICKS))}</pproTicksOut>"

    REFERENCE, SOURCE = "Caribbean", "Iris"  # timeline colours (label names of the format)

    def label(color):
        return f"<labels><label2>{color}</label2></labels>"

    def link_entry(ref, kind: str, track: int, index):
        return (
            f"<link><linkclipref>{ref}</linkclipref><mediatype>{kind}</mediatype><trackindex>{track}</trackindex>"
            f"<clipindex>{index}</clipindex>"
            + ("<groupindex>1</groupindex>" if kind == "audio" else "")
            + "</link>"
        )

    def comment_entry(nm, path: Path):
        """The clip is named after its file (so the editor names the media after the file and not after the
        first clip); what the clip describes (segment, offset...) goes in its comment."""
        return (
            ""
            if nm == Path(path).name
            else f"<comments><clipcommenta>{_xml_escape(nm)}</clipcommenta></comments>"
        )

    def clip_marks(kind, start, end, src):
        """The editor's markers of the clips that fall in this clip item, at their frame in its media."""
        out = ""
        for m in state.run.clip_markers:
            f = F(m["t"])
            if m["kind"] == kind and start <= f < end:
                out += (
                    f"<marker><name>{_xml_escape(m.get('text') or _t('Marker'))}</name>"
                    f"<comment>{_xml_escape(_t('Clip marker of the editor'))}</comment>"
                    f"<in>{src + f - start}</in><out>-1</out></marker>"
                )
        return out

    def add_audio(
        fid,
        path: Path,
        dur_frames,
        channels: int,
        chunks,
        color,
        enabled=True,
        max_channels=None,
        ids=None,
        extra=None,
        fxs=None,
    ):
        """Tracks of an audio file. A stereo file goes on two tracks joined as 'Stereo' (left and right
        channels linked); with more channels, one mono track per channel, also linked. ranges: (start,
        end, in point, name, gain dB). ids/extra: identifiers already reserved and extra links (with its
        video) for each range. fxs: the effects of each range (project/effects: level, fades, the crossfade
        with the previous one of the track, extended under the other track). Returns, per range, the list of
        (id, track, clip number in the track)."""
        if not chunks:
            return []
        used = channels if max_channels is None else min(channels, max_channels)
        stereo = channels == 2 and used == 2
        is_51 = channels == 6 and used == 6  # 5.1: six expanded "5.1" tracks, one per channel
        if is_51:
            OUTPUTS_51[0] = True
        first_track = len(audio_tracks) + 1
        bodies = [[] for _ in range(used)]

        def fade(a, b, align, curve="power"):
            name, effect = TRANSITIONS.get(curve, TRANSITIONS["power"])
            for k in range(used):
                bodies[k].append(
                    f"<transitionitem>{rate}<start>{a}</start><end>{b}</end>"
                    f"<alignment>{align}</alignment><effect><name>{name}</name>"
                    f"<effectid>{effect}</effectid><effectcategory>audiotransition</effectcategory>"
                    "<effecttype>transition</effecttype><mediatype>audio</mediatype></effect></transitionitem>"
                )

        result = []
        last_end = 0
        for j, (start, end, src, nm, g, *exact) in enumerate(chunks, 1):
            fx = fxs[j - 1] if fxs else None
            fade_in = fade_out = 0
            if fx:  # (the effects: level, fades, the crossfade with the other track and with the previous clip)
                g = fx["gain_db"]
                e_in = min(int(round(fx["ext_in"] * fps)), src, max(start - last_end, 0))
                e_out = min(int(round(fx["ext_out"] * fps)), max(dur_frames - (src + end - start), 0))
                start, src, end = start - e_in, src - e_in, end + e_out
                if exact:
                    exact = [exact[0] - e_in / fps]
                frames = lambda s: max(1, int(round(s * fps))) if s > 0 else 0  # noqa: E731
                fade_in, fade_out = min(frames(fx["fade_in"]), end - start), min(frames(fx["fade_out"]), end - start)
                if fx["x_in"]:  # (a transition with the previous clip of this track, over the cut)
                    pre, post = int(round(fx["x_in"][0] * fps)), int(round(fx["x_in"][1] * fps))
                    if pre + post == 0:
                        post = 1
                    fade(start - pre, start + post, "center" if pre and post else ("end" if pre else "start"),
                         fx["x_in"][2])  # fmt: skip
            if fade_in:
                fade(start, start + fade_in, "start-black", fx["fade_in_curve"])
            idc = ids[j - 1] if ids else [new_id() for _ in range(used)]
            members = [(idc[k], first_track + k, j) for k in range(used)]
            result.append(members)
            links = "".join(link_entry(r, "audio", pi, ci) for r, pi, ci in members) if used > 1 else ""
            links = (extra[j - 1] if extra and extra[j - 1] else "") + links
            for k in range(used):
                bodies[k].append(
                    f'<clipitem id="{idc[k]}" premiereChannelType="{"5.1" if is_51 else "stereo" if stereo else "mono"}">'
                    f"<masterclipid>masterclip-{fid}</masterclipid>"
                    f"<name>{_xml_escape(Path(path).name)}</name><enabled>TRUE</enabled><duration>{dur_frames}</duration>{rate}"
                    f"<start>{start}</start><end>{end}</end><in>{src}</in><out>{src + end - start}</out>"
                    f"{ticks(exact[0] if exact else None, end - start)}"
                    f"{file_entry(fid, path, dur_frames, rate, audio_media(channels))}"
                    f"<sourcetrack><mediatype>audio</mediatype><trackindex>{k + 1}</trackindex></sourcetrack>"
                    f"{level(g)}{links}{label(color)}{comment_entry(nm, path)}"
                    f"{clip_marks('audio', start, end, src) if fid == 'f_ant' and k == 0 else ''}</clipitem>"
                )
            if fade_out:
                fade(end - fade_out, end, "end-black", fx["fade_out_curve"])
            last_end = end
        for k in range(used):
            if is_51:
                attrs = (
                    f' hardpan="TRUE" currentExplodedTrackIndex="{k}" totalExplodedTrackCount="6"'
                    f' premiereTrackType="5.1"'
                )
                out = k + 1
            elif stereo:
                attrs = (
                    f' currentExplodedTrackIndex="{k}" totalExplodedTrackCount="2" premiereTrackType="Stereo"'
                )
                out = k % 2 + 1
            else:
                # mono, or any other channel count (3, 4, 5, 8...): one mono track per channel. Some editors
                # need both expanded-track labels in mono too: without them they import the track empty, with
                # no clips
                attrs = ' currentExplodedTrackIndex="0" totalExplodedTrackCount="1" premiereTrackType="Mono"'
                out = 1
            audio_tracks.append(
                f"<track{attrs}>{''.join(bodies[k])}<enabled>{'TRUE' if enabled else 'FALSE'}"
                f"</enabled><locked>FALSE</locked><outputchannelindex>{out}"
                f"</outputchannelindex></track>"
            )
        return result

    # the audio effects (--project-effects): the levels, fades and crossfades of the final audio (project/effects);
    # without it, none: the project is for a professional editor, where they are made there
    fx = None
    if getattr(args, "project_effects", False) and state.run.mix_plan:
        fx = fxmod.Effects(state.run.mix_plan, 0.5 / fps)
        log.info(_t("  audio effects in the project: levels, fades and crossfades (not the equalization)"))
    # contiguous source audio clips with the same offset (±2 ms): a single clip (e.g. credits covered by audio
    # continuity, which play continuously); with the effects, not if their levels differ or a fade is between them
    merged = []
    for sg in sorted(segs, key=lambda g: g.start):
        same = merged and abs(sg.start - merged[-1].end) < 1e-6 and abs(sg.A - merged[-1].A) <= 1e-6
        if same and fx is not None:
            same = (float(getattr(sg, "gain_db", 0) or 0) == float(getattr(merged[-1], "gain_db", 0) or 0)
                    and not getattr(sg, "fade_in", None) and not getattr(merged[-1], "fade_out", None))  # fmt: skip
        if same:
            merged[-1] = AudioSegment(merged[-1].start, sg.end, merged[-1].A, gain_db=merged[-1].gain_db,
                                      fade_out=getattr(sg, "fade_out", None), fade_in=merged[-1].fade_in)  # fmt: skip
        else:
            merged.append(AudioSegment(sg.start, sg.end, sg.A, gain_db=float(getattr(sg, "gain_db", 0) or 0),
                                       fade_in=getattr(sg, "fade_in", None), fade_out=getattr(sg, "fade_out", None)))  # fmt: skip

    # plan blocks in frames
    blocks, pos = [], 0
    for sg in merged:
        # without going past where the source audio exists: the frame that would start before its beginning
        # (or end after its end) is left for the reference audio of the unmatched range
        i0 = max(F(sg.start), pos, math.ceil(sg.A * fps - 1e-9))
        i1 = min(F(sg.end), total, math.floor(sg.A * fps + source_audio_frames + 1e-9))
        if i1 <= i0:
            continue
        if i0 > pos:
            blocks.append((pos, i0, None))
        blocks.append((i0, i1, sg.A))
        pos = i1
    if pos < total:
        blocks.append((pos, total, None))

    # the ranges without source audio where the reference audio is used: not the ones left silent in the editor
    silent = sorted((F(a), F(b)) for a, b in state.run.blank_ranges)
    reference_ranges = []
    for i0, i1, A in blocks:
        if A is not None:
            continue
        p = i0
        for s0, s1 in silent:
            s0, s1 = max(s0, p), min(s1, i1)
            if s1 <= s0:
                continue
            if s0 > p:
                reference_ranges.append((p, s0))
            p = s1
        if i1 > p:
            reference_ranges.append((p, i1))
    # the reference audio clips moved in the editor (audio/refpieces): cut where it cut them, each one from its
    # shifted in point (D: its offset, s)
    from ..audio import refpieces

    ref_offsets = [{"a": float(e["a"]) * fps, "b": float(e["b"]) * fps, "D": float(e["D"])} for e in state.run.gap_offsets]
    reference_ranges = [
        (int(round(p)), int(round(q)), D)
        for p, q, D in refpieces.split(reference_ranges, [float(c) * fps for c in state.run.ref_cuts], ref_offsets)
        if int(round(q)) > int(round(p))
    ]

    def ref_in(i0, D):
        """The in point (frames) of a reference audio clip at sequence frame i0 with offset D; and where it can
        start (before the start of the reference audio there is nothing)."""
        src = i0 - int(round(D * fps))
        return (i0 - src, 0) if src < 0 else (i0, src)

    # source video clips (V2): one per segment; computed first to link them with their audio
    W, H = ref_info["display_width"] or ref_info["width"], ref_info["height"]
    wa, ha = src_info["display_width"] or src_info["width"], src_info["height"]
    source_clips = []

    def entry_point(x):
        """x: position (in source frames, with decimals) that the editor must show on the first frame of the
        clip. Returns the exact in point (s, in ticks) and one in sequence frames that falls within the
        same frame (in case the ticks are ignored)."""
        t_in = x / source.fps * speed_factor
        goal_value = math.floor(t_in * src_media_fps)
        src = math.ceil(goal_value * fps / src_media_fps - 1e-9)
        if src / fps * src_media_fps >= goal_value + 1 - 1e-9:
            src = int(round(t_in * fps))
        return t_in, src

    for k, t in enumerate(segments, 1):
        n0, n1 = t.n(t.a0), min(t.n(t.a1) + 1, total)
        # Exact in point: the centre of the first frame of the segment (a0), so the editor shows exactly that
        # frame on the first frame of the clip, however it rounds. With the source at another frame rate (25
        # vs 23.976) a whole sequence frame may fall between two of its frames: that is why it is also given
        # in ticks (finer than a frame).
        x = t.a0 + 0.5
        if n0 < 0:
            x, n0 = x - n0 / state.run.ratio, 0
        if n1 > n0:
            t_in, src = entry_point(x)
            source_clips.append(
                dict(
                    id=new_id(),
                    n0=n0,
                    n1=n1,
                    src=src,
                    t_in=t_in,
                    audio=None,
                    segment=k,
                    name=_t("Source · segment {0} ({1:+.3f} s)").format(k, t.offset_frames / fps),
                )
            )
    # several picture ranges within ONE source audio clip (credits matched in pieces over continuous music): a
    # single source clip, continuous from the first one and with its offset
    for i0, i1, A in blocks:
        if A is None:
            continue
        group = [c for c in source_clips if min(c["n1"], i1) - max(c["n0"], i0) > 0.5 * (c["n1"] - c["n0"])]
        if len(group) < 2:
            continue
        # merged in pairs: the next one is absorbed into the previous one if they have the same video offset
        # (±1.5 frames): between them there is only different material of the same length
        cur = group[0]
        for c in group[1:]:
            same = (
                abs(segments[c["segment"] - 1].offset_frames - segments[cur["segment"] - 1].offset_frames)
                <= 1.5
            )
            if same:
                cur["n1"] = c["n1"]
                source_clips.remove(c)
            else:
                cur = c
    segment_span = {}
    for c in source_clips:
        a_, b_ = segment_span.get(c["segment"], (c["n0"], c["n1"]))
        segment_span[c["segment"]] = (min(a_, c["n0"]), max(b_, c["n1"]))

    # source audio, each range with its delay
    chunks = []
    for i0, i1, A in blocks:
        if A is None:
            continue
        src = i0 - F(A)
        if i0 / fps - A < 0:
            # the source audio has not started yet: the clip starts on the first frame where it is already
            # playing
            i0 = math.ceil((A * fps) - 1e-9)
            src = 0
        if i1 > i0:
            # exact in point in the source audio (to the ms, not rounded to frames): t_source = t_reference - A
            chunks.append((i0, i1, src, A, None, i0 / fps - A))
    # each source audio range with the video segment it overlaps most (and each segment with only one)
    pairing = {}
    for j, (i0, i1, *_r) in enumerate(chunks):
        overlap = [(min(i1, b_) - max(i0, a_), k) for k, (a_, b_) in segment_span.items()]
        best, k = max(overlap, default=(0, None))
        if k is None or best <= 0:
            continue
        prev_item = next((jj for jj, kk in pairing.items() if kk == k), None)
        if prev_item is None:
            pairing[j] = k
        else:
            p0, p1 = chunks[prev_item][0], chunks[prev_item][1]
            a_, b_ = segment_span[k]
            if best > min(p1, b_) - max(p0, a_):
                del pairing[prev_item]
                pairing[j] = k
    chunks = [
        (
            i0,
            i1,
            src,
            (
                _t("Source · segment {0} ({1:+.3f} s)").format(pairing[j], A)
                if j in pairing
                else _t("Source ({0:+.3f} s)").format(A)
            ),
            g,
            t_in,
        )
        for j, (i0, i1, src, A, g, t_in) in enumerate(chunks)
    ]
    clip_v2 = {c["id"]: index for index, c in enumerate(source_clips, 1)}  # clip number within V2
    shots_of = {}
    for c in source_clips:
        shots_of.setdefault(c["segment"], []).append(c)
    src_used = c_src if c_src else 1
    src_ids = [[new_id() for _ in range(src_used)] for _ in chunks]
    src_links = []
    for j in range(len(chunks)):
        k = pairing.get(j)
        src_links.append(
            "".join(link_entry(c["id"], "video", 2, clip_v2[c["id"]]) for c in shots_of.get(k, []))
            if k is not None
            else ""
        )

    def audio_kind(n):
        return {1: _t("mono (1 track)"), 2: _t("stereo (2 tracks)"), 6: _t("5.1 (6 tracks)")}.get(
            n, _t("{0} channels (one mono track per channel)").format(n)
        )

    log.info(
        _t("  audio in the project: reference audio {0} · source audio {1}").format(
            audio_kind(c_ref), audio_kind(c_src)
        )
    )
    # A1: the full reference audio (to compare the waveform)
    add_audio(
        "f_audio_destino",
        reference_audio_file,
        total,
        c_ref,
        [(0, total, 0, _t("Full reference audio"), None)],
        REFERENCE,
    )
    # the effects of each clip (none without --project-effects)
    src_fx = [fx.clip(i0 / fps, i1 / fps, "source") if fx else None for i0, i1, *_r in chunks]
    gap_items = [
        (ref_in(i0, D)[0], i1, ref_in(i0, D)[1], _t("Reference · unmatched range {0} ({1:.2f} s)").format(n, (i1 - i0) / fps), None)
        for n, (i0, i1, D) in enumerate(reference_ranges, 1)
        if ref_in(i0, D)[0] < i1
    ]  # fmt: skip
    gap_fx = [fx.clip(a / fps, b / fps, "reference") if fx else None for a, b, *_r in gap_items]
    # A2: the source audio by segments, linked to its video
    src_members = add_audio(
        "f_ant", source_audio_file, source_audio_frames, c_src, chunks, SOURCE, ids=src_ids, extra=src_links,
        fxs=src_fx if fx else None,
    )  # fmt: skip
    for j, k in pairing.items():
        for c in shots_of.get(k, []):
            c["audio"] = src_members[j]
    # A3: the reference audio only in the gaps (at its original level, or with its effects)
    if not args.silent_gaps:
        add_audio("f_audio_destino", reference_audio_file, total, c_ref, gap_items, REFERENCE, fxs=gap_fx if fx else None)
    if capped:
        log.warning(
            _t("  WARNING: {0} audio clips need more than +{1:.0f} dB (up to +{2:.1f} dB), but some editors only accept +{1:.0f} dB as "
               "clip level: they are set to +{1:.0f} dB; raise the rest in the editor").format(len(capped) // max(1, c_src), LEVEL_MAX, max(capped))
        )  # fmt: skip

    # video: V1 the whole reference; V2 the source, one clip per segment.
    # Picture-in-picture: the source, opaque and small, in a corner over the reference. The editor applies the
    # scale to the file pixels; some editors do not apply the pixel aspect ratio of MPEG-2 video, neither in
    # MP4 nor in MPG (they treat it as square pixels): there a Distort with that ratio is added, as would be
    # done by hand.
    par = _editor_par(src_info)
    distort = abs(par - 1) > 0.01 and src_info["codec"] in ("mpeg2video", "mpeg1video")
    width_px, height_px = src_info["width"] or wa, src_info["height"] or ha  # file pixels
    pip_width = W * args.project_pip_size / 100.0  # on-screen width (px)
    scale = 100.0 * pip_width / (width_px * par) if width_px else 100.0
    pip_height = height_px * scale / 100.0
    margin = 0.03 * H
    cx = W - margin - pip_width / 2 if "right" in args.project_pip_corner else margin + pip_width / 2
    cy = H - margin - pip_height / 2 if "bottom" in args.project_pip_corner else margin + pip_height / 2
    # the centre, in the XML: offset from the centre of the screen in fractions of the size of the file itself
    # as the editor sees it (e.g. 0.308 in a 720 px SD video = 222 px to the right). If the editor applies the
    # pixel aspect ratio (e.g. an anamorphic H.264), the width it sees is that of the corrected image (width ×
    # ratio); for MPEG-2 it does not apply it (square pixels)
    seen_width = width_px * (1.0 if distort else par)
    horiz, vert = (cx - W / 2) / seen_width, (cy - H / 2) / height_px
    src_effects = (
        "<filter><effect><name>Basic Motion</name><effectid>basic</effectid>"
        "<effectcategory>motion</effectcategory><effecttype>motion</effecttype><mediatype>video</mediatype>"
        '<parameter authoringApp="PremierePro"><parameterid>scale</parameterid><name>Scale</name>'
        f"<valuemin>0</valuemin><valuemax>1000</valuemax><value>{scale:.2f}</value></parameter>"
        '<parameter authoringApp="PremierePro"><parameterid>center</parameterid><name>Center</name>'
        f"<value><horiz>{horiz:.6f}</horiz><vert>{vert:.6f}</vert></value></parameter>"
        "</effect></filter>"
    )
    if distort:
        src_effects += (
            "<filter><effect><name>Distort</name><effectid>deformation</effectid>"
            "<effectcategory>motion</effectcategory><effecttype>motion</effecttype>"
            '<mediatype>video</mediatype><parameter authoringApp="PremierePro">'
            "<parameterid>aspect</parameterid><name>Aspect</name><valuemin>-10000</valuemin>"
            f"<valuemax>10000</valuemax><value>{-(par - 1) * 100:.4f}</value></parameter>"
            "</effect></filter>"
        )

    def video_clip(
        idc,
        fid,
        path: Path,
        inf,
        rate_f,
        file_dur,
        seq_dur,
        nm,
        start,
        end,
        src,
        color,
        effects="",
        links="",
        t_in=None,
    ):
        _, _, par_, anamorphic = _fcp_aspect(inf)
        return (
            f'<clipitem id="{idc}"><masterclipid>masterclip-{fid}</masterclipid><name>{_xml_escape(Path(path).name)}</name>'
            f"<enabled>TRUE</enabled>"
            f"<duration>{seq_dur}</duration>{rate}<start>{start}</start><end>{end}</end>"
            f"<in>{src}</in><out>{src + end - start}</out>{ticks(t_in, end - start)}<alphatype>none</alphatype>"
            f"<pixelaspectratio>{par_}</pixelaspectratio><anamorphic>{'TRUE' if anamorphic else 'FALSE'}</anamorphic>"
            f"{file_entry(fid, path, file_dur, rate_f, video_media(inf, rate_f))}{effects}{links}"
            f"{label(color)}{comment_entry(nm, path)}{clip_marks('video', start, end, src) if fid == 'f_origen' else ''}</clipitem>"
        )

    rate_orig = rate_of(src_media_fps)
    src_file_dur = int(round(src_video_dur * src_media_fps))  # in frames of the file itself
    src_dur = int(round(src_video_dur * fps))  # in sequence frames
    src_items = []
    for c in source_clips:
        links = ""
        if c["audio"]:  # the segment shots and their source audio, linked (they move together)
            links = "".join(
                link_entry(x["id"], "video", 2, clip_v2[x["id"]]) for x in shots_of[c["segment"]]
            ) + "".join(link_entry(r, "audio", pi, ci) for r, pi, ci in c["audio"])
        src_items.append(
            video_clip(
                c["id"],
                "f_origen",
                source_video_file,
                src_info,
                rate_orig,
                src_file_dur,
                src_dur,
                c["name"],
                c["n0"],
                c["n1"],
                c["src"],
                SOURCE,
                src_effects,
                links,
                c["t_in"],
            )
        )
    fmt_name = (
        f"<format><samplecharacteristics>{rate}<width>{W}</width><height>{H}</height>"
        f"<anamorphic>FALSE</anamorphic><pixelaspectratio>square</pixelaspectratio>"
        f"<fielddominance>none</fielddominance><colordepth>24</colordepth></samplecharacteristics></format>"
    )
    video = (
        "<video>"
        + fmt_name
        + "<track>"
        + video_clip(
            new_id(),
            "f_video",
            reference_video_file,
            ref_info,
            rate,
            total,
            total,
            Path(reference_video_file).name,
            0,
            total,
            0,
            REFERENCE,
        )
        + "<enabled>TRUE</enabled><locked>TRUE</locked></track><track>"
        + "".join(src_items)
        + "<enabled>TRUE</enabled><locked>FALSE</locked></track></video>"
    )
    n_outputs = N_OUTPUTS
    outputs = "".join(
        f"<group><index>{i}</index><numchannels>1</numchannels><downmix>0</downmix>"
        f"<channel><index>{i}</index></channel></group>"
        for i in range(1, n_outputs + 1)
    )
    audio = (
        f"<audio><numOutputChannels>{n_outputs}</numOutputChannels><format><samplecharacteristics><depth>{bits_xml}"
        f"</depth><samplerate>{args.project_hz}</samplerate></samplecharacteristics></format>"
        f"<outputs>{outputs}</outputs>{''.join(audio_tracks)}</audio>"
    )

    # markers
    marks = []
    for k, d in enumerate(diffs, 1):
        marks.append(
            (
                d["n0"],
                f"{k}. {diff_label(d['kind'])}",
                _t("source {0} ({1} frames) / reference {2} frames").format(
                    source.tc(d["a0"]), max(d["frames_src"], 0), max(d["frames_ref"], 0)
                ),
            )
        )
    for a, b in zip(segs, segs[1:]):
        if (
            abs(b.start - a.end) < 1e-6
            and abs(b.A - a.A) > 0.020
            and not any(abs(e["t"] - b.start) < 1e-6 for e in state.run.splices)
        ):
            marks.append((F(b.start), _t("Offset change"), f"{a.A * 1000:+.0f} -> {b.A * 1000:+.0f} ms"))
    for e_ in state.run.splices:
        marks.append(
            (
                F(e_["t"]),
                _t("Splice at silence") if e_["silence"] else _t("Splice NOT at silence: check"),
                (
                    _t("repeats {0:.0f} ms of source audio")
                    if e_["D"] > 0
                    else _t("skips {0:.0f} ms of source audio")
                ).format(abs(e_["D"]) * 1000),
            )
        )
    for g in segs:
        if g.measured == "image":
            marks.append(
                (
                    F(g.start),
                    _t("Source audio validated by the picture only"),
                    _t("{0:.1f} s with no measurable common audio: offset of the synced segment").format(
                        g.end - g.start
                    ),
                )
            )
        elif g.measured == "unverified":
            marks.append(
                (
                    F(g.start),
                    _t("Unverified range"),
                    _t(
                        "{0:.1f} s: the picture does not look alike enough and the audio does not confirm it; the source audio is used because the offset is the same on both sides"
                    ).format(g.end - g.start),
                )
            )
        elif g.measured == "continuity":
            marks.append(
                (
                    F(g.start),
                    _t("Source audio by continuity"),
                    _t("{0:.1f} s between two validations with the same offset").format(g.end - g.start),
                )
            )
        elif not g.visual:
            marks.append(
                (
                    F(g.start),
                    _t("Audio only"),
                    _t("{0:.1f} s with no picture match; validated by waveform (reliability {1:.1f})").format(
                        g.end - g.start, g.confidence
                    ),
                )
            )
    for m in state.run.markers:  # the user's markers (editor)
        marks.append((F(float(m["t"])), m.get("text") or _t("Marker"), _t("Marker of the editor")))
    marks.sort()
    xml_markers = "".join(
        f"<marker><name>{_xml_escape(n)}</name><comment>{_xml_escape(c)}</comment>"
        f"<in>{max(0, f)}</in><out>-1</out></marker>"
        for f, n, c in marks
    )

    name_ = f"{Path(reference.path).stem} synced"
    import uuid

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="4">'
        f'<sequence id="sequence-1" explodedTracks="true"><uuid>{uuid.uuid4()}</uuid><duration>{total}</duration>{rate}'
        f"<name>{_xml_escape(name_)}</name><media>{video}{audio}</media>"
        f"<timecode>{rate}{TC}</timecode>{xml_markers}</sequence></xmeml>\n"
    )
    project_fmt = getattr(args, "project_format", "fcp7xml")
    if project_fmt == "fcp7xml":
        Path(str(base) + ".xml").write_text(xml, encoding="utf-8")
        return Path(str(base) + ".xml")

    # the other formats: the same, described without depending on the Final Cut Pro 7 XML
    gaps = (
        []
        if args.silent_gaps
        else [
            (i0, i1, _t("Reference · unmatched range {0} ({1:.2f} s)").format(n, (i1 - i0) / fps), D)
            for n, (i0, i1, D) in enumerate(reference_ranges, 1)
        ]
    )
    model = dict(
        name=name_,
        fps=fps,
        total=total,
        W=W,
        H=H,
        hz=int(args.project_hz),
        channels=int(c_src) or 1,
        bits=bits_xml,
        reference_video=dict(
            path=Path(reference_video_file),
            inf=ref_info,
            fps=ref_info.get("fps") or fps,
            dur=duration(reference_video_file) if exists(reference_video_file) else total / fps,
            original=Path(reference.path),
        ),
        source_video=dict(
            path=Path(source_video_file),
            inf=src_info,
            fps=src_media_fps,
            dur=src_video_dur,
            original=Path(source.path),
        ),
        source_audio=dict(
            path=Path(source_audio_file), dur=source_audio_frames / fps, original=Path(source.path)
        ),
        reference_audio=dict(path=Path(reference_audio_file), dur=total / fps, original=Path(reference.path)),
        # clips: (start, end) in sequence frames, in point in file seconds, description
        source_video_clips=[
            dict(n0=c["n0"], n1=c["n1"], src=c["src"], t_in=c["t_in"], name=c["name"], seg=c["segment"])
            for c in source_clips
        ],
        source_audio_clips=[
            dict(n0=i0, n1=i1, src=src, t_in=t_in, name=nm, seg=pairing.get(j), gain=g or 0.0, fx=src_fx[j])
            for j, (i0, i1, src, nm, g, t_in) in enumerate(chunks)
        ],
        reference_gap_clips=[dict(n0=ref_in(i0, D)[0], n1=i1, src=ref_in(i0, D)[1],
                                  t_in=max(0.0, ref_in(i0, D)[0] / fps - D), name=nm,
                                  fx=fx.clip(ref_in(i0, D)[0] / fps, i1 / fps, "reference") if fx else None)
                             for i0, i1, nm, D in gaps if ref_in(i0, D)[0] < i1],  # fmt: skip
        gap_gain=None,  # (the levels, if any, are those of each clip: fx)
        pip=dict(
            width=pip_width,
            height=pip_height,
            cx=cx,
            cy=cy,
            seen_width=wa,
            seen_height=ha,
            scale=scale,
            par=par,
            distort=distort,
        ),
        marks=[(max(0, f), n, c) for f, n, c in marks],
    )
    writer = {"fcpxml": write_fcpxml, "otio": write_otio, "aaf": write_aaf}[project_fmt]
    return writer(Path(str(base) + PROJECT_FORMATS[project_fmt][1]), model)
