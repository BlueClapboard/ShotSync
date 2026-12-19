"""The window of the editor's Keyboard shortcuts button: every key, by groups, in two columns, only to read. It does
not block the editor (it can stay open while working); Esc or its X close it; it keeps its size and place."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtWidgets import QDialog, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from .. import icons
from ..i18n import T

COLUMNS = (("Playback", "Navigation", "Tools", "View"), ("Editing", "Markers", "Tracks"))
KEY = "editor/shortcuts_geometry"
KEYCAP = ("background:#2a2f38; border:1px solid #454c58; border-bottom:2px solid #3a404b; border-radius:4px;"
          " padding:0px 6px; color:#e6e9ee; font-size:12px;")  # fmt: skip


def keys_widget(keys: str, mouse: bool) -> QWidget:
    """The keys of a shortcut, each drawn as a key ("A / B": two of them); what is done with the mouse, as text."""
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(4)
    if mouse:
        lab = QLabel(T(keys))
        lab.setStyleSheet("color:#9aa1ad; font-size:12px;")
        lay.addWidget(lab)
        return w
    for i, alt in enumerate(k.strip() for k in T(keys).split(" / ")):
        if i:
            sep = QLabel("/")
            sep.setStyleSheet("color:#6f7682;")
            lay.addWidget(sep)
        cap = QLabel(alt)
        cap.setStyleSheet(KEYCAP)
        lay.addWidget(cap)
    return w


class ShortcutsWindow(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(T("Keyboard shortcuts"))
        self.setModal(False)
        groups = dict(icons.SHORTCUTS)
        page = QWidget()
        page.setObjectName("page")  # (the window's dark background, inside the scroll area too)
        page.setAttribute(Qt.WA_StyledBackground, True)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(14)
        outer.addWidget(QLabel(f"<b style='font-size:16px'>{T('Keyboard shortcuts')}</b>"))
        row = QHBoxLayout()
        row.setSpacing(34)
        self.heads = []
        for col in COLUMNS:
            cw = QWidget()
            g = QGridLayout(cw)
            g.setContentsMargins(0, 0, 0, 0)
            g.setHorizontalSpacing(18)
            g.setVerticalSpacing(4)
            r = 0
            for name in col:
                head = QLabel(T(name).upper())
                head.setStyleSheet("color:#2d8ceb; font-size:11.5px; font-weight:600; letter-spacing:1px;"
                                   + ("" if r == 0 else " padding-top:10px;"))  # fmt: skip
                self.heads.append(head)
                g.addWidget(head, r, 0, 1, 2)
                r += 1
                for what, keys in groups[name]:
                    lab = QLabel(T(what))
                    lab.setStyleSheet("color:#d7dbe2; font-size:12.5px;")
                    g.addWidget(lab, r, 0, Qt.AlignVCenter)
                    g.addWidget(keys_widget(keys, keys in icons.MOUSE_SHORTCUTS), r, 1, Qt.AlignLeft | Qt.AlignVCenter)
                    r += 1
            g.setRowStretch(r, 1)
            row.addWidget(cw, 0, Qt.AlignTop)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(1)
        scroll = QScrollArea()  # (on a low screen: a scroll bar)
        scroll.setWidget(page)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(scroll)
        self._restore(page)

    def _restore(self, page: QWidget) -> None:
        try:
            from ..prefs import settings

            saved = settings().value(KEY)
            if saved and self.restoreGeometry(QByteArray(saved)):
                return
        except (TypeError, ValueError):
            pass
        want = page.sizeHint()
        screen = self.screen().availableGeometry() if self.screen() else None
        w, h = want.width() + 24, want.height() + 4
        if screen is not None:
            w, h = min(w, screen.width() - 60), min(h, screen.height() - 80)
        self.resize(w, h)

    def done(self, r) -> None:  # (Esc, the X)
        try:
            from ..prefs import settings

            settings().setValue(KEY, self.saveGeometry())
        except (TypeError, ValueError):
            pass
        super().done(r)

    def closeEvent(self, e) -> None:
        try:
            from ..prefs import settings

            settings().setValue(KEY, self.saveGeometry())
        except (TypeError, ValueError):
            pass
        super().closeEvent(e)
