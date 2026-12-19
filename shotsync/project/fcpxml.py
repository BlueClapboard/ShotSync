"""FCPXML 1.9 project export."""

import math
from pathlib import Path

from ..i18n import _t
from .effects import overlapped
from .media import _editor_par, _fit_size, _rate, _uri

# the fade shapes of the format for each curve (audio/fadecurve); constant power: its default (+3 dB)
FADE_TYPES = {"gain": "linear", "exp": "easeIn", "log": "easeOut"}


def write_fcpxml(path: Path, m: dict) -> Path:
    """FCPXML 1.9 project (Final Cut Pro 10.4.1 or later, DaVinci Resolve). Primary storyline: the reference
    video; above it (lane 1) the source video as picture-in-picture; below (lanes -1, -2, -3) the full
    reference audio, the source audio by segments and the reference audio in the unmatched ranges. Markers on
    the primary clip."""
    from fractions import Fraction
    from xml.sax.saxutils import quoteattr as qa

    def frame_duration(f):
        tb, ntsc = _rate(f)
        return (1001, tb * 1000) if ntsc else (1, tb)

    num, den = frame_duration(m["fps"])
    hz = m["hz"]
    T = lambda frames: "0s" if frames == 0 else f"{frames * num}/{den}s"  # sequence frames
    S = lambda seg: "0s" if round(seg * hz) == 0 else f"{int(round(seg * hz))}/{hz}s"  # sample-accurate
    resources, n_rec = [], [0]

    def new(prefix="r"):
        n_rec[0] += 1
        return f"{prefix}{n_rec[0]}"

    def video_format(inf, f, W=None, H=None):
        rid = new()
        n_, d_ = frame_duration(f)
        w, h = W or inf.get("width") or 1920, H or inf.get("height") or 1080
        par = Fraction(_editor_par(inf)).limit_denominator(1000) if W is None else Fraction(1)
        pasp = f' paspH="{par.numerator}" paspV="{par.denominator}"' if par != 1 else ""
        resources.append(
            f'<format id="{rid}" frameDuration="{n_}/{d_}s" width="{int(w)}" height="{int(h)}"{pasp}/>'
        )
        return rid, (n_, d_)

    f_seq, _ = video_format({}, m["fps"], m["W"], m["H"])

    def asset_video(v):
        fid, (n_, d_) = video_format(v["inf"], v["fps"])
        rid = new()
        frames = int(round(v["dur"] * v["fps"]))
        resources.append(
            f'<asset id="{rid}" name={qa(v["path"].name)} start="0s" '
            f'duration="{frames * n_}/{d_}s" hasVideo="1" format="{fid}" videoSources="1" hasAudio="0">'
            f'<media-rep kind="original-media" src={qa(_uri(v["path"]))}/></asset>'
        )
        return rid, (n_, d_)

    def asset_audio(a):
        rid = new()
        resources.append(
            f'<asset id="{rid}" name={qa(a["path"].name)} start="0s" '
            f'duration="{S(a["dur"])}" hasVideo="0" hasAudio="1" audioSources="1" '
            f'audioChannels="{m["channels"]}" audioRate="{hz}">'
            f'<media-rep kind="original-media" src={qa(_uri(a["path"]))}/></asset>'
        )
        return rid

    r_vd, _ = asset_video(m["reference_video"])
    r_vo, (on_, od_) = asset_video(m["source_video"])
    r_ad, r_ao = asset_audio(m["reference_audio"]), asset_audio(m["source_audio"])

    # picture-in-picture: the editor fits the whole source into the sequence ("Fit"); the scale is applied on
    # top of that. Position: offset of the centre in % of the sequence height (upwards)
    p = m["pip"]
    fit_width, _ = _fit_size(p["seen_width"], p["seen_height"], m["W"], m["H"])
    scale = p["width"] / fit_width if fit_width else 1.0
    px, py = (p["cx"] - m["W"] / 2) / m["H"] * 100, -(p["cy"] - m["H"] / 2) / m["H"] * 100
    transform = f'<adjust-transform position="{px:.4f} {py:.4f}" scale="{scale:.6f} {scale:.6f}"/>'

    fps_src_media = m["source_video"]["fps"]
    children = []
    for c in m["source_video_clips"]:
        k = math.floor(c["t_in"] * fps_src_media + 1e-9)  # the source frame shown on the first frame
        children.append(
            f'<asset-clip ref="{r_vo}" lane="1" offset="{T(c["n0"])}" name={qa(c["name"])} '
            f'start="{"0s" if k == 0 else f"{k * on_}/{od_}s"}" duration="{T(c["n1"] - c["n0"])}">'
            f"{transform}</asset-clip>"
        )
    children.append(
        f'<asset-clip ref="{r_ad}" lane="-1" offset="0s" name={qa(_t("Full reference audio"))} start="0s" '
        f'duration="{T(m["total"])}" audioRole="dialogue"/>'
    )
    fps = m["fps"]

    def placed(c):
        """(first frame, last frame, in point s) of an audio clip, extended under the other track by its effects."""
        fx = c.get("fx")
        e_in = min(int(round(fx["ext_in"] * fps)), int(c["n0"])) if fx else 0
        e_out = int(round(fx["ext_out"] * fps)) if fx else 0
        return c["n0"] - e_in, c["n1"] + e_out, max(c["t_in"] - e_in / fps, 0.0)

    def volume(fx, frames):
        """Its level and fades (the effects of the project), or nothing."""
        if not fx:
            return ""
        fades = ""
        for key, tag in (("fade_in", "fadeIn"), ("fade_out", "fadeOut")):
            if fx[key] > 0:
                k = FADE_TYPES.get(fx[key + "_curve"])
                fades += f'<{tag}{f" type={qa(k)}" if k else ""} duration="{T(min(frames, max(1, int(round(fx[key] * fps)))))}"/>'
        g = fx["gain_db"]
        if not fades and abs(g) <= 0.05:
            return ""
        return f'<adjust-volume amount="{g:.2f}dB">' + (f'<param name="amount">{fades}</param>' if fades else "") + "</adjust-volume>"

    def inside(x):
        return f">{x}</asset-clip>" if x else "/>"

    # (with the effects, the crossfade between two clips of a lane: overlapping, the second on another lane)
    for c in overlapped(m["source_audio_clips"]):
        a, b, t_in = placed(c)
        children.append(
            f'<asset-clip ref="{r_ao}" lane="{-4 if c["alt"] else -2}" offset="{T(a)}" name={qa(c["name"])} '
            f'start="{S(t_in)}" duration="{T(b - a)}" audioRole="dialogue"{inside(volume(c.get("fx"), b - a))}'
        )
    for c in overlapped(m["reference_gap_clips"]):
        a, b, t_in = placed(c)
        src = c["src"] - (c["n0"] - a)
        children.append(
            f'<asset-clip ref="{r_ad}" lane="{-5 if c["alt"] else -3}" offset="{T(a)}" name={qa(c["name"])} '
            f'start="{T(max(src, 0))}" duration="{T(b - a)}" audioRole="dialogue">{volume(c.get("fx"), b - a)}</asset-clip>'
        )  # (as before: the reference audio clips always closed apart)
    marks = "".join(
        f'<marker start="{T(f)}" duration="{T(1)}" value={qa(n)} note={qa(c)}/>' for f, n, c in m["marks"]
    )
    layout_name = {1: "mono", 2: "stereo"}.get(m["channels"], "surround")
    rate_name = {
        32000: "32k",
        44100: "44.1k",
        48000: "48k",
        88200: "88.2k",
        96000: "96k",
        176400: "176.4k",
        192000: "192k",
    }.get(hz, "48k")
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n<fcpxml version="1.9">\n'
        f'<resources>{"".join(resources)}</resources>\n'
        f'<library><event name="ShotSync"><project name={qa(m["name"])}>'
        f'<sequence format="{f_seq}" duration="{T(m["total"])}" tcStart="0s" tcFormat="NDF" '
        f'audioLayout="{layout_name}" audioRate="{rate_name}"><spine>'
        f'<asset-clip ref="{r_vd}" offset="0s" name={qa(m["reference_video"]["path"].name)} start="0s" '
        f'duration="{T(m["total"])}" tcFormat="NDF">{"".join(children)}{marks}</asset-clip>'
        "</spine></sequence></project></event></library>\n</fcpxml>\n"
    )
    path.write_text(xml, encoding="utf-8")
    return path
