"""The bar under the timeline: the part of the film shown; drag it to move, drag its ends to zoom, double click for the whole film."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import QWidget

from ..i18n import T
from .common import LABEL
from .widget import Timeline


class ZoomBar(QWidget):
    """Under the tracks: the part of the film shown; drag it to move, drag its ends to zoom, double click for
    the whole film."""

    def __init__(self, timeline: Timeline, parent=None):
        super().__init__(parent)
        self.tl, self.drag = timeline, None
        self.setFixedHeight(19)
        self.setToolTip(T("The part of the film shown: drag it to move, drag its ends to zoom; double click: the whole film (\\)"))
        timeline.view_changed.connect(self.update)

    def _thumb(self):
        V, w = self.tl.view_max(), self.width() - LABEL - 8
        x0 = LABEL + self.tl.a / V * w
        return x0, max(16.0, (self.tl.b - self.tl.a) / V * w)

    def paintEvent(self, _e) -> None:
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing, True)
        g.setPen(Qt.NoPen)
        track = QPainterPath()
        track.addRoundedRect(QRectF(LABEL, 5, self.width() - LABEL - 8, 12), 6, 6)
        g.fillPath(track, QColor("#262626"))
        x0, w = self._thumb()
        p = QPainterPath()
        p.addRoundedRect(QRectF(x0, 5, w, 12), 6, 6)
        g.fillPath(p, QColor("#4f4f4f"))
        for hx in (x0, x0 + w - 8):
            h = QPainterPath()
            h.addRoundedRect(QRectF(hx, 5, 8, 12), 6, 6)
            g.fillPath(h, QColor("#8a8a8a"))
        g.end()

    def mousePressEvent(self, e) -> None:
        x = e.position().x()
        x0, w = self._thumb()
        side = "l" if x0 <= x <= x0 + 8 else "r" if x0 + w - 8 <= x <= x0 + w else "m" if x0 <= x <= x0 + w else None
        if side is None:  # a click outside: the view goes there
            V = self.tl.view_max()
            t = (x - LABEL) / (self.width() - LABEL - 8) * V
            span = self.tl.b - self.tl.a
            self.tl.a = self.tl.view_a(t - span / 2, span)
            self.tl.b = self.tl.a + span
            self.tl.update()
            self.update()
            return
        self.drag = (side, x, self.tl.a, self.tl.b)

    def mouseMoveEvent(self, e) -> None:
        if not self.drag:
            return
        side, x, a, b = self.drag
        V = self.tl.view_max()
        dt = (e.position().x() - x) / (self.width() - LABEL - 8) * V
        mn = max(self.tl.track_width() / 40 / self.tl.m.fps, 0.5)
        if side == "m":
            span = b - a
            self.tl.a = self.tl.view_a(a + dt, span)
            self.tl.b = self.tl.a + span
        elif side == "l":
            self.tl.a = max(0.0, min(b - mn, a + dt))
        else:
            self.tl.b = min(V, max(a + mn, b + dt))
        self.tl.update()
        self.update()

    def mouseReleaseEvent(self, _e) -> None:
        self.drag = None

    def mouseDoubleClickEvent(self, _e) -> None:
        self.tl.fit()
