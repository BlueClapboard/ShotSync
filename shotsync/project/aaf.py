"""AAF project export (linked media) using pyaaf2."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from ..i18n import _t
from .media import _rate


def _ffprobe_metadata(medium: dict) -> dict:
    """What pyaaf2 needs to link a file (ffprobe -show_format -show_streams). If the media does not exist
    yet (project without media), it is described with its original, using the media name."""
    path = medium["path"] if Path(medium["path"]).exists() else medium["original"]
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-of", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True,
        text=True,
    )
    d = json.loads(out.stdout or "{}")
    d.setdefault("format", {})["filename"] = os.path.abspath(str(medium["path"]))
    for st in d.get("streams", []):
        if st.get("codec_type") == "video" and not st.get("nb_frames"):
            fr = st.get("avg_frame_rate") or st.get("r_frame_rate") or "24/1"
            a, b = (fr.split("/") + ["1"])[:2]
            dur = float(st.get("duration") or d["format"].get("duration") or medium["dur"])
            st["nb_frames"] = str(int(round(dur * float(a) / float(b or 1))))
        if st.get("codec_type") == "audio" and not st.get("duration_ts"):
            sr = int(st.get("sample_rate") or 48000)
            st["duration_ts"] = int(
                round(float(st.get("duration") or d["format"].get("duration") or medium["dur"]) * sr)
            )
    if Path(medium["path"]) != Path(
        path
    ):  # the original has other streams: only the one that goes into the media
        kind = "audio" if str(medium["path"]).lower().endswith((".wav", ".aif", ".m4a")) else "video"
        d["streams"] = [st for st in d.get("streams", []) if st.get("codec_type") == kind][:1]
    return d


def write_aaf(path: Path, m: dict) -> Path:
    """AAF project (Avid Media Composer, Pro Tools, Premiere Pro, DaVinci Resolve) with linked media (not
    embedded). Tracks: V1 the reference, V2 the source; the audio, one mono track per channel: the full
    reference, the source by segments (sample-accurate) and the reference in the gaps (at its original level: no effects). Markers
    on V1. Requires the pyaaf2 library."""
    try:
        try:
            from ..vendor import aaf2  # the copy bundled with the program
            from ..vendor.aaf2.auid import AUID
        except ImportError:
            import aaf2  # the installed one (pip install pyaaf2)
            from aaf2.auid import AUID
    except ImportError:
        raise RuntimeError(
            _t("exporting to AAF requires the pyaaf2 library: install it with 'pip install pyaaf2'")
        )
    fps, hz, total = m["fps"], m["hz"], m["total"]
    tb, ntsc = _rate(fps)
    video_rate = f"{tb * 1000}/1001" if ntsc else f"{tb}/1"
    sample = lambda frames: int(round(frames / fps * hz))  # sequence frames -> samples
    is_temp = path.with_name(path.name + ".tmp")
    try:
        _write_aaf(aaf2, AUID, is_temp, m, fps, hz, total, video_rate, sample)
        os.replace(is_temp, path)
    finally:
        if is_temp.exists():
            is_temp.unlink()
    return path


def _write_aaf(aaf2, AUID, path: Path, m, fps: float, hz, total, video_rate, sample) -> None:
    """Writes the AAF file: linked media, timeline tracks, levels and markers."""
    with aaf2.open(str(path), "w") as f:

        def link(medium):
            mobs = f.content.create_ama_link(os.path.abspath(str(medium["path"])), _ffprobe_metadata(medium))
            if not mobs:
                raise RuntimeError(_t("cannot link {0} in the AAF").format(medium["path"].name))
            mobs[0].name = medium["path"].name  # the MasterMob, named after the file
            return mobs[0]

        mm_vd, mm_vo = link(m["reference_video"]), link(m["source_video"])
        mm_ad, mm_ao = link(m["reference_audio"]), link(m["source_audio"])
        picture_slot = lambda mob: next(s.slot_id for s in mob.slots if s.media_kind == "Picture")
        sound_slots = lambda mob: [s.slot_id for s in mob.slots if s.media_kind == "Sound"]

        comp = f.create.CompositionMob()
        comp.name = m["name"]
        f.content.mobs.append(comp)
        physical_track = {"Picture": 0, "Sound": 0}

        def new_track(kind: str, rate_name):
            slot = (
                comp.create_picture_slot(edit_rate=rate_name)
                if kind == "Picture"
                else comp.create_sound_slot(edit_rate=rate_name)
            )
            physical_track[kind] += 1
            slot["PhysicalTrackNumber"].value = physical_track[kind]
            return slot

        def filler(seq, kind: str, n) -> None:
            if n > 0:
                r = f.create.Filler(kind, n)
                seq.components.append(r)

        # optional: level (Mono Audio Gain, Amplitude parameter)
        gain_def = None
        g_db = m["gap_gain"]
        if m["reference_gap_clips"] and g_db is not None and abs(g_db) > 0.05:
            try:
                p_amp = f.create.ParameterDef(
                    AUID("e4962321-2267-11d3-8a4c-0050040ef7d2"),
                    "Amplitude",
                    "amplitud",
                    f.dictionary.lookup_typedef("Rational"),
                )
                f.dictionary.register_def(p_amp)
                op = f.create.OperationDef(
                    AUID("9d2ea894-0968-11d3-8a38-0050040ef7d2"), "Mono Audio Gain", "gain"
                )
                op.media_kind = "Sound"
                f.dictionary.register_def(op)
                op["IsTimeWarp"].value = False
                op["NumberInputs"].value = 1
                op["ParametersDefined"].append(p_amp)
                gain_def = (op, p_amp, 10 ** (g_db / 20))
            except Exception:
                gain_def = None

        # V1: the whole reference, with the markers
        s1 = new_track("Picture", video_rate)
        s1.segment.components.append(
            mm_vd.create_source_clip(slot_id=picture_slot(mm_vd), start=0, length=total)
        )
        # V2: the source, one clip per segment (picture-in-picture is not described in AAF)
        s2 = new_track("Picture", video_rate)
        pos = 0
        for c in sorted(m["source_video_clips"], key=lambda c: c["n0"]):
            filler(s2.segment, "Picture", c["n0"] - pos)
            s2.segment.components.append(
                mm_vo.create_source_clip(
                    slot_id=picture_slot(mm_vo), start=max(c["src"], 0), length=c["n1"] - c["n0"]
                )
            )
            pos = c["n1"]
        filler(s2.segment, "Picture", total - pos)

        def audio_tracks(mob, clips, with_gain=False) -> None:
            for channel in sound_slots(mob):
                s = new_track("Sound", f"{hz}/1")
                pos = 0
                for c in sorted(clips, key=lambda c: c["n0"]):
                    a, b = sample(c["n0"]), sample(c["n1"])
                    filler(s.segment, "Sound", a - pos)
                    clip = mob.create_source_clip(
                        slot_id=channel, start=max(int(round(c["t_in"] * hz)), 0), length=b - a
                    )
                    if with_gain and gain_def:
                        og = f.create.OperationGroup(gain_def[0], b - a)
                        og.media_kind = "Sound"
                        og.segments.append(clip)
                        og.parameters.append(f.create.ConstantValue(gain_def[1], gain_def[2]))
                        clip = og
                    s.segment.components.append(clip)
                    pos = b
                filler(s.segment, "Sound", sample(total) - pos)

        audio_tracks(mm_ad, [dict(n0=0, n1=total, t_in=0.0)])
        audio_tracks(mm_ao, m["source_audio_clips"])
        if m["reference_gap_clips"]:
            audio_tracks(mm_ad, m["reference_gap_clips"], with_gain=True)

        # markers (on V1)
        if m["marks"]:
            ems = f.create.EventMobSlot()
            ems["EditRate"].value = video_rate
            ems["SlotID"].value = 1000
            ems["PhysicalTrackNumber"].value = 1
            seq = f.create.Sequence("DescriptiveMetadata")
            for fr, n, c in m["marks"]:
                mk = f.create.DescriptiveMarker()
                mk["DescribedSlots"].value = set([s1.slot_id])
                mk["Position"].value = int(fr)
                mk["Comment"].value = f"{n}: {c}"
                mk["CommentMarkerUser"].value = "ShotSync"
                seq.components.append(mk)
            ems.segment = seq
            comp.slots.append(ems)
