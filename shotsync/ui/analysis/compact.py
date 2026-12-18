"""The compact head of the «Synced MKV» and «Synced audio» options: one line with "Export" and the file, one
with the audio format (codec, then only what that codec takes: bit depth, FLAC compression level or bitrate).
The explanations of each control are in its tooltip."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from .. import theme
from ..i18n import T
from ..options import CHOICE_NAMES, NAME_HINTS, NO_BITRATE
from .common import clear, combo

if TYPE_CHECKING:
    from .window import AnalysisView

# per output: its codec, bit depth, compression level and bitrate options
FORMAT = {
    "mkv": ("codec_mkv", "bits_mkv", "flac_level_mkv", "bitrate_mkv"),
    "audio": ("codec", "bits", "flac_level", "bitrate"),
}
CODEC_LABELS = {"wav": "WAV", "flac": "FLAC", "ac3": "AC3", "eac3": "E-AC3", "aac": "AAC", "opus": "Opus", "mp3": "MP3"}


class CompactHead(QWidget):
    """The two lines. ``d``: the output; ``ds``: the options it shows (it is drawn again when one changes)."""

    def __init__(self, view: AnalysisView, dialog, d: str):
        super().__init__()
        self.view, self.dialog, self.d = view, dialog, d
        self.ds = {d, *FORMAT[d]}
        self.setObjectName("head")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(f"QWidget#head {{ border-bottom:1px solid {theme.BORDER}; }}")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(22, 0, 22, 12)
        self.lay.setSpacing(8)
        self.render()

    def set_off(self, _off: bool) -> None:  # (as an OptionRow: these always make sense)
        pass

    def render(self) -> None:
        clear(self.lay)
        v, d, V, opts = self.view, self.d, self.view.opts.V, self.view.opts.opts
        # 1) Export, and the file
        line = QHBoxLayout()
        line.setSpacing(8)
        enable = QCheckBox(T("Export"))
        enable.setStyleSheet("font-weight:500;")
        enable.setChecked(bool(V[d]["on"]))
        enable.setToolTip(T("Export this output"))
        enable.toggled.connect(lambda c: v.switched(d, c))
        self.dialog.enable = enable
        line.addWidget(enable)
        line.addSpacing(10)
        line.addWidget(self._label("File"))
        name = QLineEdit(str(V[d]["val"]))
        name.setCursorPosition(0)
        name.setPlaceholderText(T(NAME_HINTS.get(d, "empty = automatic name next to the target")))
        name.setToolTip(opts[d].get("help") or "")
        name.textEdited.connect(lambda t: v.changed(d, t.replace("\r", "").replace("\n", ""), render=False))
        name.editingFinished.connect(lambda: v.finished(d))
        line.addWidget(name, 1)
        pick = QPushButton("…")
        pick.setFixedWidth(36)
        pick.setToolTip(T("Choose"))
        pick.clicked.connect(lambda: v.choose(d))
        line.addWidget(pick)
        self.lay.addLayout(line)
        # 2) The audio format: the codec, then only what it takes
        codec_d, bits_d, level_d, rate_d = FORMAT[d]
        codec = V.get(codec_d)
        line = QHBoxLayout()
        line.setSpacing(8)
        line.addWidget(self._label("Audio"))
        box = combo()
        for c in opts[codec_d]["choices"]:
            box.addItem(CODEC_LABELS.get(c, c.upper()), c)
        box.setCurrentIndex(max(0, box.findData(codec)))
        box.setToolTip(opts[codec_d].get("help") or "")
        box.activated.connect(lambda _i: v.changed(codec_d, box.currentData(), render=True))
        line.addWidget(box)
        if codec in NO_BITRATE and bits_d in opts:
            line.addWidget(self._choice(bits_d))
        if codec == "flac" and level_d in opts:
            line.addSpacing(6)
            line.addWidget(self._label("Compression"))
            line.addWidget(self._choice(level_d))
        if codec not in NO_BITRATE and rate_d in opts:
            from .rows import OptionRow

            row = OptionRow(v, rate_d, card=True)  # (its list of bitrates, the automatic one with its value)
            row.setToolTip(opts[rate_d].get("help") or "")
            row.setMinimumWidth(190)
            line.addWidget(row)
        line.addStretch(1)
        self.lay.addLayout(line)
        self.lay.activate()
        self.setFixedHeight(self.lay.sizeHint().height())  # (its two lines whole, never squeezed)

    def _label(self, text: str) -> QLabel:
        label = QLabel(T(text))
        label.setStyleSheet(f"color:{theme.MUTED};")
        return label

    def _choice(self, d: str):
        o, names = self.view.opts.opts[d], CHOICE_NAMES.get(d, {})
        box = combo()
        for x in o["choices"]:
            box.addItem(T(names.get(x, x)), x)
        box.setCurrentIndex(max(0, box.findData(str(self.view.opts.V[d]))))
        box.setToolTip(o.get("help") or "")
        box.activated.connect(lambda _i: self.view.changed(d, box.currentData(), render=True))
        return box
