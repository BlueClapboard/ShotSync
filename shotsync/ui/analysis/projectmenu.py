"""The body of the «Project for editing applications» options: the format as four buttons, a table with how the
source and reference videos are passed (and their container), the GPU when one of them is encoded on it, the
audio of the media, the picture-in-picture (FCP7 XML / FCPXML) and "project only". Every control explains
itself in its tooltip."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import theme
from ..i18n import T
from ..options import BITRATES, CHOICE_NAMES, WITH_PIP
from .common import clear, combo
from .compact import settle

if TYPE_CHECKING:
    from .window import AnalysisView

FORMATS = [("fcp7xml", "FCP7 XML", "Premiere Pro, DaVinci Resolve"), ("fcpxml", "FCPXML", "Final Cut Pro, DaVinci Resolve"),
           ("otio", "OTIO", "OpenTimelineIO"), ("aaf", "AAF", "Avid, Pro Tools, Premiere Pro")]  # fmt: skip
SOURCE_COLOR, REFERENCE_COLOR = theme.SOURCE, "#5aa2ff"
OPTIONS = {"project_format", "project_no_media", "project_effects", "project_source_video", "project_source_container",
           "project_reference_video", "project_reference_container", "project_gpu", "project_gpu_quality",
           "project_audio_format", "project_hz", "project_bits", "project_bitrate", "project_pip_size",
           "project_pip_corner"}  # fmt: skip


class ProjectBody(QWidget):
    """Everything under the head. ``ds``: the options it shows (drawn again when one changes)."""

    def __init__(self, view: AnalysisView, dialog=None):
        super().__init__()
        self.view, self.dialog, self.d, self.ds = view, dialog, "project_body", OPTIONS
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(22, 14, 22, 14)
        self.lay.setSpacing(12)
        self.render()

    def set_off(self, _off: bool) -> None:  # (as an OptionRow)
        pass

    def render(self) -> None:
        clear(self.lay)
        V, opts = self.view.opts.V, self.view.opts.opts
        self.lay.addWidget(self._formats(V.get("project_format")))
        self.lay.addWidget(self._video_table())
        gpu = any(str(V.get(k)).startswith("gpu") for k in ("project_source_video", "project_reference_video"))
        if gpu:
            line = self._line("GPU")
            line.addWidget(self._choice("project_gpu"))
            line.addSpacing(6)
            line.addWidget(self._muted("Quality"))
            line.addWidget(self._numbers("project_gpu_quality", range(10, 31), "lower = better and larger"))
            line.addStretch(1)
        line = self._line("Audio")
        line.addWidget(self._choice("project_audio_format"))
        line.addWidget(self._choice("project_hz"))
        if V.get("project_audio_format") == "aac":
            line.addWidget(self._bitrate())
        else:
            line.addWidget(self._choice("project_bits"))
        line.addStretch(1)
        if V.get("project_format") in WITH_PIP:
            line = self._line("Picture in picture")
            line.addWidget(self._numbers("project_pip_size", range(15, 55, 5), "% of the width", suffix=" %"))
            line.addWidget(self._choice("project_pip_corner"))
            line.addStretch(1)
        if "project_effects" in opts:  # (the levels, fades and crossfades of the final audio, or none)
            fx = QCheckBox(T("With the audio effects: levels, fades and crossfades (not the equalization)"))
            fx.setChecked(bool(V.get("project_effects")))
            fx.setToolTip(opts["project_effects"].get("help") or "")
            fx.toggled.connect(lambda c: self.view.changed("project_effects", c, render=True))
            self.lay.addWidget(fx)
        only = QCheckBox(T("Project only, without generating the media (it uses the ones already in the folder)"))
        only.setChecked(bool(V.get("project_no_media")))
        only.setToolTip(opts["project_no_media"].get("help") or "")
        only.toggled.connect(lambda c: self.view.changed("project_no_media", c, render=True))
        self.lay.addWidget(only)
        settle(self, self.dialog)

    # --- pieces
    def _formats(self, current: str) -> QWidget:
        box = QFrame()
        box.setObjectName("fmts")
        box.setStyleSheet(f"QFrame#fmts {{ border:1px solid {theme.BORDER_CONTROL}; border-radius:10px; }}")
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        for i, (key, name, apps) in enumerate(FORMATS):
            b = QPushButton(f"{name}\n{apps}")
            b.setCheckable(True)
            b.setChecked(key == current)
            b.setFocusPolicy(Qt.NoFocus)
            b.setToolTip(T((CHOICE_NAMES.get("project_format") or {}).get(key, name)))
            left = "border-top-left-radius:9px; border-bottom-left-radius:9px;" if i == 0 else f"border-left:1px solid {theme.BORDER_CONTROL};"
            right = "border-top-right-radius:9px; border-bottom-right-radius:9px;" if i == len(FORMATS) - 1 else ""
            b.setStyleSheet(
                f"QPushButton {{ border:0; border-radius:0; {left} {right} background:transparent; text-align:left;"
                f" padding:7px 12px; color:#c9ced6; font-size:12px; }}"
                f"QPushButton:checked {{ background:{theme.ACCENT}; color:#ffffff; }}"
                f"QPushButton:hover:!checked {{ background:#232831; }}"
            )
            b.clicked.connect(lambda _c=False, k=key: self.view.changed("project_format", k, render=True))
            lay.addWidget(b, 1)
        return box

    def _video_table(self) -> QWidget:
        V = self.view.opts.V
        box = QFrame()
        box.setObjectName("vtab")
        box.setStyleSheet(f"QFrame#vtab {{ border:1px solid {theme.BORDER}; border-radius:10px; }}")
        grid = QGridLayout(box)
        grid.setContentsMargins(14, 8, 14, 10)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        for c, text in enumerate(("Video", "How it is passed", "Container")):
            grid.addWidget(self._muted(text, 11.5), 0, c)
        for r, (side, label, color) in enumerate((("source", "SOURCE", SOURCE_COLOR), ("reference", "REFERENCE", REFERENCE_COLOR)), 1):
            name = QLabel(T(label))
            name.setStyleSheet(f"color:{color}; font-size:11px; font-weight:700;")
            grid.addWidget(name, r, 0)
            grid.addWidget(self._choice(f"project_{side}_video"), r, 1)
            cont = self._choice(f"project_{side}_container", short=True)
            if V.get(f"project_{side}_video") != "copy":
                cont.setEnabled(False)
                cont.setToolTip(T("Only when the video is copied without re-encoding"))
            grid.addWidget(cont, r, 2)
        grid.setColumnMinimumWidth(0, 90)
        grid.setColumnStretch(1, 3)
        grid.setColumnStretch(2, 2)
        return box

    def _line(self, label: str) -> QHBoxLayout:
        line = QHBoxLayout()
        line.setSpacing(8)
        name = self._muted(label)
        name.setFixedWidth(126)
        line.addWidget(name)
        self.lay.addLayout(line)
        return line

    def _muted(self, text: str, size: float = 13) -> QLabel:
        label = QLabel(T(text))
        label.setStyleSheet(f"color:{theme.MUTED}; font-size:{size}px;")
        return label

    def _choice(self, d: str, short: bool = False):
        o, names = self.view.opts.opts[d], CHOICE_NAMES.get(d, {})
        box = combo(full=d.endswith("_video") or d.endswith("_container"))
        for x in o["choices"]:
            text = T(names.get(x, x))
            box.addItem(text.split(" (")[0] if short else text, x)
            box.setItemData(box.count() - 1, text, Qt.ToolTipRole)
        box.setCurrentIndex(max(0, box.findData(str(self.view.opts.V[d]))))
        box.setToolTip(o.get("help") or "")
        box.activated.connect(lambda _i: self.view.changed(d, box.currentData(), render=True))
        return box

    def _numbers(self, d: str, values, tip: str, suffix: str = ""):
        o, current = self.view.opts.opts[d], str(self.view.opts.V[d])
        box = combo()
        shown = [str(v) for v in values]
        if current not in shown:  # (a value given by hand: kept)
            shown = sorted(shown + [current], key=lambda x: float(x) if x.replace(".", "", 1).isdigit() else 0)
        for v in shown:
            box.addItem(v + suffix + (f"  ({T('default')})" if v == str(o.get("default")) else ""), v)
        box.setCurrentIndex(max(0, box.findData(current)))
        box.setToolTip(f"{T(tip)} · {o.get('help') or ''}")
        box.activated.connect(lambda _i: self.view.changed(d, box.currentData(), render=True))
        return box

    def _bitrate(self):
        d = "project_bitrate"
        o, current = self.view.opts.opts[d], str(self.view.opts.V[d]).lower().rstrip("kbps/ ").rstrip("k")
        box = combo()
        rates = list(BITRATES["aac"])
        try:
            mine = int(float(current))
        except ValueError:
            mine = None
        if mine and mine not in rates:
            rates = sorted(rates + [mine])
        default = str(o.get("default")).lower().rstrip("k")
        for r in rates:
            box.addItem(f"{r} kbps" + (f"  ({T('default')})" if str(r) == default else ""), f"{r}k")
        box.setCurrentIndex(max(0, box.findData(f"{mine}k")))
        box.setToolTip(o.get("help") or "")
        box.activated.connect(lambda _i: self.view.changed(d, box.currentData(), render=True))
        return box
