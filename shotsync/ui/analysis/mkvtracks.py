"""The tracks of the final MKV in the options of the «Synced MKV» output: one row per track (the reference's, the
synced audio and the synced subtitles) to include it or not, move it (dragging its handle), name it, give it
its language and its default and forced flags. The values live in ui/options.py (mkv_items)."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import theme
from ..i18n import T
from ..options import LANGUAGE_CODES
from .common import muted

if TYPE_CHECKING:
    from .window import AnalysisView

WIDTHS = (18, 22, 22, 64, 150, 92, 0, 116)  # handle, box, #, from, kind, language, name (the rest), flags
SOURCE_COLOR, REFERENCE_COLOR = theme.SOURCE, "#5aa2ff"


class Handle(QLabel):
    """The handle of a row: dragging it moves the row."""

    pressed, moved, released = Signal(QPoint), Signal(QPoint), Signal()

    def __init__(self):
        super().__init__("⋮⋮")
        self.setFixedWidth(WIDTHS[0])
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip(T("Drag to move the track"))
        self.setStyleSheet("color:#8a919c; font-size:15px; letter-spacing:-3px;")

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.setCursor(Qt.ClosedHandCursor)
            self.pressed.emit(e.globalPosition().toPoint())

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.LeftButton:
            self.moved.emit(e.globalPosition().toPoint())

    def mouseReleaseEvent(self, e):
        self.setCursor(Qt.OpenHandCursor)
        self.released.emit()


def _flag(text: str, on: bool, color: str) -> QPushButton:
    b = QPushButton(T(text))
    b.setCheckable(True)
    b.setChecked(on)
    b.setFocusPolicy(Qt.NoFocus)
    b.setStyleSheet(
        "QPushButton { padding:3px 8px; min-height:18px; font-size:11.5px; color:#9aa1ad; }"
        f"QPushButton:checked {{ color:{color}; border-color:{color}; background:#232831; }}"
    )
    return b


class TrackRow(QWidget):
    """One track."""

    def __init__(self, table: MkvTracks, it: dict, n: int):
        super().__init__()
        self.table, self.id = table, it["id"]
        color = theme.FORCED["badge"] if it.get("editor") else SOURCE_COLOR if it["source"] else REFERENCE_COLOR
        self.setObjectName("trk")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(
            f"QWidget#trk {{ background:#1a1d22; border:1px solid {theme.BORDER}; border-left:3px solid {color}; border-radius:8px; }}"
        )
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(10)
        self.handle = Handle()
        self.handle.pressed.connect(lambda p: table.drag_start(self, p))
        self.handle.moved.connect(lambda p: table.drag_move(self, p))
        self.handle.released.connect(table.drag_end)
        lay.addWidget(self.handle)
        on = QCheckBox()
        on.setChecked(bool(it["on"]))
        on.setToolTip(T("Include this track"))
        on.toggled.connect(lambda c: table.view.mkv_set(self.id, "on", c, render=True))
        lay.addWidget(on)
        self.number = QLabel(str(n))
        self.number.setFixedWidth(WIDTHS[2])
        self.number.setStyleSheet(f"color:{theme.MUTED};")
        lay.addWidget(self.number)
        origin = QLabel(T("EDITOR") if it.get("editor") else T("SOURCE") if it["source"] else T("REFERENCE"))  # (EDITOR: the forced subtitles made there)
        origin.setFixedWidth(WIDTHS[3])
        origin.setStyleSheet(f"color:{color}; font-size:10.5px; font-weight:700;")
        lay.addWidget(origin)
        kind = QLabel(f"{T(it['kind'])} <span style='color:{theme.MUTED}; font-size:11.5px'>{it['codec']}</span>")
        kind.setFixedWidth(WIDTHS[4])
        lay.addWidget(kind)
        lang = QComboBox()
        lang.setEditable(True)
        lang.setInsertPolicy(QComboBox.NoInsert)
        lang.setFixedWidth(WIDTHS[5])
        codes = LANGUAGE_CODES if it["lang"] in LANGUAGE_CODES else [it["lang"], *LANGUAGE_CODES]
        lang.addItems(codes)
        lang.setCurrentText(it["lang"])

        def set_lang(text: str) -> None:
            text = text.strip().lower()
            if re.fullmatch(r"[a-z]{2,3}(-[a-z0-9]{2,8})*", text):  # (ISO 639 code, or an IETF tag)
                table.view.mkv_set(self.id, "lang", text, render=False)
            else:
                lang.setCurrentText(it["lang"])

        lang.activated.connect(lambda _i: set_lang(lang.currentText()))
        lang.lineEdit().editingFinished.connect(lambda: set_lang(lang.currentText()))
        lay.addWidget(lang)
        name = QLineEdit(it["name"])
        name.setPlaceholderText(T("no name"))
        name.textEdited.connect(lambda t: table.view.mkv_set(self.id, "name", t.replace("\n", " "), render=False))
        lay.addWidget(name, 1)
        flags = QHBoxLayout()
        flags.setSpacing(6)
        default = _flag("Def.", it["default"], theme.GOOD)
        default.setToolTip(T("Default track"))
        default.toggled.connect(lambda c: table.view.mkv_set(self.id, "default", c, render=False))
        forced = _flag("Forced", it["forced"], theme.WARN)
        forced.setToolTip(T("Forced track"))
        forced.toggled.connect(lambda c: table.view.mkv_set(self.id, "forced", c, render=False))
        flags.addWidget(default)
        flags.addWidget(forced)
        box = QWidget()
        box.setLayout(flags)
        box.setFixedWidth(WIDTHS[7])
        flags.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(box)
        for w in (name, lang, box, kind, self.number):
            w.setEnabled(bool(it["on"]))


class MkvTracks(QWidget):
    """All the tracks of the MKV, in order."""

    def __init__(self, view: AnalysisView):
        super().__init__()
        self.view = view
        self.rows: list[TrackRow] = []
        self._drag = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        head = QHBoxLayout()
        head.setContentsMargins(11, 0, 11, 0)
        head.setSpacing(10)
        for text, w in zip(("", "", "#", "From", "Type", "Language", "Name", "Flags"), WIDTHS):
            label = muted(T(text) if text else "", "flag")
            if w:
                label.setFixedWidth(w)
                head.addWidget(label)
            else:
                head.addWidget(label, 1)
        lay.addLayout(head)
        self.list = QVBoxLayout()
        self.list.setSpacing(6)
        lay.addLayout(self.list)
        items = view.opts.mkv_items()
        for n, it in enumerate(items, 1):
            row = TrackRow(self, it, n)
            self.rows.append(row)
            self.list.addWidget(row)
        foot = QHBoxLayout()
        on = sum(1 for it in items if it["on"])
        foot.addWidget(muted(T("{0} of {1} tracks · chapters and attachments of the reference always stay", on, len(items)), "help"), 1)
        reset = QPushButton(T("Default order"))
        reset.setToolTip(T("Back to the default order and values: source audio and subtitles before the reference ones"))
        reset.clicked.connect(view.mkv_reset)
        foot.addWidget(reset)
        lay.addLayout(foot)
        if not items:
            lay.insertWidget(1, muted(T("Choose the two videos to see their tracks.")))

    # --- moving a row by its handle
    def drag_start(self, row: TrackRow, _pos: QPoint) -> None:
        self._drag = row
        row.raise_()

    def drag_move(self, row: TrackRow, pos: QPoint) -> None:
        if self._drag is not row:
            return
        y = self.mapFromGlobal(pos).y()
        reference = len(self.rows) - 1
        for k, r in enumerate(self.rows):
            if y < r.geometry().center().y():
                reference = k
                break
        k = self.rows.index(row)
        if reference != k:
            self.rows.insert(reference, self.rows.pop(k))
            self.list.removeWidget(row)
            self.list.insertWidget(reference, row)
            for n, r in enumerate(self.rows, 1):
                r.number.setText(str(n))

    def drag_end(self) -> None:
        if self._drag is None:
            return
        self._drag = None
        order = [r.id for r in self.rows]
        if order != [it["id"] for it in self.view.opts.mkv_items()]:
            self.view.mkv_move(order)
