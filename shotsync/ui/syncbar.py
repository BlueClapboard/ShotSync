"""The sync bar and the list "To review" of the analysis view, drawn with QPainter as the former web page drew them
(app.js, style.css): the picture and audio lanes, the time axis, the start marker of the preview, the
line under the mouse, the playhead, where the running analysis is, three ways to see it and the zoom."""

from __future__ import annotations

import base64
import threading

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .i18n import T
from .syncmodel import SyncModel
from .widgets import Overlay, Segmented

COLORS = {"ok": theme.OK, "image": theme.IMAGE, "unverified": theme.UNVERIFIED, "targetaudio": theme.TARGET_AUDIO,
          "srcaudio": theme.SOURCE_AUDIO, "diff": theme.DIFF, "seg-a": "#5d6fa8", "seg-b": "#4a5a8c"}  # fmt: skip
ON_TOP = ("diff", "targetaudio")  # (z-index 1 on the page)
CHIP = {"diff": "#d9bf5f", "unverified": "#e58b8b", "image": "#8fbfa3", "audible": "#f0a35a", "ok": "#7fc79c", "found": "#7fb8e6"}
LANE_H, LANE_GAP, LABEL_W = 28, 6, 74  # (the label column: 64 px + 10 px of gap)
TOP, AXIS_H = 19, 16
MIN_SPAN = 2.0  # seconds shown at most zoom


class SyncBar(QWidget):
    """The two lanes (picture, audio), the axis and the lines over them."""

    mark_changed = Signal()

    def __init__(self, model: SyncModel):
        super().__init__()
        self.m = model
        self.view = None  # (a, b) in seconds, None: the whole film
        self.mode = "sync"  # sync | segments | overlay
        self.mark = self.hover = self.playhead = None
        self.highlight = None  # (a, b) of the row of "To review" under the mouse
        self.click = self.drag = None
        self.setMouseTracking(True)
        self.setFixedHeight(TOP + 2 * LANE_H + LANE_GAP + 6 + AXIS_H)
        self.setCursor(Qt.CrossCursor)
        self.font_small = QFont(self.font())
        self.font_small.setPixelSize(11)

    # --- geometry
    def span(self):
        D = self.m.duration or 1.0
        return self.view if self.view else (0.0, D)

    def lane_rect(self, i: int) -> QRectF:
        return QRectF(LABEL_W, TOP + i * (LANE_H + LANE_GAP), max(10.0, self.width() - LABEL_W), LANE_H)

    def x(self, t: float) -> float:
        a, b = self.span()
        r = self.lane_rect(0)
        return r.left() + (t - a) / (b - a) * r.width()

    def t(self, x: float) -> float:
        a, b = self.span()
        r = self.lane_rect(0)
        return a + (x - r.left()) / r.width() * (b - a)

    def lane_time(self, x: float):
        r = self.lane_rect(0)
        if x < r.left() - 2 or x > r.right() + 2:
            return None
        return max(0.0, min(self.m.duration, self.t(x)))

    def zoom_at(self, t: float, factor: float) -> None:
        D = self.m.duration
        if not D:
            return
        a, b = self.span()
        span = min(D, max(MIN_SPAN, (b - a) * factor))
        a = t - (t - a) * (span / (b - a))
        a = max(0.0, min(D - span, a))
        self.view = None if span >= D - 1e-6 else (a, a + span)
        self.update()
        self.parent_changed()

    def parent_changed(self) -> None:
        p = self.parent()
        while p is not None and not hasattr(p, "bar_changed"):
            p = p.parent()
        if p is not None:
            p.bar_changed()

    # --- drawing
    def paintEvent(self, _e) -> None:
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing, False)
        m = self.m
        labels = (T("Picture"), T("Audio"))
        g.setFont(self.font_small)
        for i in range(2):
            r = self.lane_rect(i)
            g.setPen(QColor(theme.MUTED))
            g.drawText(QRectF(0, r.top(), 64, r.height()), Qt.AlignVCenter | Qt.AlignLeft, labels[i])
            path = QPainterPath()
            path.addRoundedRect(r, 6, 6)
            g.fillPath(path, QColor("#262b33"))
        D = m.duration
        if D:
            if self.mode == "segments":
                segs = m.segment_bars()
                lanes = ([s[:4] for s in segs], [s[:4] for s in segs])
            else:
                lanes = m.lanes()
            a0, b0 = self.span()
            for i, bars in enumerate(lanes):
                r = self.lane_rect(i)
                path = QPainterPath()
                path.addRoundedRect(r, 6, 6)
                g.save()
                g.setClipPath(path)
                for top in (False, True):
                    for cls, a, b, _tip in bars:
                        if (cls in ON_TOP) != top or b < a0 or a > b0:
                            continue
                        x0, x1 = self.x(max(a, a0)), self.x(min(b, b0))
                        col = QColor(COLORS.get(cls, theme.OK))
                        if cls == "provisional":
                            col = QColor(theme.OK)
                            col.setAlphaF(0.45)
                        g.fillRect(QRectF(x0, r.top(), max(x1 - x0, 0) + 1, r.height()), col)
                if self.mode == "segments":
                    g.setPen(QColor("#e8eaed"))
                    for cls, a, b, _tip, num in m.segment_bars():
                        if b <= a0 or a >= b0:
                            continue
                        x0, x1 = self.x(max(a, a0)), self.x(min(b, b0))
                        if x1 - x0 > g.fontMetrics().horizontalAdvance(num) + 4:
                            g.drawText(QRectF(x0, r.top(), x1 - x0, r.height()), Qt.AlignCenter, num)
                for mk in m.markers:  # the markers put in the editor, over both lanes
                    t, color = mk[0], (mk[2] if len(mk) > 2 else None) or "#f2c94c"
                    if a0 <= t <= b0:
                        g.fillRect(QRectF(self.x(t) - 1, r.top(), 2, r.height()), QColor(color))
                g.restore()
            if self.mode == "overlay":  # each segment framed over both lanes
                g.setRenderHint(QPainter.Antialiasing, True)
                pen = QPen(QColor(255, 255, 255, 64), 1.5)
                g.setPen(pen)
                g.setBrush(Qt.NoBrush)
                top, bottom = self.lane_rect(0).top(), self.lane_rect(1).bottom()
                for a, b, _off in m.known_segments():
                    if b > a0 and a < b0:
                        x0, x1 = self.x(max(a, a0)), self.x(min(b, b0))
                        g.drawRoundedRect(QRectF(x0, top, max(x1 - x0, 2), bottom - top), 6, 6)
                g.setRenderHint(QPainter.Antialiasing, False)
            # the axis
            g.setPen(QColor("#7d8492"))
            y = self.lane_rect(1).bottom() + 6
            w = self.lane_rect(0).width()
            for f in (0, 0.25, 0.5, 0.75, 1):
                text = m.tc(a0 + f * (b0 - a0))
                tw = g.fontMetrics().horizontalAdvance(text)
                x = LABEL_W + f * w - (0 if f == 0 else tw if f == 1 else tw / 2)
                g.drawText(QPointF(x, y + 12), text)
        self._draw_lines(g)

    def _draw_lines(self, g: QPainter) -> None:
        m = self.m
        if not m.duration:
            return
        a0, b0 = self.span()
        top, bottom = self.lane_rect(0).top(), self.lane_rect(1).bottom()
        at = m.cursor_at()  # where the running analysis is
        if at is not None and a0 <= at <= b0:
            r = self.lane_rect(1 if m.phase == "audio" else 0)
            col = QColor("#ffffff")
            col.setAlphaF(0.8)
            g.fillRect(QRectF(self.x(at), r.top(), 2, r.height()), col)
        if self.highlight:
            a, b = self.highlight
            if not (b < a0 or a > b0):
                g.setRenderHint(QPainter.Antialiasing, True)
                x0 = self.x(max(a, a0))
                w = self.x(min(b, b0)) - x0 + 1
                g.setPen(QPen(QColor(0, 0, 0, 140), 6))
                g.setBrush(Qt.NoBrush)
                rect = QRectF(x0 - 2, top - 2, w + 4, bottom - top + 4)
                g.drawRoundedRect(rect, 5, 5)
                g.setPen(QPen(QColor("#ffffff"), 2))
                g.setBrush(QColor(255, 255, 255, 36))
                g.drawRoundedRect(rect, 5, 5)
                g.setRenderHint(QPainter.Antialiasing, False)
        if self.playhead is not None and a0 <= self.playhead <= b0:
            g.fillRect(QRectF(self.x(self.playhead) - 1, top, 2, bottom - top), QColor("#f2c94c"))
        for t, line, label_bg, label_fg, above in ((self.mark, QColor("#5aa2ff"), QColor("#2f6fd0"), QColor("#ffffff"), True),
                                                   (self.hover, QColor(255, 255, 255, 190), QColor("#11151b"), QColor("#e8eaed"), False)):  # fmt: skip
            if t is None or not (a0 <= t <= b0):
                continue
            x = self.x(t)
            g.fillRect(QRectF(x - (1 if above else 0.5), top, 2 if above else 1, bottom - top), line)
            text = m.tc(t)
            g.setFont(self.font_small)
            tw = g.fontMetrics().horizontalAdvance(text) + 10
            lx = x - tw / 2
            frac = (t - a0) / (b0 - a0)
            if frac < 0.06:
                lx = x
            elif frac > 0.94:
                lx = x - tw
            ly = top - 19 if above else bottom + 3
            box = QRectF(lx, ly, tw, 16)
            g.setRenderHint(QPainter.Antialiasing, True)
            g.setPen(QPen(QColor("#3a404a"), 1) if not above else Qt.NoPen)
            g.setBrush(label_bg)
            g.drawRoundedRect(box, 4, 4)
            g.setRenderHint(QPainter.Antialiasing, False)
            g.setPen(label_fg)
            g.drawText(box, Qt.AlignCenter, text)

    # --- mouse
    def wheelEvent(self, e) -> None:
        if not self.m.duration:
            return
        self.zoom_at(self.t(e.position().x()), 0.8 if e.angleDelta().y() > 0 else 1.25)

    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.LeftButton:
            return
        self.click = (e.position().x(), e.position().y())
        self.drag = (e.position().x(), self.view) if self.view else None

    def mouseMoveEvent(self, e) -> None:
        x = e.position().x()
        if self.drag:
            x0, (a, b) = self.drag
            if abs(x - x0) > 4:
                self.setCursor(Qt.ClosedHandCursor)
            D, span = self.m.duration, b - a
            na = max(0.0, min(D - span, a - (x - x0) / self.lane_rect(0).width() * span))
            self.view = (na, na + span)
            self.parent_changed()
        self.hover = self.lane_time(x) if self.m.duration else None
        self.update()
        tip = self._tip_at(x, e.position().y())
        if tip:
            QToolTip.showText(e.globalPosition().toPoint(), tip, self)
        else:
            QToolTip.hideText()

    def mouseReleaseEvent(self, e) -> None:
        c, self.click, self.drag = self.click, None, None
        self.setCursor(Qt.CrossCursor)
        if not c or abs(e.position().x() - c[0]) > 4 or abs(e.position().y() - c[1]) > 4 or not self.m.duration:
            return
        t = self.lane_time(e.position().x())
        if t is not None:
            self.mark = t
            self.update()
            self.mark_changed.emit()

    def leaveEvent(self, _e) -> None:
        self.hover = None
        self.update()

    def _tip_at(self, x: float, y: float):
        if not self.m.duration:
            return None
        t = self.t(x)
        lanes = (self.m.segment_bars(),) * 2 if self.mode == "segments" else self.m.lanes()
        for i, bars in enumerate(lanes):
            if self.lane_rect(i).contains(QPointF(x, y)):
                for bar in reversed(sorted(bars, key=lambda b: b[0] in ON_TOP)):
                    if bar[1] <= t <= bar[2]:
                        return bar[3]
        return None


SMALL = "padding:2px 9px; font-size:12px; min-height:18px;"  # (.zoom button, .player button: 2px 9px, 12px)


def legend_item(sw: str, text: str) -> QWidget:
    """A colour of the legend and its name (.legend > span)."""
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(6)
    boxes = QHBoxLayout()
    boxes.setSpacing(0)
    for one in (("seg-a", "seg-b") if sw == "seg" else (sw,)):
        box = QLabel()
        box.setFixedSize(10, 10)
        style = {"gap": "background:#262b33; border:1px solid #3a404a;",
                 "box": "background:transparent; border:1.5px solid rgba(255,255,255,115);"}.get(one, f"background:{COLORS.get(one)};")  # fmt: skip
        box.setStyleSheet(style + "border-radius:3px;")
        boxes.addWidget(box)
    lay.addLayout(boxes)
    lab = QLabel(text)
    lab.setStyleSheet("color:#c9ced6; font-size:12px;")
    lay.addWidget(lab)
    return w


class SyncPanel(QFrame):
    """The panel "Sync": its head (status, summary, the three views, the zoom), the bar, the legend and the
    preview buttons (as #sync of the page)."""

    def __init__(self, view, model: SyncModel):
        super().__init__()
        self.setObjectName("panel")
        self.v = view
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(0)
        head = QHBoxLayout()
        head.setSpacing(12)
        title = QLabel(T("Sync"))
        title.setProperty("heading", True)
        head.addWidget(title)
        self.status = QLabel()
        head.addWidget(self.status)
        head.addStretch(1)
        self.summary = QLabel()
        self.summary.setStyleSheet(f"color:{theme.MUTED}; font-size:12px;")
        head.addWidget(self.summary)
        self.modes = Segmented([("sync", T("Sync")), ("segments", T("Segments")), ("overlay", T("Overlaid"))], "sync", "view")
        self.modes.chosen.connect(self.set_mode)
        head.addWidget(self.modes)
        zoom = QHBoxLayout()
        zoom.setSpacing(4)
        zoom_tip = T("Zoom: mouse wheel over the bar or these buttons; drag the bar to move")
        for text, tip, fn in (("−", "Zoom out", lambda: self.zoom(2)), ("+", "Zoom in", lambda: self.zoom(0.5))):
            b = QPushButton(text)
            b.setToolTip(T(tip))
            b.setStyleSheet(SMALL)
            b.clicked.connect(fn)
            zoom.addWidget(b)
        self.whole = QPushButton(T("Whole film"))
        self.whole.setStyleSheet(SMALL)
        self.whole.clicked.connect(self.whole_film)
        zoom.addWidget(self.whole)
        zw = QWidget()
        zw.setLayout(zoom)
        zoom.setContentsMargins(0, 0, 0, 0)
        zw.setToolTip(zoom_tip)
        head.addWidget(zw)
        lay.addLayout(head)
        self.bar = SyncBar(model)
        lay.addWidget(self.bar)
        foot = QHBoxLayout()  # (.bar-foot)
        foot.setSpacing(16)
        self.legend = QHBoxLayout()
        self.legend.setSpacing(14)
        foot.addLayout(self.legend, 1)
        player = QHBoxLayout()  # (.player)
        player.setSpacing(4)
        self.play = QPushButton("▶ " + T("Preview"))
        self.play.setStyleSheet(f"QPushButton {{ background:{theme.ACCENT}; border-color:{theme.ACCENT}; color:#ffffff; font-weight:600; padding:2px 9px; font-size:12px; min-height:18px; }}"
                                f"QPushButton:disabled {{ background:#26344a; border-color:#26344a; color:#7d8696; }}")  # fmt: skip
        self.play.setToolTip(T("Plays the synced film in the preview window from the original files (nothing is generated), from the marker. Click on the bar to place the marker."))
        player.addWidget(self.play)
        self.jumps = []
        for text, tip, delta in (("◀ 10 s", "Back 10 s", -10), ("10 s ▶", "Forward 10 s", 10), ("1 min ▶", "Forward 1 min", 60)):
            b = QPushButton(text)
            b.setToolTip(T(tip))
            b.setStyleSheet(SMALL)
            b.setEnabled(False)
            b.clicked.connect(lambda _c=False, d=delta: view.play_jump(d))
            self.jumps.append(b)
            player.addWidget(b)
        foot.addLayout(player)
        foot.setAlignment(player, Qt.AlignTop)
        lay.addSpacing(12)
        lay.addLayout(foot)
        self.mode = "sync"
        self.set_mode(str(view.settings.value("view_mode", "sync")))

    def set_mode(self, key: str) -> None:
        if key not in ("sync", "segments", "overlay"):
            key = "sync"
        self.mode = self.bar.mode = key
        self.v.settings.setValue("view_mode", key)
        self.modes.choose(key)
        while self.legend.count():
            it = self.legend.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        sync = [("ok", "Synced / validated by the waveform"), ("srcaudio", "Source audio not validated"), ("targetaudio", "Target audio"),
                ("unverified", "Range not confirmed"), ("diff", "Edit difference")]  # fmt: skip
        items = {"sync": sync, "overlay": sync + [("box", "Segment")], "segments": [("seg", "Segment (number)"), ("gap", "No segment")]}
        for sw, text in items[key]:
            self.legend.addWidget(legend_item(sw, T(text)))
        self.legend.addStretch(1)
        self.bar.update()

    def zoom(self, factor: float) -> None:
        a, b = self.bar.span()
        self.bar.zoom_at((a + b) / 2, factor)

    def whole_film(self) -> None:
        self.bar.view = None
        self.bar.update()
        self.v.bar_changed()

    def set_status(self, text: str, kind: str = "") -> None:
        color = {"running": theme.WARN, "ok": theme.GOOD, "bad": theme.BAD}.get(kind, theme.MUTED)
        self.status.setStyleSheet(f"color:{color}; font-size:12px;")
        self.status.setText(text)


class ReviewRow(QFrame):
    def __init__(self, panel, x: dict, tc):
        super().__init__()
        self.panel, self.x = panel, x
        self.setObjectName("reviewrow")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 7, 0, 7)
        lay.setSpacing(12)
        when = QLabel(tc(x["a"]))
        when.setFixedWidth(78)
        when.setStyleSheet("color:#c9ced6;")
        lay.addWidget(when)
        what = QLabel(x["what"])
        what.setWordWrap(True)
        what.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        lay.addWidget(what, 1)
        validated = x.get("validated")
        chip = QLabel(T("Validated") if validated else x["type"])
        chip.setFixedWidth(150)
        chip.setWordWrap(True)
        chip.setStyleSheet(f"color:{CHIP['ok' if validated else x['cls']] if (validated or x['cls'] in CHIP) else theme.TEXT}; font-size:12px; font-weight:600;")
        lay.addWidget(chip)
        for text, fn in ((T("See"), lambda: panel.v.show_frames((x["a"] + x["b"]) / 2)), (T("Listen"), lambda: panel.v.listen(x["a"]))):
            b = QPushButton(text)
            b.setStyleSheet("padding:4px 10px; font-size:12px; min-height:17px;")
            b.clicked.connect(fn)
            lay.addWidget(b)
        if validated:  # (.review-row.validated: opacity .6)
            fx = QGraphicsOpacityEffect(self)
            fx.setOpacity(0.6)
            self.setGraphicsEffect(fx)

    def enterEvent(self, _e) -> None:
        self.setStyleSheet(self.styleSheet() + "QFrame#reviewrow { background:#252a33; }")
        self.panel.v.highlight(self.x["a"], self.x["b"])

    def leaveEvent(self, _e) -> None:
        self.setStyleSheet(self.styleSheet().replace("QFrame#reviewrow { background:#252a33; }", ""))
        self.panel.v.highlight(None, None)


class ReviewPanel(QFrame):
    """The panel "To review": the points worth checking, each with See (the two frames) and Listen."""

    def __init__(self, view, model: SyncModel):
        super().__init__()
        self.setObjectName("panel")
        self.v, self.m = view, model
        self.show_all = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 12)
        head = QHBoxLayout()
        title = QLabel(T("To review"))
        title.setProperty("heading", True)
        head.addWidget(title)
        head.addStretch(1)
        self.count = QLabel()
        self.count.setObjectName("info")
        self.count.setTextFormat(Qt.RichText)
        self.count.linkActivated.connect(self.toggle_all)
        head.addWidget(self.count)
        lay.addLayout(head)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        lay.addWidget(self.scroll, 1)
        self.render()

    def toggle_all(self, _link=None) -> None:
        self.show_all = not self.show_all
        self.render()

    def render(self) -> None:
        m = self.m
        items, hidden = m.review_items() if (m.audio_final or m.segments) else ([], [])
        lst = sorted(items + [{**x, "validated": True} for x in hidden], key=lambda x: x["a"]) if self.show_all else items
        text = T("{0} points", len(items)) if items else ""
        if hidden:
            link = T("{0} validated ones shown · Hide" if self.show_all else "{0} validated ones hidden · Show", len(hidden))
            text += f' · <a href="#" style="color:{theme.MUTED}; text-decoration:underline;">{link}</a>'
        self.count.setText(text)
        inner = QWidget()
        col = QVBoxLayout(inner)
        col.setContentsMargins(0, 0, 8, 0)
        col.setSpacing(0)
        if lst:
            for i, x in enumerate(lst[:400]):
                if i:
                    line = QFrame()
                    line.setFixedHeight(1)
                    line.setStyleSheet("background:#272b32;")
                    col.addWidget(line)
                col.addWidget(ReviewRow(self, x, m.tc))
        else:
            empty = QLabel(T("Nothing to review" if m.duration else "The points to review will appear here after the analysis"))
            empty.setObjectName("info")
            col.addWidget(empty)
        col.addStretch(1)
        self.scroll.setWidget(inner)


class FrameBox(QLabel):
    """A box of 16:9 with a frame fitted inside it and centred (.frames .box)."""

    def __init__(self, text: str):
        super().__init__(text)
        self.pm = None
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet(f"background:#000000; border-radius:6px; color:{theme.MUTED}; font-size:13px;")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, w: int) -> int:
        return int(w * 9 / 16)

    def set_picture(self, pm) -> None:
        self.pm = pm
        self.setText("")
        self.update()

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        if self.pm is not None:
            g = QPainter(self)
            g.setRenderHint(QPainter.SmoothPixmapTransform, True)
            s = self.pm.size().scaled(self.size(), Qt.KeepAspectRatio)
            g.drawPixmap(QRectF((self.width() - s.width()) / 2, (self.height() - s.height()) / 2, s.width(), s.height()),
                         self.pm, QRectF(self.pm.rect()))  # fmt: skip


class FramesDialog(Overlay):
    """"See" (.frames-window): the target frame and the source frame the analysis pairs with it, in two boxes
    of the same size side by side, source on the left, and a line for the note."""

    _ready = Signal(object)

    def __init__(self, parent, t: float, source: str, target: str, analysis: str, model: SyncModel):
        super().__init__(parent, T("Frames at {0}", model.tc(t)), 1360)
        self.m = model
        body = QVBoxLayout()
        body.setContentsMargins(22, 0, 22, 22)
        row = QHBoxLayout()
        row.setSpacing(14)
        self.boxes = {}
        for side, label in (("source", T("SOURCE")), ("target", T("TARGET"))):
            col = QVBoxLayout()
            col.setSpacing(6)
            pic = FrameBox(T("Loading…"))
            cap = QLabel(f"<b style='color:{theme.TEXT}'>{label}</b>")
            cap.setStyleSheet(f"color:{theme.MUTED}; font-size:12px;")
            col.addWidget(pic)
            col.addWidget(cap)
            row.addLayout(col)
            self.boxes[side] = (pic, cap, label)
        body.addLayout(row)
        self.note = QLabel()
        self.note.setStyleSheet(f"color:{theme.MUTED}; font-size:12px;")
        self.note.setWordWrap(True)
        self.note.setMinimumHeight(36)
        self.note.setContentsMargins(0, 10, 0, 0)
        body.addWidget(self.note)
        self.lay.addLayout(body)
        self._ready.connect(self._show)
        self.closed.connect(self.deleteLater)

        def run():
            from ..launcher.backend import compare_frames

            try:
                r = compare_frames(source, target, t, analysis)
            except Exception as e:  # noqa: BLE001 (shown in the window)
                r = {"error": str(e)}
            self._ready.emit(r)

        threading.Thread(target=run, daemon=True).start()

    def place(self) -> None:
        self.setGeometry(self.host.rect())
        r = self.rect()
        w = min(self.panel_w, r.width() - 40)
        box_w = (w - 44 - 14) / 2
        h = min(int(64 + box_w * 9 / 16 + 6 + 20 + 46 + 22), r.height() - 40)
        self.panel.setGeometry((r.width() - w) // 2, (r.height() - h) // 2, w, h)

    def _show(self, j: dict) -> None:
        if j.get("error"):
            for pic, _cap, _l in self.boxes.values():
                pic.setText("")
            self.note.setText(T("Cannot read: {0}", j["error"]))
            return
        from .syncmodel import tc

        def put(side, data, when, empty):
            pic, cap, label = self.boxes[side]
            if data:
                pic.set_picture(QPixmap.fromImage(QImage.fromData(base64.b64decode(data.split(",", 1)[1]))))
            else:
                pic.setText(empty)
            cap.setText(f"<b style='color:{theme.TEXT}'>{label}</b>" + (f" · {when}" if when else ""))

        put("source", j.get("source"), tc(j["source_t"], self.m.source_fps) if j.get("source") else "", T("no source frame"))
        put("target", j.get("target"), self.m.tc(j["t"]), T("the target frame could not be read"))
        if j.get("source") and not j.get("inside"):
            self.note.setText(T("This part of the target is not synced with the source. The source picture is only a guide."))
