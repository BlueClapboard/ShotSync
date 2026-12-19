"""The cards of the main window: a video with its tracks (VideoCard) and an output to export (ExportCard)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)

from ..i18n import T
from .common import muted
from .rows import OptionRow

if TYPE_CHECKING:
    from .window import AnalysisView


class VideoCard(QFrame):
    """One of the two videos: its frame, its path, what it has, its audio track and its subtitles."""

    def __init__(self, view: AnalysisView, side: str):
        super().__init__()
        self.view, self.side = view, side
        self.setObjectName("card")
        self.setProperty("side", side)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(14)
        self.thumb = QLabel()
        self.thumb.setFixedSize(150, 84)
        self.thumb.setStyleSheet("background:#22262d; border-radius:6px;")
        lay.addWidget(self.thumb, 0, Qt.AlignTop)
        body = QVBoxLayout()
        body.setSpacing(6)
        lay.addLayout(body, 1)
        tag = QLabel(T("SOURCE" if side == "source" else "REFERENCE"))
        tag.setObjectName("tag")
        tag.setProperty("side", side)
        body.addWidget(tag)
        self.rows = {}
        self.rows[side] = OptionRow(view, side, card=True)
        body.addWidget(self.rows[side])
        self.info = muted("", "info")
        self.info.setWordWrap(False)
        self.info.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        body.addWidget(self.info)
        for label, d in (("Audio", side + "_track"), ("Subtitles", "sub" if side == "source" else "reference_sub")):
            line = QHBoxLayout()
            line.setSpacing(8)
            name = QLabel(T(label))
            name.setStyleSheet("color:#c9ced6; font-size:12px;" + (" padding-top:6px;" if label == "Subtitles" else ""))
            line.addWidget(name, 0, Qt.AlignTop if label == "Subtitles" else Qt.AlignVCenter)
            if d in view.opts.opts:
                self.rows[d] = OptionRow(view, d, card=True)
                line.addWidget(self.rows[d], 1)
            body.addLayout(line)
        body.addStretch(1)


class ExportCard(QFrame):
    def __init__(self, view: AnalysisView, e: dict):
        super().__init__()
        self.view, self.d = view, e["d"]
        self.setObjectName("export")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(12)
        self.box = QCheckBox()
        self.box.setStyleSheet("margin-top:3px;")
        self.box.toggled.connect(lambda c: view.switched(self.d, c))
        lay.addWidget(self.box, 0, Qt.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        self.title = QLabel(T(e["title"]))
        self.title.setStyleSheet("font-size:14px; font-weight:600; min-height:20px;")
        self.title.setWordWrap(True)
        self.title.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.sum = muted("", "sum")
        texts.addWidget(self.title)
        texts.addWidget(self.sum)
        lay.addLayout(texts, 1)
        more = QPushButton(T("Options"))
        more.setStyleSheet("font-size:12px; padding:3px 8px; min-height:17px;")
        more.clicked.connect(lambda: view.options_window(self.d))
        lay.addWidget(more, 0, Qt.AlignTop)
        self.update_card()

    def mousePressEvent(self, e) -> None:  # a click on the card switches it
        self.box.toggle()

    def update_card(self) -> None:
        on = bool(self.view.opts.V[self.d]["on"])
        self.box.blockSignals(True)
        self.box.setChecked(on)
        self.box.blockSignals(False)
        self.sum.setText(self.view.opts.export_summary(self.d))
        if self.property("on") != on:
            self.setProperty("on", on)
            self.style().unpolish(self)
            self.style().polish(self)
