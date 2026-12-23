"""What the parts of the timeline share: the sizes of its rows, the track names, colours and timecodes."""

from __future__ import annotations

import math

from PySide6.QtGui import QColor

from .. import theme

LABEL, RULER, GAP, STRIP = theme.LABEL_WIDTH, theme.RULER_HEIGHT, theme.TRACK_GAP, theme.CLIP_STRIP


SR = 48000  # the real samples of the waveform, close up


CHUNK = 1.0  # seconds of real samples per reading


HEAD = {"picture": {"id": "V2", "v": True}, "frames": {"id": "V1", "v": True, "fixed": True},
        "source": {"id": "A1", "v": False}, "reference": {"id": "A2", "v": False, "fixed": True}}  # fmt: skip


def rgba(css: str) -> QColor:
    """A colour written as #rrggbb or rgba(r,g,b,a)."""
    if css.startswith("rgba"):
        r, g, b, a = (float(v) for v in css[css.index("(") + 1 : -1].split(","))
        c = QColor(int(r), int(g), int(b))
        c.setAlphaF(a)
        return c
    return QColor(css)


def tc_samples(s: float, fps: float) -> str:
    """Timecode in the audio units: h:mm:ss as tc counts them, then the samples (SR) since that second began."""
    s = max(0.0, s or 0.0)
    nom = round(fps)
    sec = math.floor(s * fps + 1e-6) // nom
    k = max(0, round((s - sec * nom / fps) * SR))
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}:{k:05d}"


def tc(s: float, fps: float) -> str:
    """Timecode as the ruler counts it: h:mm:ss:ff, frames of the nominal rate."""
    s = max(0.0, s or 0.0)
    nom = round(fps)
    n = math.floor(s * fps + 1e-6)
    sec, f = n // nom, n % nom
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}:{f:02d}"
