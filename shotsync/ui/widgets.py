"""Small pieces shared by the main window and the editor: a layout that wraps its items onto more lines, the
segmented buttons, the icons (SVG), the toast and the overlay panels (windows drawn over the program window,
with a dark backdrop)."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLayout, QPushButton, QVBoxLayout, QWidget

from . import theme


def svg_pixmap(svg: str, size: int, color: str = "#cfcfcf", ratio: float = 2.0) -> QPixmap:
    """An SVG icon as a picture of size×size (logical px), currentColor and var(--…) replaced."""
    svg = svg.replace("currentColor", color).replace("var(--source)", theme.SOURCE).replace("var(--reference)", theme.REFERENCE)
    if "xmlns" not in svg:
        svg = svg.replace("<svg ", '<svg xmlns="http://www.w3.org/2000/svg" ', 1)
    r = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    pm = QPixmap(int(size * ratio), int(size * ratio))
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    r.render(p, QRectF(0, 0, size * ratio, size * ratio))
    p.end()
    pm.setDevicePixelRatio(ratio)
    return pm


def svg_icon(svg: str, size: int, color: str = "#cfcfcf", on_color: str | None = None) -> QIcon:
    icon = QIcon(svg_pixmap(svg, size, color))
    if on_color:
        icon.addPixmap(svg_pixmap(svg, size, on_color), QIcon.Normal, QIcon.On)
    return icon


class FlowLayout(QLayout):
    """Items in a row that wrap onto the next line when they do not fit (flex-wrap), vertically centred."""

    def __init__(self, parent=None, hspacing: int = 14, vspacing: int = 8):
        super().__init__(parent)
        self.items, self.h, self.v = [], hspacing, vspacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:
        self.items.append(item)

    def count(self) -> int:
        return len(self.items)

    def itemAt(self, i):
        return self.items[i] if 0 <= i < len(self.items) else None

    def takeAt(self, i):
        return self.items.pop(i) if 0 <= i < len(self.items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, w: int) -> int:
        return self._place(QRect(0, 0, w, 0), False)

    def setGeometry(self, rect) -> None:
        super().setGeometry(rect)
        self._place(rect, True)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        s = QSize()
        for it in self.items:
            s = s.expandedTo(it.minimumSize())
        m = self.contentsMargins()
        return s + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _place(self, rect, apply: bool) -> int:
        m = self.contentsMargins()
        outer = rect
        rect = QRect(rect.x() + m.left(), rect.y() + m.top(), max(0, rect.width() - m.left() - m.right()), rect.height())
        lines, line, x = [], [], rect.x()
        for it in self.items:
            if it.isEmpty():
                continue
            w = it.sizeHint().width()
            if line and x + w > rect.right() + 1:
                lines.append(line)
                line, x = [], rect.x()
            line.append(it)
            x += w + self.h
        if line:
            lines.append(line)
        y = rect.y()
        for ln in lines:
            hmax = max(it.sizeHint().height() for it in ln)
            x = rect.x()
            for it in ln:
                hint = it.sizeHint()
                if apply:
                    it.setGeometry(QRect(QPoint(x, y + (hmax - hint.height()) // 2), hint))
                x += hint.width() + self.h
            y += hmax + self.v
        return (y - self.v - outer.y() if lines else m.top()) + m.bottom()


SEG_STYLE = """
QFrame#seg { border:1px solid %(border)s; border-radius:%(radius)s; background:transparent; }
QFrame#seg QPushButton { border:0; border-radius:0; background:transparent; color:%(fg)s; padding:%(pad)s; font-size:%(size)s; min-height:%(lh)s; }
QFrame#seg QPushButton[mid="true"] { border-left:%(sep)s; }
QFrame#seg QPushButton:hover:!checked { color:%(text)s; }
QFrame#seg QPushButton:checked { background:%(sel)s; color:#ffffff; }
QFrame#seg QPushButton[first="true"] { border-top-left-radius:%(inner)s; border-bottom-left-radius:%(inner)s; }
QFrame#seg QPushButton[last="true"] { border-top-right-radius:%(inner)s; border-bottom-right-radius:%(inner)s; }
"""
SEG_KINDS = {  # (.seg of the editor; #language; .view-mode of the sync bar)
    "seg": {"border": "#363c47", "radius": "8px", "fg": theme.MUTED, "pad": "5px 12px", "size": "12.5px", "sep": "1px solid #363c47", "sel": theme.ACCENT, "lh": "18px"},
    "lang": {"border": "#363c47", "radius": "8px", "fg": theme.MUTED, "pad": "7px 10px", "size": "12px; font-weight:700", "sep": "0", "sel": "#2b3440", "lh": "17px"},
    "view": {"border": theme.BORDER, "radius": "6px", "fg": theme.TEXT, "pad": "2px 10px", "size": "12px", "sep": "0", "sel": theme.ACCENT, "lh": "18px"},
}


class Segmented(QFrame):
    """Buttons joined in one box, the chosen one in blue (the editor's view modes; the language EN / ES; the three
    views of the sync bar)."""

    chosen = Signal(str)

    def __init__(self, items, current: str, kind: str = "seg"):
        super().__init__()
        self.setObjectName("seg")
        k = SEG_KINDS[kind]
        # the end buttons follow the curve of the box (1 px less, inside its border): the chosen one keeps its
        # rounded corners instead of filling them square
        inner = f"{max(0, int(k['radius'].rstrip('px')) - 1)}px"
        self.setStyleSheet(SEG_STYLE % {**k, "text": theme.TEXT, "inner": inner})
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.buttons = {}
        for i, (key, text) in enumerate(items):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            if i:
                b.setProperty("mid", True)
            b.setProperty("first", i == 0)
            b.setProperty("last", i == len(items) - 1)
            b.clicked.connect(lambda _c=False, k=key: self.choose(k, emit=True))
            lay.addWidget(b)
            self.buttons[key] = b
        self.choose(current)

    def choose(self, key: str, emit: bool = False) -> None:
        for k, b in self.buttons.items():
            b.setChecked(k == key)
        if emit:
            self.chosen.emit(key)


class IconButton(QPushButton):
    """A square button with an icon and, optionally, a dot in its corner (something to see in the log or in the
    advanced settings)."""

    def __init__(self, svg: str, tip: str, dot_color: str = "", size: int = 36, icon: int = 18):
        super().__init__()
        self.setFixedSize(size, size)
        self.setIcon(svg_icon(svg, icon, theme.TEXT))
        self.setIconSize(QSize(icon, icon))
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.setStyleSheet(f"padding:0; min-height:{size - 2}px; min-width:{size - 2}px;")
        self.dot_color, self.dot = dot_color, False

    def set_dot(self, on: bool) -> None:
        if on != self.dot:
            self.dot = on
            self.update()

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        if self.dot:
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(self.dot_color))
            p.drawEllipse(QRectF(self.width() - 13, 5, 8, 8))


class Toast(QLabel):
    """A short message at the bottom centre of a window."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setStyleSheet(f"background:#333333; border:1px solid #555555; border-radius:8px; padding:8px 14px; color:{theme.TEXT};")
        self.hide()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)

    def show_text(self, text: str, ms: int = 2500) -> None:
        self.setText(text)
        self.adjustSize()
        w = self.parentWidget()
        self.move((w.width() - self.width()) // 2, w.height() - self.height() - 18)
        self.show()
        self.raise_()
        self.timer.start(ms)


class Overlay(QWidget):
    """A window drawn over the program window: a dark backdrop over all of it and a panel (centred,
    or on the right as the drawer of the advanced settings). A click on the backdrop or Esc closes it."""

    closed = Signal()

    def __init__(self, host: QWidget, title: str, width: int = 900, drawer: bool = False, alpha: float = 0.6, full_height: bool = False,
                 closable: bool = True):
        super().__init__(host)
        self.host, self.panel_w, self.drawer, self.alpha, self.full = host, width, drawer, alpha, full_height
        self.panel = QFrame(self)
        self.panel.setObjectName("overlaypanel")
        border = "border:0; border-left:1px solid #2c313a; border-radius:0;" if drawer else "border:1px solid #2c313a; border-radius:12px;"
        self.panel.setStyleSheet("QFrame#overlaypanel { background:#1b1e24; %s }" % border)
        self.lay = QVBoxLayout(self.panel)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(22, 18, 22, 10)
        self.title = QLabel(title)
        self.title.setProperty("heading", True)
        head.addWidget(self.title)
        head.addStretch(1)
        close = QPushButton("✕")
        close.setFixedSize(36, 36)
        close.setStyleSheet("padding:0; min-height:34px; min-width:34px;")
        close.setFocusPolicy(Qt.NoFocus)
        close.clicked.connect(self.close_overlay)
        head.addWidget(close)
        close.setVisible(closable)
        self.lay.addLayout(head)
        host.installEventFilter(self)
        self.setFocusPolicy(Qt.StrongFocus)
        self.hide()

    def eventFilter(self, obj, ev) -> bool:
        if obj is self.host and ev.type() == ev.Type.Resize and self.isVisible():
            self.place()
        return False

    def place(self) -> None:
        self.setGeometry(self.host.rect())
        r = self.rect()
        if self.drawer:
            w = min(self.panel_w, r.width())
            self.panel.setGeometry(r.width() - w, 0, w, r.height())
            return
        w = min(self.panel_w, r.width() - 48)
        if self.full:
            h = r.height() - 48
        else:
            self.panel.setFixedWidth(w)
            h = min(max(self.panel.sizeHint().height(), self.panel.heightForWidth(w)), r.height() - 48)
            self.panel.setMinimumWidth(0)
            self.panel.setMaximumWidth(16777215)
        self.panel.setGeometry((r.width() - w) // 2, (r.height() - h) // 2, w, h)

    def open(self) -> None:
        self.place()
        self.show()
        self.raise_()
        self.setFocus()

    def close_overlay(self) -> None:
        if self.isVisible():
            self.hide()
            self.closed.emit()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, int(255 * self.alpha)))

    def mousePressEvent(self, e) -> None:
        if not self.panel.geometry().contains(e.position().toPoint()):
            self.close_overlay()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Escape:
            self.close_overlay()
            return
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):  # Enter in a text field only confirms it
            return
        super().keyPressEvent(e)
