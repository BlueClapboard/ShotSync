"""A fade type dragged from the editor's Effects panel and dropped on the timeline (a part of Timeline): on a cut it
makes or changes a crossfade, on the first or second half of a clip its fade in or out."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPen

from ..i18n import T
from .common import STRIP, rgba

MIME = "application/x-shotsync-shape"  # what the panel's buttons carry: the name of a shape (audio/fadecurve)
NEAR_CUT = 8  # px: how close to a cut a drop counts as on the cut


class TimelineDrops:
    """Where a dropped fade type goes, the blue mark while it is dragged, and the drop itself."""

    drop_hint = None  # what a drop would change now: {"target": ..., "t0", "t1"}

    def drop_target(self, x: float, y: float):
        """What a fade type dropped at (x, y) would change: ("x", clip, key) for a crossfade, ("fade", clip, side)
        for a fade, with the part of the film it covers; or None (not on the source audio)."""
        if self.row_at(y) != "source" or x < 0:
            return None
        m, t = self.m, self.t(x)
        best = None
        for b in m.d["xfades"]:
            if b["kind"] != "x":
                continue
            inside = self.x(b["t0"]) - 1 <= x <= self.x(b["t1"]) + 1
            d = abs(self.x(b["cut"]) - x)
            if (inside or d <= NEAR_CUT) and (best is None or d < best[0]):
                best = (d, b)
        if best:
            b = best[1]
            return {"target": ("x", b["i"], b["key"]), "t0": min(b["t0"], b["cut"] - 4 / self.px_per_s()),
                    "t1": max(b["t1"], b["cut"] + 4 / self.px_per_s())}  # fmt: skip
        i = next((k for k, (a, b, *_r) in enumerate(m.d["audio"]) if a <= t < b), -1)
        if i < 0:
            return None
        a, b = m.d["audio"][i][0], m.d["audio"][i][1]
        side = "in" if t < (a + b) / 2 else "out"
        ms = m.d["audio_fades"][i][0 if side == "in" else 1] or m.NEW_FADE_MS
        span = min(b - a, ms / 1000)
        return {"target": ("fade", i, side), "t0": a if side == "in" else b - span, "t1": a + span if side == "in" else b}

    def _shape_of(self, e):
        md = e.mimeData()
        return bytes(md.data(MIME)).decode("ascii", "ignore") if md.hasFormat(MIME) else None

    def dragEnterEvent(self, e) -> None:
        if self._shape_of(e):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e) -> None:
        if not self._shape_of(e):
            e.ignore()
            return
        p = e.position()
        hint = self.drop_target(p.x(), p.y())
        if hint != self.drop_hint:
            self.drop_hint = hint
            self.update()
        if hint:
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragLeaveEvent(self, _e) -> None:
        self.drop_hint = None
        self.update()

    def dropEvent(self, e) -> None:
        kind = self._shape_of(e)
        p = e.position()
        hint = self.drop_target(p.x(), p.y())
        self.drop_hint = None
        if not kind or not hint:
            self.update()
            e.ignore()
            return
        if self.locked("source"):
            self.message.emit(T("The track is locked."))
            self.update()
            e.ignore()
            return
        e.acceptProposedAction()
        self._done(self.m.apply_shape(hint["target"], kind))

    def draw_drop_hint(self, g) -> None:
        h = self.drop_hint
        if not h:
            return
        r = self.rows()["source"]
        x0, x1 = self.x(h["t0"]), self.x(h["t1"])
        if x1 - x0 < 6:
            mx = (x0 + x1) / 2
            x0, x1 = mx - 3, mx + 3
        y0, hh = r["y"] + STRIP + 1, r["h"] - STRIP - 3
        g.fillRect(QRectF(x0, y0, x1 - x0, hh), rgba("rgba(45,140,235,.35)"))
        g.setPen(QPen(QColor("#2d8ceb"), 2))
        g.setBrush(Qt.NoBrush)
        g.drawRect(QRectF(x0, y0, x1 - x0, hh))
