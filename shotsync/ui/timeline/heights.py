"""The height of the tracks of the timeline (a part of Timeline), as in Premiere: the lower edge of a header dragged
(that track, following the mouse); a double click on the empty part of a header (normal / expanded; Shift: all the
picture or all the audio tracks); Alt + wheel on the headers (that track; Shift + wheel: all; Ctrl: finer steps);
Shift+= / Shift+- (all expanded / all at their least). The handle between the pictures and the timeline only gives
the panel more or less room (editor/widgets: TimelineArea). Kept in the settings, as a view preference."""

from __future__ import annotations

import json

from .. import theme

RESIZABLE = ("sync", "picture", "frames", "source", "reference")
MIN_H = {"sync": 16, "picture": 28, "frames": 28, "source": 40, "reference": 40}  # (the name and the buttons of the header fit)
MAX_H = 400
EDGE = 3  # px around the lower edge of a header that drag it
KEY = "editor/track_heights"
KINDS = (("sync",), ("picture", "frames"), ("source", "reference"))  # (Shift + double click: all the tracks of the same kind)
STEP, FINE = 8, 2  # px a notch of the wheel (Ctrl: finer)


def default_heights() -> dict:
    return {k: h for k, _label, h in theme.TRACKS}


def expanded_heights() -> dict:
    return {k: min(MAX_H, h * 2) for k, h in default_heights().items()}


class TimelineHeights:
    """The heights of the tracks: what rows() is built from."""

    height_hover = None  # the track whose lower edge is under the mouse (its separation drawn a little lighter)
    on_heights = None  # called when the heights change (the panel that holds the timeline: TimelineArea)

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
        if self.on_heights:
            self.on_heights()
        if save:
            self.save_heights()

    def tracks_total(self) -> int:
        return sum(self.track_h[k] for k in RESIZABLE)

    def reset_heights(self) -> None:
        self.set_heights(default_heights(), save=True)

    def resizable_at(self, y: float):
        """The track (of those whose height changes) at height y, or None."""
        rows = self.rows()
        return next((k for k in RESIZABLE if rows[k]["y"] <= y < rows[k]["y"] + rows[k]["h"]), None)

    def toggle_height(self, k: str, kind: bool = False) -> None:
        """Double click on a header: normal height <-> expanded (kind: all the tracks of its kind, as it goes)."""
        normal, big = default_heights(), expanded_heights()
        to = normal if self.track_h[k] > normal[k] else big
        keys = next(g for g in KINDS if k in g) if kind else (k,)
        self.set_heights({j: to[j] for j in keys}, save=True)

    def all_heights(self, how: str) -> None:
        """Shift+= / Shift+-: all the tracks expanded / at their least."""
        self.set_heights(expanded_heights() if how == "expanded" else dict(MIN_H), save=True)

    def wheel_heights(self, e) -> bool:
        """The wheel on the headers: Alt, the track under the mouse; Shift, all; Ctrl, finer. False if it is not."""
        from PySide6.QtCore import Qt

        mods = e.modifiers()
        alt, shift = bool(mods & Qt.AltModifier), bool(mods & Qt.ShiftModifier)
        d = e.angleDelta()
        v = d.y() or d.x()  # (with Alt, Windows turns the wheel sideways)
        if not (alt or shift) or not v:
            return False
        step = (FINE if mods & Qt.ControlModifier else STEP) * v / 120
        if shift:
            self.set_heights({k: self.track_h[k] + step for k in RESIZABLE}, save=True)
        else:
            k = self.resizable_at(e.position().y())
            if k:
                self.set_heights({k: self.track_h[k] + step}, save=True)
        return True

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
