"""The height of the tracks of the timeline (a part of Timeline): each one is changed by dragging the lower edge of
its header; the whole timeline by the handle between the pictures and the timeline (the editor's screen), which
makes all of them taller or shorter together. Kept in the settings, as a view preference."""

from __future__ import annotations

import json

from .. import theme

RESIZABLE = ("picture", "frames", "source", "target")
MIN_H = {"picture": 28, "frames": 28, "source": 40, "target": 40}  # (the name and the buttons of the header fit)
MAX_H = 400
EDGE = 3  # px around the lower edge of a header that drag it
KEY = "editor/track_heights"


def default_heights() -> dict:
    return {k: h for k, _label, h in theme.TRACKS}


class TimelineHeights:
    """The heights of the tracks: what rows() is built from."""

    height_hover = None  # the track whose lower edge is under the mouse (its separation drawn a little lighter)

    def load_heights(self) -> None:
        self.track_h = default_heights()
        try:
            from ..prefs import settings

            saved = json.loads(str(settings().value(KEY, "") or "{}"))
            for k in RESIZABLE:
                if k in saved:
                    self.track_h[k] = self._clamp(k, saved[k])
        except (ValueError, TypeError):
            pass

    @staticmethod
    def _clamp(k: str, h) -> int:
        return int(max(MIN_H.get(k, 20), min(MAX_H, round(float(h)))))

    def save_heights(self) -> None:
        try:
            from ..prefs import settings

            settings().setValue(KEY, json.dumps({k: self.track_h[k] for k in RESIZABLE}))
        except (ValueError, TypeError):
            pass

    def set_heights(self, heights: dict, save: bool = False) -> None:
        for k, h in heights.items():
            if k in RESIZABLE:
                self.track_h[k] = self._clamp(k, h)
        self.setFixedHeight(self.rows()["height"])
        self.update()
        self.view_changed.emit()
        if save:
            self.save_heights()

    def tracks_total(self) -> int:
        return sum(self.track_h[k] for k in RESIZABLE)

    def scale_tracks(self, total: float, base: dict | None = None) -> None:
        """All the tracks together to `total` px, keeping their proportions (from `base`, by default now)."""
        base = base or {k: self.track_h[k] for k in RESIZABLE}
        s = sum(base.values()) or 1
        self.set_heights({k: base[k] * total / s for k in RESIZABLE})

    def reset_heights(self) -> None:
        self.set_heights(default_heights(), save=True)

    def track_edge_at(self, x: float, y: float):
        """The track whose lower edge (in the headers column) is at (x, y), or None."""
        from .common import GAP, LABEL

        if x >= LABEL:
            return None
        rows = self.rows()
        for k in RESIZABLE:
            r = rows[k]
            if abs(y - (r["y"] + r["h"] + GAP / 2)) <= EDGE:
                return k
        return None
