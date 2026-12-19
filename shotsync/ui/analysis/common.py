"""Small pieces shared by the parts of the main window: its extra style, labels, combo boxes, the program's options."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import (
    QComboBox,
    QLabel,
    QSizePolicy,
)

from .. import theme

EXTRA_STYLE = f"""
QFrame#card {{ background: {theme.PANEL}; border: 1px solid {theme.BORDER}; border-radius: 10px; }}
QFrame#card[side="source"] {{ border-top: 3px solid {theme.SOURCE}; }}
QFrame#card[side="reference"] {{ border-top: 3px solid {theme.REFERENCE}; }}
QFrame#export {{ background: {theme.PANEL}; border: 1px solid {theme.BORDER}; border-radius: 10px; }}
QFrame#export[on="true"] {{ border-color: {theme.REFERENCE}; }}
QFrame#topbar {{ border-bottom: 1px solid #262a31; }}
QFrame#side {{ border-left: 1px solid #262a31; }}
QLabel#tag[side="source"] {{ color: {theme.SOURCE}; font-size: 11px; font-weight: 700; letter-spacing: 1px; }}
QLabel#tag[side="reference"] {{ color: #5aa6ee; font-size: 11px; font-weight: 700; letter-spacing: 1px; }}
QLabel#brand {{ font-size: 18px; font-weight: 700; }}
QLabel#info, QLabel#note, QLabel#sum {{ color: {theme.MUTED}; font-size: 12px; }}
QLabel#help {{ color: {theme.MUTED}; font-size: 11.5px; }}
QLabel#flag {{ color: #7d8492; font-family: Consolas, "DejaVu Sans Mono", monospace; font-size: 11px; }}
QLabel#modified {{ color: {theme.WARN}; }}
QLabel#error {{ color: {theme.BAD}; font-size: 12px; }}
QPushButton#lang {{ border: 0; border-radius: 0; background: transparent; color: {theme.MUTED}; font-size: 12px;
    font-weight: 700; padding: 7px 10px; }}
QPushButton#lang:checked {{ background: #2b3440; color: #ffffff; }}
QPushButton#tab {{ border: 0; border-bottom: 2px solid transparent; border-radius: 0; background: transparent; color: {theme.MUTED}; padding: 10px 12px; }}
QPushButton#tab:checked {{ color: #ffffff; border-bottom: 2px solid {theme.REFERENCE}; font-weight: 600; }}
QPushButton[primary="true"]:disabled {{ background: #26344a; border-color: #26344a; color: #7d8696; }}
QPlainTextEdit {{ background: #101215; border: 1px solid {theme.BORDER}; border-radius: 8px;
    font-family: Consolas, "DejaVu Sans Mono", monospace; font-size: 12px; }}
"""


def muted(text: str, name: str = "note") -> QLabel:
    lab = QLabel(text)
    lab.setObjectName(name)
    lab.setWordWrap(name in ("help", "note"))
    return lab


def clear(lay) -> None:
    while lay.count():
        it = lay.takeAt(0)
        if it.widget() is not None:
            it.widget().deleteLater()
        elif it.layout() is not None:
            clear(it.layout())


def read_options(language: str) -> list:
    """The program's options (data.program_options), keeping the modules already loaded: that function
    unloads the program's modules to read the newest version, which would also unload this interface."""
    from ..data import program_options

    keep = {k: m for k, m in sys.modules.items() if k.startswith("shotsync.")}
    try:
        return program_options(language)
    finally:
        sys.modules.update(keep)


class Choice(QComboBox):
    """A list: as wide as its longest entry when there is room, narrower (cut) when not,
    so it never widens the window."""

    def minimumSizeHint(self):
        h = super().minimumSizeHint()
        h.setWidth(60)
        return h


def combo(full: bool = False) -> QComboBox:
    box = Choice()
    box.setSizeAdjustPolicy(QComboBox.AdjustToContents)
    box.setSizePolicy(QSizePolicy.Expanding if full else QSizePolicy.Preferred, QSizePolicy.Fixed)
    return box


def tc_plain(s: float) -> str:
    s = max(0.0, s or 0.0)
    return f"{int(s // 3600)}:{int(s // 60) % 60:02d}:{int(s % 60):02d}"
