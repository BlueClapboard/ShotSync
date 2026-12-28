"""The Effects panel of the editor, between the tools and the timeline: the fade types (audio/fadecurve), dragged
onto a cut or a clip of the timeline (ui/timeline/drops), or double-clicked to give the selected fade or
crossfade that shape. Made of sections, so that other effects can be added under their own title."""

from __future__ import annotations

from PySide6.QtCore import QMimeData, QPoint, QPointF, QSize, Qt
from PySide6.QtGui import QColor, QDrag, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QPushButton, QVBoxLayout

from ...audio import fadecurve
from ..i18n import T
from ..timeline.drops import MIME

CURVE = QColor(140, 220, 255)  # (the colour of a fade in on the timeline)


def shape_icon(kind: str, w: int = 26, h: int = 16) -> QIcon:
    """The shape of a fade, drawn as on the timeline."""
    pm = QPixmap(w, h)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(CURVE, 1.6))
    n = 40
    vs = fadecurve.gain(kind, [u / n for u in range(n + 1)])
    p.drawPolyline(QPolygonF([QPointF(2 + (w - 4) * u / n, h - 2 - (h - 4) * float(v)) for u, v in enumerate(vs)]))
    p.end()
    return QIcon(pm)


class ShapeButton(QPushButton):
    """A fade type: dragged, it carries its shape; double-clicked, it gives it to the selection."""

    def __init__(self, kind: str, on_double, parent=None):
        super().__init__(" " + T(fadecurve.NAMES[kind]), parent)
        self.kind, self.on_double, self._press = kind, on_double, None
        self.setIcon(shape_icon(kind))
        self.setIconSize(QSize(26, 16))
        self.setCursor(Qt.OpenHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setToolTip(T("Drag it to a cut or to the start or end of a clip; double click: the selected fade or crossfade"))
        self.setStyleSheet("text-align:left; padding:4px 6px; font-size:12px;")

    def mousePressEvent(self, e) -> None:
        self._press = e.position().toPoint() if e.button() == Qt.LeftButton else None
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:
        if self._press is None or not (e.buttons() & Qt.LeftButton):
            return super().mouseMoveEvent(e)
        if (e.position().toPoint() - self._press).manhattanLength() < QApplication.startDragDistance():
            return None
        self._press = None
        self.setDown(False)
        md = QMimeData()
        md.setData(MIME, self.kind.encode("ascii"))
        drag = QDrag(self)
        drag.setMimeData(md)
        drag.setPixmap(self.grab())
        drag.setHotSpot(QPoint(14, self.height() // 2))
        drag.exec(Qt.CopyAction)
        return None

    def mouseDoubleClickEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self.on_double(self.kind)
        super().mouseDoubleClickEvent(e)


class EffectsPanel(QFrame):
    """The panel: one section per kind of effect (the fades; the audio: EQ Match; the subtitles: the forced
    track, S1)."""

    def __init__(self, on_double, on_eq_match=None, on_forced=None, parent=None):
        super().__init__(parent)
        self.setObjectName("effects")
        self.setStyleSheet("QFrame#effects { background:#202020; border:1px solid #2e2e2e; border-radius:6px; }")
        self.setFixedWidth(178)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(8, 8, 8, 8)
        self.lay.setSpacing(5)
        self.section(T("Fades"))
        self.buttons = [ShapeButton(k, on_double) for k in fadecurve.KINDS]
        for b in self.buttons:
            self.lay.addWidget(b)
        hint = QLabel(T("Drag one to a cut\nor to the edge of a clip"))
        hint.setStyleSheet("color:#6f7680; font-size:11px;")
        self.lay.addWidget(hint)
        self.lay.addSpacing(8)
        self.section(T("Audio"))
        self.eq_btn = QPushButton("EQ Match…")
        self.eq_btn.setFocusPolicy(Qt.NoFocus)
        self.eq_btn.setToolTip(T("The equalization of the selected reference audio ranges, as iZotope RX's EQ Match"))
        if on_eq_match is not None:
            self.eq_btn.clicked.connect(on_eq_match)
        self.lay.addWidget(self.eq_btn)
        self.lay.addSpacing(8)
        self.section(T("Subtitles"))
        self.forced_btn = QPushButton("＋ " + T("Forced subtitles track"))
        self.forced_btn.setFocusPolicy(Qt.NoFocus)
        self.forced_btn.setToolTip(T("Forced subtitles: of complete subtitles timed to the reference, only the lines where the reference audio plays"))
        if on_forced is not None:
            self.forced_btn.clicked.connect(on_forced)
        self.lay.addWidget(self.forced_btn)
        self.lay.addStretch(1)

    def section(self, title: str) -> None:
        label = QLabel(title)
        label.setStyleSheet("color:#9aa1ab; font-size:12px;")
        self.lay.addWidget(label)
