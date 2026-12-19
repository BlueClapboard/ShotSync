"""OpenTimelineIO project export."""

from __future__ import annotations

import json
from pathlib import Path

from ..i18n import _t
from .media import _uri


def write_otio(path: Path, m: dict) -> Path:
    """OpenTimelineIO project (.otio, JSON). Tracks: V1 the reference, V2 the source (as picture-in-picture),
    A1 the full reference audio, A2 the source audio by segments, A3 the reference audio in the gaps. Besides
    the standard data, it carries the metadata some editors read on import (the 'PremierePro_OTIO'
    namespace, the same written when exporting to OTIO): audio channels (e.g. 5.1 tracks), linked video
    and audio (LinkID) and the position and scale of the source (Motion effect). Other applications
    ignore that metadata."""
    fps = m["fps"]
    RT = lambda v, r=fps: {"OTIO_SCHEMA": "RationalTime.1", "rate": float(r), "value": float(v)}
    TR = lambda start, dur, r=fps: {
        "OTIO_SCHEMA": "TimeRange.1",
        "duration": RT(dur, r),
        "start_time": RT(start, r),
    }
    n_ch = m["channels"]
    channel_type = {1: "Mono", 2: "Stereo", 6: "5.1"}.get(n_ch, "Adaptive")
    track_channels = {
        "PremierePro_OTIO": {"AudioChannels": {"ChannelType": channel_type, "NumberOfChannels": n_ch}}
    }
    # the "since always" time of fixed values, as written in that metadata
    ALWAYS = -8640000.0

    def reference(medium, rate):
        return {
            "OTIO_SCHEMA": "ExternalReference.1",
            "metadata": {},
            "name": "",
            "available_range": TR(0, round(medium["dur"] * rate, 6), rate),
            "available_image_bounds": None,
            "target_url": _uri(medium["path"]),
        }

    def param_value(id_, name_, v):
        return {"DisplayName": name_, "ID": id_, "StartValue": {"Position": RT(ALWAYS), "Value": v}}

    p = m["pip"]
    # MPEG-2: the pixel aspect ratio, in the width
    width_scale = p["scale"] * (p["par"] if p["distort"] else 1.0)
    motion = {
        "OTIO_SCHEMA": "Effect.1",
        "name": "",
        "effect_name": "Motion",
        "enabled": True,
        "metadata": {
            "PremierePro_OTIO": {
                "IsIntrinsic": True,
                "MatchName": "AE.ADBE Motion",
                "Parameters": [
                    param_value(
                        1, "Position", {"X": round(p["cx"] / m["W"], 6), "Y": round(p["cy"] / m["H"], 6)}
                    ),
                    param_value(2, "Scale", round(p["scale"], 4)),
                    param_value(3, "Scale Width", round(width_scale, 4)),
                    param_value(4, " ", not p["distort"]),
                    param_value(5, "Rotation", 0.0),
                    param_value(6, "Anchor Point", {"X": 0.5, "Y": 0.5}),
                    param_value(7, "Anti-flicker Filter", 0.0),
                    param_value(8, "Crop Left", 0.0),
                    param_value(9, "Crop Top", 0.0),
                    param_value(10, "Crop Right", 0.0),
                    param_value(11, "Crop Bottom", 0.0),
                ],
            }
        },
    }

    def fx_extra(c):
        """The level and the fades of a clip (the effects of the project), as its metadata: OpenTimelineIO has no
        standard way of describing them (the editors that read it may take them; the crossfades with the previous
        clip of the track are transitions)."""
        fx = c.get("fx")
        if not fx:
            return None
        out = {k: round(float(fx[k]), 4) for k in ("gain_db", "fade_in", "fade_out") if fx[k]}
        out.update({k: fx[k] for k in ("fade_in_curve", "fade_out_curve") if fx[k.replace("_curve", "")]})
        return out or None

    def clip(medium, rate, c, audio=False, link_entry=None, effects=(), extra=None):
        meta = {"OriginalChannelGroupIndex": 0, "SourceClipIndex": 0}
        if audio:
            meta["AudioChannels"] = {
                "ChannelType": channel_type,
                "SecondaryAssignments": [{"SecondaryChannelIndex": 0} for _ in range(n_ch)],
            }
        if link_entry is not None:
            meta["LinkID"] = str(link_entry)
        info = {"PremierePro_OTIO": meta, "shotsync": dict({"description": c["name"]}, **(extra or {}))}
        return {
            "OTIO_SCHEMA": "Clip.2",
            "metadata": info,
            "name": medium["path"].name,
            "source_range": TR(round(c["t_in"] * fps, 6), c["n1"] - c["n0"]),
            "effects": list(effects),
            "markers": [],
            "enabled": True,
            "media_references": {"DEFAULT_MEDIA": reference(medium, rate)},
            "active_media_reference_key": "DEFAULT_MEDIA",
        }

    def gap(n):
        return {
            "OTIO_SCHEMA": "Gap.1",
            "metadata": {},
            "name": "",
            "source_range": TR(0, n),
            "effects": [],
            "markers": [],
            "enabled": True,
        }

    def transition(x):
        """The crossfade with the previous clip of the track (the effects of the project): before / after the cut."""
        pre, post = int(round(x[0] * fps)), int(round(x[1] * fps))
        return {"OTIO_SCHEMA": "Transition.1", "metadata": {"shotsync": {"curve": x[2]}}, "name": "",
                "transition_type": "SMPTE_Dissolve", "in_offset": RT(pre), "out_offset": RT(post or (0 if pre else 1))}  # fmt: skip

    def track(name_, kind: str, clips_, meta=None):
        """clips_: (n0, n1, Clip object[, crossfade with the previous one]) in order; gaps between them."""
        children, pos = [], 0
        for n0, n1, obj, *x in sorted(clips_, key=lambda x: x[0]):
            if n0 > pos:
                children.append(gap(n0 - pos))
            elif x and x[0] and children:
                children.append(transition(x[0]))
            children.append(obj)
            pos = n1
        return {
            "OTIO_SCHEMA": "Track.1",
            "metadata": meta or {},
            "name": name_,
            "source_range": None,
            "effects": [],
            "markers": [],
            "enabled": True,
            "children": children,
            "kind": kind,
        }

    # links: the reference video with its full audio; each source audio clip with the shots of its segment (the
    # same LinkID on all of them)
    segment_link = {}
    for c in m["source_audio_clips"]:
        if c["seg"] is not None and c["seg"] not in segment_link:
            segment_link[c["seg"]] = len(segment_link) + 2  # 1 is the reference one
    vd, vo, ad, ao = m["reference_video"], m["source_video"], m["reference_audio"], m["source_audio"]
    whole = dict(n0=0, n1=m["total"], t_in=0.0)
    list_tracks = [
        track(
            _t("V1 reference"),
            "Video",
            [(0, m["total"], clip(vd, vd["fps"], dict(whole, name=vd["path"].name), link_entry=1))],
        ),
        track(
            _t("V2 source"),
            "Video",
            [
                (
                    c["n0"],
                    c["n1"],
                    clip(vo, vo["fps"], c, link_entry=segment_link.get(c["seg"]), effects=[motion]),
                )
                for c in m["source_video_clips"]
            ],
        ),
        track(
            _t("A1 full reference"),
            "Audio",
            [
                (
                    0,
                    m["total"],
                    clip(ad, m["hz"], dict(whole, name=_t("Full reference audio")), audio=True, link_entry=1),
                )
            ],
            track_channels,
        ),
        track(
            _t("A2 source"),
            "Audio",
            [
                (c["n0"], c["n1"], clip(ao, m["hz"], c, audio=True, link_entry=segment_link.get(c["seg"]), extra=fx_extra(c)),
                 (c.get("fx") or {}).get("x_in"))
                for c in m["source_audio_clips"]
            ],
            track_channels,
        ),
    ]
    if m["reference_gap_clips"]:
        list_tracks.append(
            track(
                _t("A3 reference in the gaps"),
                "Audio",
                [
                    (c["n0"], c["n1"], clip(ad, m["hz"], c, audio=True, extra=fx_extra(c)), (c.get("fx") or {}).get("x_in"))
                    for c in m["reference_gap_clips"]
                ],
                track_channels,
            )
        )
    markers = [
        {
            "OTIO_SCHEMA": "Marker.2",
            "metadata": {},
            "name": n,
            "color": "RED",
            "marked_range": TR(f, 0),
            "comment": c,
        }
        for f, n, c in m["marks"]
    ]
    sequence_meta = {
        "PremierePro_OTIO": {
            "AudioFrameRate": float(m["hz"]),
            "PixelAspectRatio": {"denominator": 1.0, "numerator": 1.0},
            "VideoFrameRate": float(fps),
            "VideoResolution": {"height": int(m["H"]), "width": int(m["W"])},
        }
    }
    line = {
        "OTIO_SCHEMA": "Timeline.1",
        "metadata": {"PremierePro_OTIO": {"MetadataVersion": "1.0"}},
        "name": m["name"],
        "global_start_time": RT(0),
        "tracks": {
            "OTIO_SCHEMA": "Stack.1",
            "metadata": sequence_meta,
            "name": m["name"],
            "source_range": None,
            "effects": [],
            "markers": markers,
            "enabled": True,
            "children": list_tracks,
        },
    }
    path.write_text(json.dumps(line, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
