"""The smaller pieces of the editor: the style of its tools, the colour swatches of the legend, typed timecodes, the level meters and the place of the viewer."""

from __future__ import annotations

import time

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QWidget,
)

from .. import theme
from ..i18n import T
from ..timeline import RULER

# the controls of the selection (small buttons, labels in grey)
TOOLS_STYLE = f"""
QWidget#tools QPushButton {{ padding:3px 9px; font-size:12px; min-height:17px; }}
QWidget#tools QPushButton:checked {{ background:{theme.ACCENT}; border-color:{theme.ACCENT}; color:#ffffff; }}
QWidget#tools QLabel {{ font-size:12px; color:#c9ced6; }}
QWidget#tools QLabel[muted="true"] {{ color:{theme.MUTED}; }}
QWidget#tools QLineEdit {{ padding:3px 6px; font-size:12px; min-height:24px; }}
"""


SWATCH = {"ok": theme.OK, "srcaudio": theme.SOURCE_AUDIO, "targetaudio": theme.TARGET_AUDIO, "unverified": theme.UNVERIFIED,
          "diff": theme.DIFF, "edited": theme.SOURCE_AUDIO, "image": theme.IMAGE}  # fmt: skip


def swatch(key: str, text: str) -> QWidget:
    """A colour of the legend and its name (.legend > span: .sw + text)."""
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(6)
    box = QLabel()
    box.setFixedSize(10, 10)
    extra = "border-top:3px solid #f2f2f2;" if key == "edited" else ""
    box.setStyleSheet(f"background:{SWATCH.get(key, theme.OK)}; border-radius:3px; {extra}")
    lab = QLabel(text)
    lab.setStyleSheet("color:#c9ced6; font-size:12px;")
    lay.addWidget(box)
    lay.addWidget(lab)
    return w


def parse_tc(text: str, fps: float):
    """A time typed in the corner: h:mm:ss:ff as the ruler counts it, or digits only (hhmmssff)."""
    import re

    text = str(text).strip()
    if not text:
        return None
    if text.isdigit():
        p = text.rjust(8, "0")
        parts = [p[:-6], p[-6:-4], p[-4:-2], p[-2:]]
    else:
        parts = re.split(r"[:;.,]", text)
    try:
        n = [float(x) for x in parts]
    except ValueError:
        return None
    while len(n) < 4:
        n.insert(0, 0.0)
    h, m, sec, f = n[-4:]
    nom = round(fps)
    return (((h * 60 + m) * 60 + sec) * nom + f) / fps


class Meters(QWidget):
    """The level meters on the right of the timeline: one per channel of the audio being played,
    from -60 to 0 dBFS, green / yellow from -12 / red from -3, the highest point of the last 1.5 s and a light
    that stays on when it reached 0 dB (a click clears it)."""

    W, GAP, SCALE, MIN = 14, 3, 26, -60

    def __init__(self, timeline):
        super().__init__()
        self.tl = timeline
        self.names, self.lv, self.hold, self.hold_t, self.clip, self.t = [], [], [], [], [], 0.0
        self.font_small = QFont(self.font())
        self.font_small.setPixelSize(10)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(T("Level of each channel of the audio being played (click: clear the clip lights)"))
        self._resize()

    def _resize(self) -> None:
        n = len(self.names)
        self.setFixedSize(n * (self.W + self.GAP) + self.SCALE if n else 0, self.tl.rows()["height"])

    def update_levels(self, levels, names) -> None:
        now = time.monotonic()
        dt = now - self.t if self.t else 0.0
        self.t = now
        if list(names) != self.names:
            self.names = list(names)
            k = len(self.names)
            self.lv, self.hold, self.hold_t, self.clip = [self.MIN] * k, [self.MIN] * k, [0.0] * k, [False] * k
        for k in range(len(self.names)):
            v = max(self.MIN, levels[k]) if levels else self.MIN
            self.lv[k] = max(v, self.lv[k] - 30 * dt)  # it rises at once and falls at 30 dB per second
            if v >= self.hold[k] or now - self.hold_t[k] > 1.5:
                self.hold[k], self.hold_t[k] = v, now
            if levels and levels[k] >= -0.1:
                self.clip[k] = True
        if self.width() != (len(self.names) * (self.W + self.GAP) + self.SCALE if self.names else 0):
            self._resize()
        self.update()

    def mousePressEvent(self, _e) -> None:
        self.clip = [False] * len(self.names)
        self.update()

    def paintEvent(self, _e) -> None:
        n = len(self.names)
        if not n:
            return
        g = QPainter(self)
        g.setFont(self.font_small)
        H = self.height()
        top, bottom = RULER + 12, H - 16

        def y(db):
            return bottom - (max(self.MIN, min(0, db)) - self.MIN) / -self.MIN * (bottom - top)

        for k, name in enumerate(self.names):
            x = k * (self.W + self.GAP)
            g.fillRect(QRectF(x, RULER + 2, self.W, 6), QColor("#ef5a52" if self.clip[k] else "#2a2e35"))  # the clip light
            g.fillRect(QRectF(x, top, self.W, bottom - top), QColor("#0e1013"))
            lv = self.lv[k]
            for a, b, col in ((self.MIN, -12, "#3fb56b"), (-12, -3, "#e8c93a"), (-3, 0, "#ef5a52")):
                if lv <= a:
                    break
                g.fillRect(QRectF(x, y(min(lv, b)), self.W, y(a) - y(min(lv, b))), QColor(col))
            h = self.hold[k]
            if h > self.MIN:
                g.fillRect(QRectF(x, round(y(h)) - 1, self.W, 2), QColor("#ef5a52" if h > -3 else "#e8c93a" if h > -12 else "#3fb56b"))
            g.setPen(QColor("#9aa1ad"))
            g.drawText(QRectF(x - 4, H - 14, self.W + 8, 14), Qt.AlignCenter, name)
        sx = n * (self.W + self.GAP) + 1
        g.setPen(QColor("#9aa1ad"))
        for db in (0, -6, -12, -18, -24, -36, -48, -60):
            g.drawText(QRectF(sx, y(db) - 7, self.SCALE, 14), Qt.AlignLeft | Qt.AlignVCenter, str(db))
        g.drawText(QRectF(sx, H - 14, self.SCALE, 14), Qt.AlignLeft | Qt.AlignVCenter, "dB")


MODES = (("side", "Side by side"), ("pip", "PIP"), ("wipe", "Wipe"), ("overlay", "Overlaid"), ("diff", "Difference"))


class Viewer(QWidget):
    """Where the player sits: it fills the space it is given."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.player = None
        self.setStyleSheet("background:#0c0e12;")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)  # (it fills the stage; it never pushes the layout)

    def set_player(self, player) -> None:
        if self.player is not None:
            self.player.shutdown()
            self.player.setParent(None)
            self.player.deleteLater()
        self.player = player
        player.setParent(self)
        player.setGeometry(self.rect())
        player.show()

    def resizeEvent(self, _e) -> None:
        if self.player is not None:
            self.player.setGeometry(self.rect())


class SplitHandle(QWidget):
    """Between the pictures and the timeline (as in Premiere): dragged up, the timeline gets taller (all its tracks
    together, keeping their proportions) and the pictures smaller; dragged down, the other way. Double click: the
    usual heights. Nothing is drawn on it but a lighter band while the mouse is over it."""

    MIN_PICTURES = 160  # px the pictures keep at least

    def __init__(self, timeline, stage, parent=None):
        super().__init__(parent)
        self.tl, self.stage, self.start, self.hover = timeline, stage, None, False
        self.setFixedHeight(8)
        self.setCursor(Qt.SizeVerCursor)
        self.setToolTip(T("Drag to give the timeline more or less height; double click: the usual heights"))

    def enterEvent(self, _e) -> None:
        self.hover = True
        self.update()

    def leaveEvent(self, _e) -> None:
        self.hover = False
        self.update()

    def paintEvent(self, _e) -> None:
        if self.hover or self.start is not None:
            g = QPainter(self)
            g.fillRect(self.rect().adjusted(0, 2, 0, -2), QColor("#2e3440"))
            g.end()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            from ..timeline.heights import RESIZABLE

            self.start = (e.globalPosition().y(), {k: self.tl.track_h[k] for k in RESIZABLE}, self.stage.height())

    def mouseMoveEvent(self, e) -> None:
        if self.start is None:
            return
        from ..timeline.heights import MIN_H

        y0, base, pictures = self.start
        total0 = sum(base.values())
        total = total0 - (e.globalPosition().y() - y0)
        total = max(sum(MIN_H.values()), min(total, total0 + max(0, pictures - self.MIN_PICTURES)))
        self.tl.scale_tracks(total, base)

    def mouseReleaseEvent(self, _e) -> None:
        if self.start is not None:
            self.start = None
            self.tl.save_heights()
            self.update()

    def mouseDoubleClickEvent(self, _e) -> None:
        self.start = None
        self.tl.reset_heights()
