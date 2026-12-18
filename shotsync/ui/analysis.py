"""The analysis view in Qt (phase 3 of the move to Qt): the two videos with their audio and subtitle tracks,
the outputs to export with their options, the advanced settings and the command; the same as the former web page
(app.js), with the same option logic (ui/options.py).

Run on its own for testing:  python -m shotsync.ui.analysis --lang es"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QImage, QPixmap, QTextLayout, QTextOption
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import i18n, icons, theme
from .i18n import T
from .options import (
    AUDIO_EXT,
    CHOICE_NAMES,
    DIALOGS,
    EXPORT_MAIN,
    EXPORTS,
    LABELS,
    NAME_HINTS,
    ON_CARDS,
    SUB_LISTS,
    TRACKS,
    Options,
    file_name,
    join_sub,
    kind_of,
    q,
    split_sub,
)
from .syncbar import FramesDialog, ReviewPanel, SyncPanel
from .syncmodel import PHASES, SyncModel
from .widgets import FlowLayout, IconButton, Overlay, Segmented, Toast, svg_pixmap

EXTRA_STYLE = f"""
QFrame#card {{ background: {theme.PANEL}; border: 1px solid {theme.BORDER}; border-radius: 10px; }}
QFrame#card[side="source"] {{ border-top: 3px solid {theme.SOURCE}; }}
QFrame#card[side="target"] {{ border-top: 3px solid {theme.TARGET}; }}
QFrame#export {{ background: {theme.PANEL}; border: 1px solid {theme.BORDER}; border-radius: 10px; }}
QFrame#export[on="true"] {{ border-color: {theme.TARGET}; }}
QFrame#topbar {{ border-bottom: 1px solid #262a31; }}
QFrame#side {{ border-left: 1px solid #262a31; }}
QLabel#tag[side="source"] {{ color: {theme.SOURCE}; font-size: 11px; font-weight: 700; letter-spacing: 1px; }}
QLabel#tag[side="target"] {{ color: #5aa6ee; font-size: 11px; font-weight: 700; letter-spacing: 1px; }}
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
QPushButton#tab:checked {{ color: #ffffff; border-bottom: 2px solid {theme.TARGET}; font-weight: 600; }}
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
    """The program's options (backend.program_options), keeping the modules already loaded: that function
    unloads the program's modules to read the newest version, which would also unload this interface."""
    from ..launcher.backend import program_options

    keep = {k: m for k, m in sys.modules.items() if k.startswith("shotsync.")}
    try:
        return program_options(language)
    finally:
        sys.modules.update(keep)


class Choice(QComboBox):
    """A list as the page's <select>: as wide as its longest entry when there is room, narrower (cut) when not,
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


class OptionRow(QWidget):
    """One option as the page shows it: its label and flag, its control, its help (rowHTML + renderControl).
    ``card``: on a video card (the control alone)."""

    def __init__(self, view: AnalysisView, d: str, card: bool = False, line: bool = True):
        super().__init__()
        self.view, self.d, self.card = view, d, card
        self.setObjectName("row")
        if not card:  # (.row: padding 9px 0, a line above)
            self.setAttribute(Qt.WA_StyledBackground, True)
            self.setStyleSheet("QWidget#row { border-top:1px solid #272b32; }" if line else "")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0 if card else 9, 0, 0 if card else 9)
        self.lay.setSpacing(5)
        self.render()

    def render(self) -> None:
        clear(self.lay)
        v, d = self.view, self.d
        o, V = v.opts.opts[d], v.opts.V
        if not self.card:
            head = QHBoxLayout()
            name = QLabel(T(LABELS.get(d, d)))
            name.setStyleSheet("font-size:13px; font-weight:500;")
            head.addWidget(name)
            head.addStretch(1)
            if o.get("flag"):
                head.addWidget(muted(o["flag"], "flag"))
            self.lay.addLayout(head)
        line = QHBoxLayout()
        line.setSpacing(6)
        self.lay.addLayout(line)
        c, val = kind_of(o), V[d]
        if d in SUB_LISTS:
            self._sub_list(SUB_LISTS[d])
        elif d == "pitch":  # under the Export title: the choice alone
            line.addWidget(self._combo(val), 1)
            self.setToolTip(o.get("help") or "")
        elif c == "pos":
            line.addWidget(self._text(val, T("video path")), 1)
            line.addWidget(self._pick())
        elif c == "bool":
            box = QCheckBox(T("enable"))
            box.setChecked(bool(val))
            box.toggled.connect(lambda on: v.changed(d, on, render=True))
            line.addWidget(box)
            line.addStretch(1)
        elif c == "value":
            if d in TRACKS:
                line.addWidget(self._tracks(val))  # (as wide as its entries, as the page's <select>)
                line.addStretch(1)
            elif o.get("choices"):
                line.addWidget(self._combo(val), 1)
            else:
                line.addWidget(self._text(val, "", number=o.get("type") in ("int", "float")), 1)
            if v.opts.changed(d):
                line.addWidget(muted("●", "modified"))
                back = QPushButton(f"↺ {o.get('default')}")
                back.setToolTip(T("Back to the default value"))
                back.clicked.connect(lambda: v.reset(d))
                line.addWidget(back)
        elif c == "toggle":
            line.addWidget(self._on(val["on"]))
            if o.get("choices"):
                line.addWidget(self._combo(val["val"]), 1)
            else:
                hint = T("path") if o.get("type") == "path" else T("value")
                line.addWidget(self._text(val["val"], "" if o.get("type") in ("int", "float") else hint), 1)
                if d in DIALOGS and o.get("type") not in ("int", "float"):
                    line.addWidget(self._pick())
        elif c == "named":
            if d not in EXPORT_MAIN:
                line.addWidget(self._on(val["on"]))
            line.addWidget(self._text(val["val"], T(NAME_HINTS.get(d, "empty = automatic name next to the target"))), 1)
            if d in DIALOGS:
                line.addWidget(self._pick())
        elif c == "list":
            self._list(line, val)
        if not self.card and d not in ON_CARDS and o.get("help"):
            self.lay.addWidget(muted(o["help"], "help"))
        self.set_off(not v.opts.is_active(d))

    def set_off(self, off: bool) -> None:
        """An option that makes no sense now (.row.off: faded and not usable)."""
        if self.property("off") != off:
            self.setProperty("off", off)
            if off:
                fx = QGraphicsOpacityEffect(self)
                fx.setOpacity(0.4)
                self.setGraphicsEffect(fx)
            else:
                self.setGraphicsEffect(None)
            self.setEnabled(not off)

    # --- controls
    def _combo(self, val) -> QComboBox:
        d, o = self.d, self.view.opts.opts[self.d]
        box = combo(full=True)
        names = CHOICE_NAMES.get(d, {})
        for x in o["choices"]:
            box.addItem(T(names.get(x, x)), x)
        box.setCurrentIndex(max(0, box.findData(str(val))))
        box.activated.connect(lambda _i: self.view.changed(d, box.currentData(), render=True))
        return box

    def _tracks(self, val) -> QWidget:
        info = self.view.opts.info.get(TRACKS[self.d]) or {}
        if not info.get("audio"):
            return self._text(val, "", number=True)
        box = combo()
        for a in info["audio"]:
            text = f"{a['n']} · {a.get('language')} · {a.get('codec')} {a.get('channels') or ''}ch" + (f" · {a['title']}" if a.get("title") else "")
            box.addItem(text, str(a["n"]))
        box.setCurrentIndex(max(0, box.findData(str(val))))
        box.activated.connect(lambda _i: self.view.changed(self.d, box.currentData(), render=True))
        return box

    def _text(self, val, hint: str, number: bool = False) -> QLineEdit:
        box = QLineEdit(str(val))
        box.setCursorPosition(0)  # (the start of a long path is seen, as in the page)
        box.setPlaceholderText(hint)
        if number:
            box.setMaximumWidth(110)
        # (a text field of the page has one line: a pasted line break is dropped, as the browser does)
        box.textEdited.connect(lambda t: self.view.changed(self.d, t.replace("\r", "").replace("\n", ""), render=False))
        box.editingFinished.connect(lambda: self.view.finished(self.d))
        return box

    def _on(self, on: bool) -> QCheckBox:
        box = QCheckBox()
        box.setChecked(bool(on))
        box.setToolTip(T("enable"))
        box.toggled.connect(lambda c: self.view.switched(self.d, c))
        return box

    def _pick(self) -> QPushButton:
        b = QPushButton("…")
        b.setToolTip(T("Choose"))
        b.setFixedWidth(36)
        b.clicked.connect(lambda: self.view.choose(self.d))
        return b

    def _list(self, line, val) -> None:
        v, d = self.view, self.d
        add = QPushButton(T("+ Add file…"))
        add.setToolTip(v.opts.opts[d].get("help") or "")
        add.clicked.connect(lambda: v.choose(d))
        if self.card:  # the button, a note under it, then the files added
            line.addWidget(add)
            line.addStretch(1)
            note = muted(v.card_note(d))
            note.setStyleSheet(f"color:{theme.MUTED}; font-size:12px;")
            note.setContentsMargins(0, 4, 0, 2)
            self.lay.addWidget(note)
        for i, x in enumerate(val):
            path, lang, forced = split_sub(x)
            row = QHBoxLayout()
            if self.card:
                name = QLabel(file_name(path))
                name.setToolTip(path)
                name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                row.addWidget(name, 1)
            else:
                box = QLineEdit(path)
                box.editingFinished.connect(lambda i=i, b=box: v.sub_part(d, i, "path", b.text().strip()))
                row.addWidget(box, 1)
            lg = QLineEdit(lang)
            lg.setPlaceholderText(T("language"))
            lg.setMaxLength(3)
            lg.setFixedWidth(64)
            lg.editingFinished.connect(lambda i=i, b=lg: v.sub_part(d, i, "lang", b.text().strip()))
            row.addWidget(lg)
            fc = QCheckBox(T("forced"))
            fc.setChecked(forced)
            fc.toggled.connect(lambda c, i=i: v.sub_part(d, i, "forced", c))
            row.addWidget(fc)
            rm = QPushButton("✕")
            rm.setToolTip(T("Remove"))
            rm.setFixedWidth(32)
            rm.clicked.connect(lambda _c=False, i=i: v.remove_item(d, i))
            row.addWidget(rm)
            self.lay.addLayout(row)
        if not self.card:
            line.addWidget(add)
            line.addStretch(1)

    def _sub_list(self, which: str) -> None:
        v = self.view
        items, off = v.opts.sub_items(), v.opts.V["subs_off"].get(which) or []
        if not items:
            self.lay.addWidget(muted(T("The source has no subtitles and none have been added.")))
            return
        for it in items:
            if it["text"]:
                box = QCheckBox(it["label"])
                box.setChecked(it["key"] not in off)
                box.toggled.connect(lambda c, k=it["key"]: v.sub_ticked(which, k, c))
                self.lay.addWidget(box)
            else:
                box = QCheckBox(f"{it['label']}  ({T('picture: cannot be synced')})")
                box.setEnabled(False)
                box.setToolTip(T("Convert them to SRT with OCR first (e.g. Subtitle Edit)."))
                self.lay.addWidget(box)
        text = "The target's own subtitles always stay in the MKV." if which == "mkv" else "Saved as separate SRT/ASS files."
        self.lay.addWidget(muted(T(text), "help"))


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
        tag = QLabel(T("SOURCE" if side == "source" else "TARGET"))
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
        for label, d in (("Audio", side + "_track"), ("Subtitles", "sub" if side == "source" else "target_sub")):
            line = QHBoxLayout()
            line.setSpacing(8)  # (.track: the label, then the control)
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
        lay = QHBoxLayout(self)  # (.export-head: padding 12px, gap 12px, top aligned)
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


class RowsOverlay(Overlay):
    """A window of option rows over the program window (the options of one output; the advanced settings)."""

    def __init__(self, view: AnalysisView, title: str, width: int = 900, drawer: bool = False, columns: int = 1):
        super().__init__(view, title, width, drawer, 0.45 if drawer else 0.6, full_height=False)
        self.view, self.columns = view, columns
        self.top = QVBoxLayout()
        self.top.setContentsMargins(0, 0, 0, 0)
        self.top.setSpacing(0)
        self.lay.addLayout(self.top)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        self.inner = QWidget()
        self.body = QGridLayout(self.inner)
        self.body.setContentsMargins(22, 6 if not drawer else 8, 22, 10 if not drawer else 22)
        self.body.setHorizontalSpacing(28)
        self.body.setVerticalSpacing(0)
        for c in range(columns):  # (two columns of the same width)
            self.body.setColumnStretch(c, 1)
        self.scroll.setWidget(self.inner)
        self.lay.addWidget(self.scroll, 1)
        self.rows = []

    def fill(self, ds: list, extra: QWidget | None = None) -> None:
        clear(self.body)
        n = 0
        if extra is not None:
            self.body.addWidget(extra, 0, 0, 1, self.columns)
            n = 1
        cols = self.columns if self.panel_w >= 2 * 380 + 28 + 44 else 1
        self.rows = []
        for k, d in enumerate([d for d in ds if d in self.view.opts.opts]):
            # (#options-body .row: a line above every row; in the drawer, not above the first one)
            r = OptionRow(self.view, d, line=self.columns > 1 or k > 0)
            self.rows.append(r)
            self.body.addWidget(r, n + k // cols, k % cols, Qt.AlignTop)
        self.body.setRowStretch(n + (len(self.rows) + cols - 1) // cols, 1)
        if self.isVisible():
            self.place()

    def place(self) -> None:
        if self.drawer:
            super().place()
            return
        self.setGeometry(self.host.rect())
        r = self.rect()
        w = min(self.panel_w, r.width() - 48)
        self.inner.setFixedWidth(w - 12)
        need = 64 + self.top.sizeHint().height() + self.inner.sizeHint().height() + self.foot_h()
        self.inner.setMinimumWidth(0)
        self.inner.setMaximumWidth(16777215)
        h = min(need, r.height() - 48)
        self.panel.setGeometry((r.width() - w) // 2, (r.height() - h) // 2, w, h)

    def foot_h(self) -> int:
        return 0


class OptionsDialog(RowsOverlay):
    """The options of one output (#options-window): its rows in two columns, "Export this output" and Done."""

    def __init__(self, view: AnalysisView, e: dict):
        super().__init__(view, T(e["title"]), 900, columns=2)
        self.e = e
        enable = QWidget()  # (#options-enable: under the title, a line below)
        enable.setObjectName("enable")
        enable.setAttribute(Qt.WA_StyledBackground, True)
        enable.setStyleSheet(f"QWidget#enable {{ border-bottom:1px solid {theme.BORDER}; }}")
        el = QHBoxLayout(enable)
        el.setContentsMargins(22, 0, 22, 10)
        self.enable = QCheckBox(T("Export this output"))
        self.enable.setStyleSheet("font-weight:500;")
        self.enable.setChecked(bool(view.opts.V[e["d"]]["on"]))
        self.enable.toggled.connect(lambda c: view.switched(e["d"], c))
        el.addWidget(self.enable)
        self.top.addWidget(enable)
        foot = QWidget()  # (.options-foot)
        foot.setObjectName("foot")
        foot.setAttribute(Qt.WA_StyledBackground, True)
        foot.setStyleSheet(f"QWidget#foot {{ border-top:1px solid {theme.BORDER}; }}")
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(22, 12, 22, 12)
        fl.addStretch(1)
        done = QPushButton(T("Done"))
        done.setProperty("primary", True)
        done.setStyleSheet("min-width:96px; min-height:24px;")
        done.clicked.connect(self.close_overlay)
        fl.addWidget(done)
        self.lay.addWidget(foot)
        self.fill(e["opts"])

    def foot_h(self) -> int:
        return 62


class AdvancedDialog(RowsOverlay):
    """The advanced settings (#drawer): a panel on the right with tabs."""

    def __init__(self, view: AnalysisView):
        super().__init__(view, T("Advanced settings"), 560, drawer=True)
        self.tab = 0
        tabs = QWidget()  # (#tabs: a line below)
        tabs.setObjectName("tabsrow")
        tabs.setAttribute(Qt.WA_StyledBackground, True)
        tabs.setStyleSheet(f"QWidget#tabsrow {{ border-bottom:1px solid {theme.BORDER}; }}")
        self.tabs = FlowLayout(tabs, 2, 0)
        self.tabs.setContentsMargins(22, 0, 22, 0)
        self.top.addWidget(tabs)
        self.render()

    def render(self) -> None:
        clear(self.tabs)
        o = self.view.opts
        for i, name in enumerate(o.tab_names()):
            dot = any(d in o.opts and o.is_used(d) for d in o.tab_options(i))
            b = QPushButton(T(name) + ("  ●" if dot else ""))
            b.setObjectName("tab")
            b.setCheckable(True)
            b.setChecked(i == self.tab)
            b.clicked.connect(lambda _c=False, i=i: self.select(i))
            self.tabs.addWidget(b)
        names = o.tab_names()
        perf = self.tab < len(names) and names[self.tab] == "Performance"
        self.fill(o.tab_options(self.tab), self.system_box() if perf else None)

    def system_box(self) -> QWidget:
        """What this computer has (systemHTML), and the optional CUDA component."""
        S = self.view.system
        ready = S.get("ready")
        checking = T("checking…")
        hw = [x for x in S.get("decoders") or [] if x not in ("vulkan", "opencl")]
        cuda = checking if S.get("cuda") is None else (T("available ({0})", S["cuda"]) if S.get("cuda") else T("not available (needs an NVIDIA card and CuPy)"))
        rows = [(T("Graphics card"), " · ".join(S.get("gpus") or []) or (T("not found") if ready else checking)),
                (T("Hardware decoders"), ", ".join(hw) or (T("none") if ready else checking)),
                (T("CUDA calculations"), cuda), (T("Logical processors"), str(S.get("processors") or "…"))]  # fmt: skip
        box = QFrame()
        box.setStyleSheet(f"QFrame#sys {{ background:{theme.PANEL2}; border:1px solid {theme.BORDER}; border-radius:8px; }}")
        box.setObjectName("sys")
        grid = QGridLayout(box)
        grid.setContentsMargins(12, 10, 12, 10)
        for i, (k, v) in enumerate(rows):
            grid.addWidget(muted(k, "info"), i, 0)
            val = QLabel(v)
            val.setWordWrap(True)
            grid.addWidget(val, i, 1)
        grid.setColumnStretch(1, 1)
        addon = None
        if ready and S.get("cuda_addon"):
            addon = (T("CUDA component installed in the program folder."), T("Remove"), "remove")
        elif ready and S.get("cuda_offer") and not S.get("cuda"):
            addon = (T("Optional component for NVIDIA cards: measures the audio and compares the signatures on the graphics card. Download of about 1.3 GB."),
                     T("Install CUDA acceleration"), "install")  # fmt: skip
        if addon:
            text = QLabel(addon[0])
            text.setWordWrap(True)
            b = QPushButton(addon[1])
            b.clicked.connect(lambda: self.view.cuda_component(addon[2]))
            grid.addWidget(text, len(rows), 0, 1, 2)
            grid.addWidget(b, len(rows) + 1, 0, 1, 2, Qt.AlignLeft)
        return box

    def select(self, i: int) -> None:
        self.tab = i
        self.render()


class LogDialog(Overlay):
    """The command and the log of the program (#log-window)."""

    def __init__(self, view: AnalysisView):
        super().__init__(view, T("Log and command"), 900)
        self.view = view
        body = QVBoxLayout()
        body.setContentsMargins(22, 0, 22, 20)
        body.setSpacing(8)
        self.cmd = QPlainTextEdit()  # (#cmd: as high as the command)
        self.cmd.setReadOnly(True)
        self.cmd.setStyleSheet(f"QPlainTextEdit {{ background:#101215; border:1px solid {theme.BORDER}; border-radius:6px; padding:5px 7px;"
                               " font-family:Consolas, monospace; font-size:12px; }")  # fmt: skip
        self.cmd.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.cmd.setWordWrapMode(QTextOption.WrapAnywhere)  # (word-break:break-all)
        body.addWidget(self.cmd)
        acts = QHBoxLayout()
        acts.setSpacing(8)
        self.errors = muted("", "error")
        acts.addWidget(self.errors, 1)
        file = QPushButton(T("Log file"))  # (the program's own log: errors and warnings, applog)
        file.setToolTip(T("Opens the folder of the program's log file (errors and warnings), to send it if something goes wrong"))
        file.clicked.connect(self.open_file)
        acts.addWidget(file)
        copy = QPushButton(T("Copy command"))
        copy.clicked.connect(self.copy)
        acts.addWidget(copy)
        reset = QPushButton(T("Reset"))
        reset.setToolTip(T("Back to the default values"))
        reset.clicked.connect(view.reset_all)
        acts.addWidget(reset)
        body.addLayout(acts)
        self.log = QPlainTextEdit()  # (#log)
        self.log.setReadOnly(True)
        self.log.setStyleSheet("QPlainTextEdit { background:#101215; border:0; border-radius:6px; padding:6px; font-family:Consolas, monospace; font-size:12px; }")
        body.addWidget(self.log, 1)
        self.lay.addLayout(body, 1)

    def place(self) -> None:
        self.setGeometry(self.host.rect())
        r = self.rect()
        w, h = min(self.panel_w, r.width() - 48), min(int(r.height() * 0.8), r.height() - 48)
        self.panel.setGeometry((r.width() - w) // 2, (r.height() - h) // 2, w, h)
        self.fit_cmd()

    def set_command(self, text: str) -> None:
        if self.cmd.toPlainText() != text:
            self.cmd.setPlainText(text)
        self.fit_cmd()

    def fit_cmd(self) -> None:
        """As high as the whole command (the web box grew with its text)."""
        self.cmd.ensurePolished()
        doc = self.cmd.document()
        fm = self.cmd.fontMetrics()
        # the text width: the box width (panel - margins) - border - padding - document margins
        width = self.panel.width() - 44 - 2 - 14 - 2 * doc.documentMargin()
        lines = 0
        opt = QTextOption()
        opt.setWrapMode(QTextOption.WrapAnywhere)
        for text in self.cmd.toPlainText().split("\n"):
            layout = QTextLayout(text, self.cmd.font())
            layout.setTextOption(opt)
            layout.beginLayout()
            n = 0
            while True:
                line = layout.createLine()
                if not line.isValid():
                    break
                line.setLineWidth(max(50, width))
                n += 1
            layout.endLayout()
            lines += max(1, n)
        h = lines * fm.lineSpacing() + 2 * doc.documentMargin() + 12
        self.cmd.setFixedHeight(int(min(self.panel.height() * 0.45, max(34, h))))

    def open_file(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        from .. import applog

        applog.folder().mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(applog.folder())))

    def copy(self) -> None:
        QGuiApplication.clipboard().setText(self.cmd.toPlainText())
        self.view.toast(T("Command copied"))


class AnalysisView(QMainWindow):
    """The main window: videos, sync bar and review (next step), outputs, settings."""

    _probed = Signal(str, object, object)  # side, info (or error text), thumbnail bytes

    def __init__(self, options: list, program: str, python: str):
        super().__init__()
        self.opts = Options(options)
        self.program, self.python = program, python
        self.settings = QSettings("ShotSync", "ShotSync")
        try:
            self.opts.load(json.loads(self.settings.value("options", "null") or "null"))
        except ValueError:
            self.opts.load(None)
        for side in ("source", "target"):
            self.opts.V[side] = str(self.opts.V.get(side) or "").replace("\r", "").replace("\n", "")
        self.analysis_info = None
        self.model = SyncModel()
        self.job = None  # the analysis or export running
        self.lines = []
        self.last_replace = False
        self.analysed = False
        self.preview = None
        self.editor = None
        self.system = {}  # what this computer has (backend.system_info), for Performance
        self.cuda_job = False
        self.perf_sent = None
        self.options_dlg = self.advanced_dlg = self.log_dlg = None
        self.previous = {s: (self.opts.V.get(s) or "").strip() for s in ("source", "target")}
        self._probed.connect(self._show_probe)
        self.probed = {}  # what was read of each video (info, frame), to draw its card again (language)
        self.setWindowTitle("ShotSync")
        self.setStyleSheet(EXTRA_STYLE)
        self.stack = QStackedWidget()  # the analysis view, and the editor in its place while it is open
        self.stack.addWidget(self._build_page())
        self.setCentralWidget(self.stack)
        self.toast_label = Toast(self)
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.setInterval(400)
        self.save_timer.timeout.connect(self.save)
        self.review_timer = QTimer(self)  # the list "To review" made again at most twice a second while it runs
        self.review_timer.setSingleShot(True)
        self.review_timer.setInterval(500)
        self.review_timer.timeout.connect(lambda: self.review.render())
        self.player_timer = QTimer(self)  # where the preview is playing (the yellow line)
        self.player_timer.setInterval(400)
        self.player_timer.timeout.connect(self._poll_player)
        self.opts.update_project_path()
        for s in ("source", "target"):
            if self.opts.V.get(s):
                self.probe(s)
        self.check_analysis()
        self.refresh()
        self.load_system()

    def _build_page(self) -> QWidget:
        """The analysis view: the top bar, the two videos, the sync bar, the list To review and the outputs
        (made again, in the same window, when the language changes)."""
        page = QWidget()
        page.setObjectName("page")
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._top_bar())
        body = QHBoxLayout()
        body.setSpacing(0)
        root.addLayout(body, 1)
        main = QVBoxLayout()
        main.setContentsMargins(24, 16, 24, 16)
        main.setSpacing(14)
        body.addLayout(main, 1)
        videos = QGridLayout()
        videos.setSpacing(16)
        self.cards = {s: VideoCard(self, s) for s in ("source", "target")}
        videos.addWidget(self.cards["source"], 0, 0)
        videos.addWidget(self.cards["target"], 0, 1)
        videos.setColumnStretch(0, 1)
        videos.setColumnStretch(1, 1)
        main.addLayout(videos)
        self.sync = SyncPanel(self, self.model)
        self.sync.bar.mark_changed.connect(self.redraw)
        self.sync.play.clicked.connect(lambda: self.play(self.sync.bar.mark or 0.0))
        main.addWidget(self.sync)
        self.review = ReviewPanel(self, self.model)
        main.addWidget(self.review, 1)
        body.addWidget(self._side())
        return page

    # --- Performance: this computer, the CUDA component, the setting of what the window decodes itself
    def load_system(self, refresh: bool = False) -> None:
        from ..launcher import backend as server

        if refresh:
            server.SYSTEM.clear()
        self.system = server.system_info()
        d = self.advanced_dlg
        if d is not None and d.isVisible():
            names = self.opts.tab_names()
            if d.tab < len(names) and names[d.tab] == "Performance":
                d.render()
        if not self.system.get("ready"):
            QTimer.singleShot(1500, self.load_system)

    def send_performance(self) -> None:
        if "hw_decode" not in self.opts.V or self.opts.V["hw_decode"] == self.perf_sent:
            return
        from ..launcher.backend import set_performance

        self.perf_sent = self.opts.V["hw_decode"]
        set_performance({"hw_decode": self.perf_sent})

    def confirm(self, title: str, text: str, ok: str) -> bool:
        """A question in the program's own style: True with the confirm button, False otherwise."""
        from PySide6.QtCore import QEventLoop

        dlg = Overlay(self, title, 480, closable=False)  # (#confirm-window)
        body = QLabel(text)
        body.setWordWrap(True)
        body.setStyleSheet(f"color:{theme.MUTED};")
        body.setContentsMargins(22, 0, 22, 16)
        dlg.lay.addWidget(body)
        foot = QWidget()
        foot.setObjectName("foot")
        foot.setAttribute(Qt.WA_StyledBackground, True)
        foot.setStyleSheet(f"QWidget#foot {{ border-top:1px solid {theme.BORDER}; }}")
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(22, 12, 22, 12)
        fl.setSpacing(8)
        fl.addStretch(1)
        result, loop = [False], QEventLoop()
        no = QPushButton(T("Cancel"))
        no.setStyleSheet("min-width:96px; min-height:24px;")
        no.clicked.connect(dlg.close_overlay)
        yes = QPushButton(ok)
        yes.setProperty("primary", True)
        yes.setStyleSheet("min-width:96px; min-height:24px;")
        yes.clicked.connect(lambda: (result.__setitem__(0, True), dlg.close_overlay()))
        fl.addWidget(no)
        fl.addWidget(yes)
        dlg.lay.addWidget(foot)
        dlg.closed.connect(loop.quit)
        dlg.open()
        yes.setFocus()
        loop.exec()
        dlg.deleteLater()
        return result[0]

    def cuda_component(self, action: str) -> None:
        """Installs or removes the optional CUDA component (in the program's folder); the installation runs
        as a job, with its progress in the log."""
        import shutil

        from .. import cuda
        from ..launcher.backend import ROOT_DIR, console_python
        from .jobs import qt_job

        ask = ((T("Install CUDA acceleration"), T("ShotSync will download CuPy and the NVIDIA CUDA libraries (about 1.3 GB, 2.5 GB once installed) into the program folder. The progress is shown in the log."),
                T("Download and install")) if action == "install" else
               (T("Remove the CUDA component"), T("The CUDA component will be deleted from the program folder. The calculations will be done on the processor."), T("Remove")))  # fmt: skip
        if not self.confirm(*ask):
            return
        if self.job is not None:
            self.toast(T("a process is already running"), 5000)
            return
        if action == "remove":
            try:
                shutil.rmtree(cuda.ADDON)
            except OSError as e:
                self.toast(str(e), 5000)
                return
            self.load_system(True)
            return
        cmd = [console_python(), "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir", "--upgrade",
               "--target", cuda.ADDON, cuda.PACKAGE]  # fmt: skip
        job = qt_job(cmd, str(ROOT_DIR))
        job.line.connect(self._line)
        job.done.connect(self._done)
        self.lines = []
        if not job.start():
            self.toast(T("a process is already running"), 5000)
            return
        self.job, self.cuda_job = job, True
        self.sync.set_status(T("Running…"), "running")
        self.toast(T("Installing the CUDA component… The progress is in the log."), 6000)
        self.refresh()

    # --- layout
    def _top_bar(self) -> QWidget:
        """(#top) the mark and name of the program, what is open; the language, the log and the settings."""
        bar = QFrame()
        bar.setObjectName("topbar")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(24, 12, 24, 12)
        lay.setSpacing(12)
        mark = QLabel()
        mark.setPixmap(svg_pixmap(icons.BRAND, 26))
        lay.addWidget(mark)
        brand = QLabel("ShotSync")
        brand.setObjectName("brand")
        lay.addWidget(brand)
        self.subtitle = QLabel()
        self.subtitle.setStyleSheet(f"color:{theme.MUTED}; font-size:13px;")
        self.subtitle.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        lay.addWidget(self.subtitle, 1)
        lay.addSpacing(4)
        self.langs = Segmented([("en", "EN"), ("es", "ES")], i18n.language(), "lang")
        self.langs.setToolTip("Language / Idioma")
        self.langs.chosen.connect(self.set_language)
        lay.addWidget(self.langs)
        lay.setSpacing(10)
        self.log_btn = IconButton(icons.LOG, T("Log and command"), theme.BAD)
        self.log_btn.clicked.connect(self.open_log)
        lay.addWidget(self.log_btn)
        self.adv_btn = IconButton(icons.SETTINGS, T("Advanced settings"), theme.WARN)
        self.adv_btn.clicked.connect(self.open_advanced)
        lay.addWidget(self.adv_btn)
        return bar

    def _side(self) -> QWidget:
        """(aside#export) the pitch, the outputs and the buttons."""
        side = QFrame()
        side.setObjectName("side")
        side.setFixedWidth(340)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(20, 16, 20, 20)
        lay.setSpacing(12)
        head = QLabel(T("Export"))
        head.setProperty("heading", True)
        head.setStyleSheet("min-height:22px;")  # (line-height 1.45 of the page)
        lay.addWidget(head)
        pitch = QVBoxLayout()  # (#pitch-row)
        pitch.setSpacing(4)
        lab = QLabel(T("Pitch of the source audio"))
        lab.setStyleSheet("color:#c9ced6; font-size:12px; min-height:17px;")
        pitch.addWidget(lab)
        self.pitch = OptionRow(self, "pitch", card=True) if "pitch" in self.opts.opts else QWidget()
        pitch.addWidget(self.pitch)
        lay.addLayout(pitch)
        self.export_cards = {e["d"]: ExportCard(self, e) for e in EXPORTS if e["d"] in self.opts.opts}
        for c in self.export_cards.values():
            lay.addWidget(c)
        lay.addStretch(1)

        def pair(a, b):
            row = QHBoxLayout()
            row.setSpacing(10)
            for w in (a, b):  # (.run-buttons button: 38 px high; min-height in the sheet = the text part)
                w.setStyleSheet("min-height:24px;")
                row.addWidget(w)
            lay.addLayout(row)

        self.cancel_btn = QPushButton(T("Cancel"))
        self.cancel_btn.setProperty("danger", True)
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel)
        self.analyse_btn = QPushButton()
        self.analyse_btn.clicked.connect(lambda: self.launch("analyse"))
        pair(self.cancel_btn, self.analyse_btn)
        self.edit_btn = QPushButton(T("Edit"))
        self.edit_btn.setToolTip(T("Opens the editor: the analysis on a timeline down to single frames, with the source and target frames side by side"))
        self.edit_btn.setStyleSheet("font-size:14px; min-height:24px;")
        self.edit_btn.clicked.connect(self.open_editor)
        lay.addWidget(self.edit_btn)
        self.export_btn = QPushButton()
        self.export_btn.setProperty("primary", True)
        self.export_btn.setStyleSheet("font-size:15px; min-height:34px;")
        self.export_btn.clicked.connect(lambda: self.launch("export"))
        lay.addWidget(self.export_btn)
        return side

    # --- changes (the page's input / change / click handlers)
    def all_rows(self) -> list:
        rows = [r for c in self.cards.values() for r in c.rows.values()]
        if isinstance(self.pitch, OptionRow):
            rows.append(self.pitch)
        for dlg in (self.options_dlg, self.advanced_dlg):
            if dlg is not None and dlg.isVisible():
                rows += dlg.rows
        return rows

    def render(self, d: str) -> None:
        for r in self.all_rows():
            if r.d == d:
                r.render()

    def changed(self, d: str, value, render: bool) -> None:
        o = self.opts
        if kind_of(o.opts[d]) == "bool":
            o.V[d] = bool(value)
        else:
            o.set_value(d, value)
        if render:
            self.render(d)
            if d == "project_format":
                self._project_path()
            if any(d in e["opts"] for e in EXPORTS):
                self.update_exports()
            if self.advanced_dlg is not None and self.advanced_dlg.isVisible():
                self.advanced_dlg.render()
        self.refresh()

    def finished(self, d: str) -> None:
        """A text field left (change): the row drawn again; a new video is read."""
        if d in ("source", "target"):
            self.render(d)
            self.probe(d)
            self.video_changed(d)
            if d == "target":
                self._project_path()
            return
        self.render(d)
        self.update_exports()
        if d == "analysis":
            self.check_analysis()
        self.refresh()

    def switched(self, d: str, on: bool) -> None:
        self.opts.V[d]["on"] = on
        if d in EXPORT_MAIN:
            if d == "project":
                self._project_path()
            self.update_exports()
            if self.options_dlg is not None and self.options_dlg.e["d"] == d:
                self.options_dlg.enable.blockSignals(True)
                self.options_dlg.enable.setChecked(on)
                self.options_dlg.enable.blockSignals(False)
        else:
            self.render(d)
        if d == "analysis":
            self.check_analysis()
        self.refresh()

    def reset(self, d: str) -> None:
        self.opts.reset(d)
        self.render(d)
        if d == "project_format":
            self._project_path()
        self.update_exports()
        self.refresh()

    def reset_all(self) -> None:
        self.opts.reset_all()
        self.render_all()

    def sub_part(self, d: str, i: int, key: str, value) -> None:
        lst = self.opts.V[d]
        if i >= len(lst):
            return
        path, lang, forced = split_sub(lst[i])
        n = {"path": path, "lang": lang, "forced": forced}
        n[key] = value
        lst[i] = join_sub(n["path"], n["lang"], n["forced"])
        self.update_exports()
        self.refresh()

    def remove_item(self, d: str, i: int) -> None:
        del self.opts.V[d][i]
        self.render(d)
        self.update_exports()
        self.refresh()

    def sub_ticked(self, which: str, key: str, on: bool) -> None:
        self.opts.toggle_sub(which, key, on)
        self.update_exports()
        self.refresh()

    def card_note(self, d: str) -> str:
        if d == "sub":  # the embedded subtitles: which ones go into each output is chosen in its options
            info = self.opts.info.get("source")
            n = info and info.get("text_subs")
            if info and not n:
                return T("no embedded text subtitles")
            return T("{0} embedded (text) · chosen in each output", n) if n else T("embedded ones · chosen in each output")
        return T("already synced with the target")

    def _project_path(self) -> None:
        if self.opts.update_project_path():
            self.render("project")

    def update_exports(self) -> None:
        for c in self.export_cards.values():
            c.update_card()
        if self.options_dlg is not None and self.options_dlg.isVisible():
            for r in self.options_dlg.rows:
                r.set_off(not self.opts.is_active(r.d))
                if r.d in SUB_LISTS:
                    r.render()

    def render_all(self) -> None:
        for r in self.all_rows():
            r.render()
        self.update_exports()
        if self.advanced_dlg is not None and self.advanced_dlg.isVisible():
            self.advanced_dlg.render()
        self.refresh()

    # --- the videos
    def probe(self, side: str) -> None:
        """What the video has and a frame of it, read in the background (videoInfo)."""
        path = (self.opts.V.get(side) or "").strip()
        self.opts.info[side] = None
        self.probed.pop(side, None)
        card = self.cards[side]
        if not path:
            card.info.setText("")
            card.thumb.clear()
            self._probe_done(side)
            return
        card.info.setText("…")
        lang = i18n.language()

        def run():
            from ..launcher.backend import probe, thumbnail

            try:
                info = probe(Path(path), lang)
            except Exception as e:  # noqa: BLE001 (shown on the card)
                self._probed.emit(side, str(e), None)
                return
            try:
                img = thumbnail(path)
            except Exception:  # noqa: BLE001
                img = None
            self._probed.emit(side, info, img)

        threading.Thread(target=run, daemon=True).start()

    def _show_probe(self, side: str, info, img) -> None:
        self.probed[side] = (info, img)
        card = self.cards[side]
        if isinstance(info, str):
            card.info.setText(T("Cannot read: {0}", info))
            card.info.setStyleSheet(f"color:{theme.BAD};")
            card.thumb.clear()
        else:
            self.opts.info[side] = info
            v = info.get("video") or {}
            n_a, n_s = len(info.get("audio") or []), info.get("subs", 0)
            fps = v.get("fps")
            fps = (int(fps) if isinstance(fps, float) and fps.is_integer() else fps) or "?"  # (as the page wrote it: 24, 23.976)
            dur = tc_plain(info.get("duration") or 0)  # (the page read the videos before the analysis: h:mm:ss)
            text = (f"<b>{v.get('codec') or '?'}</b> · {v.get('width') or '?'}×{v.get('height') or '?'} · {fps} fps · "
                    f"{dur} · {T('1 audio' if n_a == 1 else '{0} audio tracks', n_a)} · "
                    f"{T('1 subtitle' if n_s == 1 else '{0} subtitles', n_s)}")  # fmt: skip
            card.info.setStyleSheet("")
            card.info.setText(text)
            card.info.setToolTip(text.replace("<b>", "").replace("</b>", ""))
            if img:
                pm = QPixmap.fromImage(QImage.fromData(img))
                card.thumb.setPixmap(pm.scaled(card.thumb.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))
        self._probe_done(side)

    def _probe_done(self, side: str) -> None:
        self.render(side + "_track")
        if side == "source":
            self.render("sub")
            self.update_exports()
        self.refresh()

    def video_changed(self, side: str) -> None:
        value = (self.opts.V.get(side) or "").strip()
        if value == self.previous.get(side):
            return
        self.previous[side] = value
        for k in self.opts.video_changed(side):
            self.render(k)
            self.toast(T("{0}: back to the default value", T(LABELS.get(k, k))))
        self.check_analysis()

    def choose(self, d: str) -> None:
        """The dialog of a path option (choose): a video, a saved analysis, a file to save, a folder…"""
        o, V = self.opts, self.opts.V
        kind = DIALOGS.get(d, "any")
        if d == "audio":
            kind = "save:" + AUDIO_EXT.get(V.get("codec"), ".wav")
        cur = V[d] if isinstance(V[d], str) else (V[d].get("val") if isinstance(V[d], dict) else "") or ""
        initial = cur or V.get("target") or V.get("source") or ""
        if kind.startswith("save") and not cur and V.get("target"):
            t = V["target"]
            initial = t[: t.rfind(".")] if "." in file_name(t) else t
            initial += ".synced" + kind.split(":")[1]
        from ..launcher.backend import SUBTITLE_PATTERNS, VIDEO_PATTERNS

        start = initial if Path(initial).is_dir() else str(Path(initial).parent) if initial else ""
        if kind.startswith("save"):
            ext = kind.split(":")[1]
            path, _ = QFileDialog.getSaveFileName(self, T("Save as"), initial, f"*{ext} (*{ext});;{T('All files')} (*)")
        elif kind == "folder":
            path = QFileDialog.getExistingDirectory(self, T("Choose folder"), start)
        else:
            filters = {"video": (T("Choose video"), f"{T('Video')} ({VIDEO_PATTERNS})"),
                       "sub": (T("Choose subtitles"), f"{T('Subtitles')} ({SUBTITLE_PATTERNS})"),
                       "analysis": (T("Choose a saved analysis"), f"{T('Saved analysis')} (*.json)"),
                       "exe": (T("Choose program"), f"{T('Program')} (*.exe)" if sys.platform == "win32" else "")}  # fmt: skip
            title, flt = filters.get(kind, (T("Choose file"), ""))
            path, _ = QFileDialog.getOpenFileName(self, title, start, (flt + ";;" if flt else "") + f"{T('All files')} (*)")
        if not path:
            return
        path = str(Path(path))  # with the separators of this system
        if kind_of(o.opts[d]) == "list":
            V[d].append(path)
            self.update_exports()
        else:
            o.set_value(d, path)
        self.render(d)
        if d in ("source", "target"):
            self.probe(d)
            self.video_changed(d)
        if d == "target":
            self._project_path()
        if d == "analysis":
            V["analysis"]["on"] = True
            self.render(d)
            self.check_analysis()
        self.refresh()

    # --- the saved analysis
    def check_analysis(self) -> None:
        from ..launcher.backend import find_analysis

        V, o = self.opts.V, self.opts
        o.has_analysis, self.analysis_info = False, None
        if V.get("target"):
            try:
                j = find_analysis(o.analysis_path(), V.get("target") or "", V.get("source") or "")
                o.has_analysis, self.analysis_info = bool(j.get("ok")), j
            except Exception:  # noqa: BLE001
                pass
        self.update_subtitle()
        if self.job is None:  # the saved analysis on the bar (loadSavedModel)
            from ..launcher.backend import analysis_model

            try:
                j = analysis_model(o.analysis_path(), V.get("target") or "", V.get("source") or "") if V.get("target") else {"ok": False}
            except Exception:  # noqa: BLE001
                j = {"ok": False}
            self.sync.bar.mark = None
            self.model.load(j)
            self.review.render()
        self.redraw()
        self.refresh()

    def update_subtitle(self) -> None:
        """What is open, next to the name of the program."""
        V, o = self.opts.V, self.opts
        name = file_name(V.get("target") or "")
        a = self.analysis_info or {}
        if not V.get("target"):
            text = T("Choose the two versions")
        elif o.has_analysis:
            text = (T("{0} · analysis saved {1} (source: {2})", name, a.get("date"), a.get("source")) if a.get("source")
                    else T("{0} · analysis saved {1}", name, a.get("date")))  # fmt: skip
        else:
            text = T("{0} · not analysed yet", name)
        self.subtitle.setText(text)

    # --- buttons, command, saving
    def refresh(self) -> None:
        o = self.opts
        for r in self.all_rows():
            r.set_off(not o.is_active(r.d))
        exp, ana = o.build("export"), o.build("analyse")
        n = len(o.selected_exports())
        if n == 0:
            text = T("Choose what to export")
        elif o.has_analysis:
            text = T("Export 1 item" if n == 1 else "Export {0} items", n)
        else:
            text = T("Analyse and export 1 item" if n == 1 else "Analyse and export {0} items", n)
        self.export_btn.setText(text)
        running = self.job is not None
        self.export_btn.setEnabled(not exp[1] and not running)
        self.analyse_btn.setText(T("Analyse again" if o.has_analysis else "Analyse"))
        self.analyse_btn.setEnabled(not ana[1] and not running)
        self.edit_btn.setEnabled(o.has_analysis and not running)
        self.cancel_btn.setEnabled(running)
        args, errors = exp if n else ana
        self.command = " ".join(q(x) for x in [self.python, self.program] + args)
        self.errors = " · ".join(errors)
        self.log_btn.set_dot(bool(self.errors))
        self.adv_btn.set_dot(o.advanced_changed())
        if self.log_dlg is not None:
            self.log_dlg.set_command(self.command)
            self.log_dlg.errors.setText(self.errors)
        self.save_timer.start()
        self.send_performance()

    def save(self) -> None:
        self.settings.setValue("options", json.dumps(self.opts.V))

    # --- running the analysis or the export (launch, poll)
    def launch(self, mode: str) -> None:
        from .jobs import program_command, qt_job

        args, errors = self.opts.build(mode)
        if errors:
            self.toast(" · ".join(errors), 5000)
            return
        cmd, cwd, err = program_command(args)
        if err:
            self.toast(T(err[0], *err[1:]), 5000)
            return
        job = qt_job(cmd, cwd)
        job.line.connect(self._line)
        job.event.connect(self._event)
        job.done.connect(self._done)
        self.analysed = mode == "analyse" or not self.opts.has_analysis
        self.command = " ".join(q(x) for x in [self.python, self.program] + args)
        self.lines = []
        if self.log_dlg is not None:
            self.log_dlg.log.setPlainText("")
        if not job.start():
            self.toast(T("a process is already running"), 5000)
            return
        self.job = job
        if self.analysed:
            self.model.reset()
            self.sync.bar.view = None
            self.review.render()
        self.model.live = True
        self.sync.set_status(T("Running…"), "running")
        self.redraw()
        self.refresh()

    def cancel(self) -> None:
        if self.job is not None:
            self.job.cancel()

    def _line(self, text: str, replace: bool) -> None:
        """A line of the program: a progress line (same step, with %) takes the place of the previous one."""

        def step(x):
            return x.split(":")[0] if "%" in x else None

        last = self.lines[-1] if self.lines else None
        if last is not None and ((replace and self.last_replace) or (step(text) and step(text) == step(last))):
            self.lines[-1] = text
        else:
            self.lines.append(text)
        self.last_replace = replace
        if self.log_dlg is not None and self.log_dlg.isVisible():
            lg = self.log_dlg.log
            bar = lg.verticalScrollBar()
            at_bottom = bar.value() >= bar.maximum() - 30
            lg.setPlainText("\n".join(self.lines))
            if at_bottom:
                bar.setValue(bar.maximum())

    def _event(self, ev: dict) -> None:
        if self.model.apply_event(ev):
            self.sync.bar.view = None
        m = self.model
        if m.progress and (m.progress.get("fraction") or 0) < 1:
            label = i18n.program_text(m.progress.get("label") or "")
            self.sync.set_status(f"{label} · {round((m.progress.get('fraction') or 0) * 100)} %", "running")
        elif m.phase in PHASES:
            self.sync.set_status(T(PHASES[m.phase]), "running")
        if ev.get("kind") in ("video", "audio", "start"):
            self.review_timer.start()
        self.redraw()

    def _done(self, code: int) -> None:
        self.job = None
        self.model.live = False
        if self.cuda_job:
            self.cuda_job = False
            self.sync.set_status(T("Finished") if code == 0 else T("Finished with an error (code {0})", code), "ok" if code == 0 else "bad")
            self.toast(T("CUDA component installed." if code == 0 else "The CUDA component could not be installed: see the log."), 6000)
            self.load_system(True)
            self.refresh()
            return
        if code == 0:
            self.sync.set_status(T("Finished"), "ok")
        else:
            self.sync.set_status(T("Finished with an error (code {0})", code), "bad")
        self.check_analysis()
        self.refresh()

    # --- the bar, the preview, See and Listen
    def redraw(self) -> None:
        m, s = self.model, self.sync
        s.summary.setText(m.summary())
        s.play.setEnabled(bool(m.duration) and self.opts.has_analysis)
        s.whole.setEnabled(s.bar.view is not None)
        s.bar.update()

    def bar_changed(self) -> None:
        self.sync.whole.setEnabled(self.sync.bar.view is not None)

    def highlight(self, a, b) -> None:
        self.sync.bar.highlight = None if a is None else (a, b)
        self.sync.bar.update()

    def show_frames(self, t: float) -> None:
        V = self.opts.V
        FramesDialog(self, t, V.get("source") or "", V.get("target") or "", self.opts.analysis_path(), self.model).open()

    def listen(self, t: float) -> None:
        self.sync.bar.mark = t
        self.play(t)

    def play(self, t: float) -> None:
        """The preview window plays the synced film from the original files, from t."""
        from ..launcher.backend import find_analysis

        V = self.opts.V
        if not V.get("target"):
            return
        found = find_analysis(self.opts.analysis_path(), V["target"], V.get("source") or "")
        if not found.get("ok"):
            self.toast(T("There is no analysis for these videos yet."), 6000)
            return
        d = json.loads(Path(found["path"]).read_text(encoding="utf-8"))
        source = V.get("source") if V.get("source") and Path(V["source"]).is_file() else d["source"]["path"]
        target = V["target"] if Path(V["target"]).is_file() else d["target"]["path"]
        if self.preview is None:
            from ..launcher.qtapp import PreviewWindow

            self.preview = PreviewWindow(self)
        self.preview.open(d, source, target, max(0.0, t), V.get("pitch", "keep") == "keep", bool(V.get("silent_gaps")), i18n.language())
        self.sync.bar.playhead = max(0.0, t)
        self.player_timer.start()
        self._poll_player()

    def play_jump(self, delta: float) -> None:
        p = self.preview
        if p is not None and p.running():
            p.player.seek(p.player.now() + delta)

    def _poll_player(self) -> None:
        p = self.preview
        on = p is not None and p.running()
        bar = self.sync.bar
        bar.playhead = p.player.pos if on else None
        for b in self.sync.jumps:
            b.setEnabled(on)
        if not on:
            self.player_timer.stop()
            bar.mark = None  # the preview window closed: the marker goes too
        bar.update()

    def open_editor(self) -> None:
        """The editor, as a screen of this window in place of the analysis view (← Back / Esc returns)."""
        from ..launcher.backend import analysis_model
        from .editor import EditorScreen

        if self.editor is not None:
            self.stack.setCurrentWidget(self.editor)
            return
        V = self.opts.V
        data = analysis_model(self.opts.analysis_path(), V.get("target") or "", V.get("source") or "")
        if not data.get("ok"):
            self.toast(T("There is no analysis for these videos yet."), 5000)
            return
        if self.preview is not None:
            self.preview.close()  # one sound at a time
        for dlg in (self.options_dlg, self.advanced_dlg, self.log_dlg):
            if dlg is not None:
                dlg.close_overlay()
        w = EditorScreen(data, V.get("pitch", "keep") == "keep", bool(V.get("silent_gaps")))
        w.saved.connect(self.check_analysis)
        w.back.connect(self.close_editor)
        self.editor = w
        self.stack.addWidget(w)
        self.stack.setCurrentWidget(w)
        w.timeline.setFocus()

    def close_editor(self) -> None:
        w, self.editor = self.editor, None
        if w is None:
            return
        self.stack.setCurrentIndex(0)
        self.stack.removeWidget(w)
        w.deleteLater()
        self.check_analysis()

    def options_window(self, d: str) -> None:
        e = next(x for x in EXPORTS if x["d"] == d)
        if self.options_dlg is not None:
            self.options_dlg.close_overlay()
            self.options_dlg.deleteLater()
        self.options_dlg = OptionsDialog(self, e)
        self.options_dlg.open()

    def open_advanced(self) -> None:
        if self.advanced_dlg is None:
            self.advanced_dlg = AdvancedDialog(self)
        else:
            self.advanced_dlg.render()
        self.advanced_dlg.open()

    def open_log(self) -> None:
        if self.log_dlg is None:
            self.log_dlg = LogDialog(self)
        self.log_dlg.set_command(self.command)
        self.log_dlg.errors.setText(self.errors)
        self.log_dlg.log.setPlainText("\n".join(self.lines))
        self.log_dlg.open()
        self.log_dlg.log.verticalScrollBar().setValue(self.log_dlg.log.verticalScrollBar().maximum())

    def set_language(self, code: str) -> None:
        """The language, changed in this same window: its contents are made again with the texts (and the help
        of the options) of the other language, with the screen frozen meanwhile, so nothing flickers. What is
        open stays: the videos, the bar (zoom, view, marker), the list, the preview, a job running."""
        if code == i18n.language():
            return
        self.save()
        self.settings.setValue("lang", code)
        i18n.set_language(code)
        self.setUpdatesEnabled(False)
        try:
            for dlg in (self.options_dlg, self.advanced_dlg, self.log_dlg):
                if dlg is not None:
                    dlg.hide()
                    dlg.deleteLater()
            self.options_dlg = self.advanced_dlg = self.log_dlg = None
            old = Options(read_options(code))  # the same values, the help texts of the other language
            old.V, old.info, old.has_analysis, old.auto_project = self.opts.V, self.opts.info, self.opts.has_analysis, self.opts.auto_project
            self.opts = old
            bar = self.sync.bar
            keep = (bar.view, bar.mark, bar.playhead, self.review.show_all, self.sync.status.text(), self.sync.status.styleSheet(),
                    [b.isEnabled() for b in self.sync.jumps])  # fmt: skip
            page = self.stack.widget(0)
            self.stack.insertWidget(0, self._build_page())
            self.stack.removeWidget(page)
            page.deleteLater()
            self.stack.setCurrentWidget(self.editor if self.editor is not None else self.stack.widget(0))
            bar = self.sync.bar
            bar.view, bar.mark, bar.playhead, self.review.show_all = keep[:4]
            if self.job is not None:  # (the next line of the program writes it in the new language)
                self.sync.status.setText(keep[4])
                self.sync.status.setStyleSheet(keep[5])
            for b, on in zip(self.sync.jumps, keep[6]):
                b.setEnabled(on)
            for side, (info, img) in self.probed.items():
                self._show_probe(side, info, img)
            self.update_subtitle()
            self.review.render()
            self.redraw()
            self.refresh()
        finally:
            self.setUpdatesEnabled(True)

    def toast(self, text: str, ms: int = 2500) -> None:
        self.toast_label.show_text(text, ms)

    def closeEvent(self, e) -> None:
        if self.editor is not None:  # the editor open: its changes not saved first
            if not self.editor.confirm_leave():
                e.ignore()
                return
            self.editor.stop()
        if self.job is not None:
            self.job.cancel()
        if self.preview is not None:
            self.preview.close()
        self.save()
        for dlg in (self.options_dlg, self.advanced_dlg, self.log_dlg):
            if dlg is not None:
                dlg.close_overlay()
        super().closeEvent(e)


def pyav_ready() -> bool:
    """PyAV is there (the pictures of the editor and of the preview); if not, a window says how to install it."""
    from ..video import stills

    command = stills.missing()
    if command is None:
        return True
    from PySide6.QtWidgets import QMessageBox

    from .. import applog

    applog.error("PyAV is not installed in %s (Python %s)", sys.executable, sys.version.split()[0])

    if sys.version_info < (3, 12):
        text = T("ShotSync needs PyAV (the av package), which needs Python 3.12 or later; this Python is {1}.\n\nInstall Python 3.12 or later, then: pip install -r requirements.txt", command, f"{sys.version_info.major}.{sys.version_info.minor}")
    else:
        text = T("ShotSync needs PyAV (the av package) to show and play the videos, and it is not installed in this Python.\n\nInstall it with:\n{0}\n\nand open ShotSync again.", command)
    box = QMessageBox(QMessageBox.Critical, "ShotSync", text)
    box.setTextInteractionFlags(Qt.TextSelectableByMouse)  # (the command can be copied)
    box.exec()
    return False


def main(argv=None) -> int:
    """The ShotSync window (python -m shotsync.launcher, ShotSync.bat / .command / .sh). Returns the exit code."""
    import os
    import shutil

    ap = argparse.ArgumentParser(prog="shotsync.launcher", description="ShotSync window")
    ap.add_argument("--lang", default="", help="en or es (default: the one chosen last time)")
    a = ap.parse_args(argv)
    from .. import applog

    applog.start()
    for program in ("ffmpeg", "ffprobe"):
        if not shutil.which(program):
            applog.error("%s not found in the PATH", program)
            print(f"{program} not found in the PATH", file=sys.stderr)
            return 1
    if os.name == "nt":  # its own entry in the taskbar, with its icon (not grouped with Python's)
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ShotSync.ShotSync")
        except (AttributeError, OSError):
            pass
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("ShotSync")
    icon = Path(__file__).with_name("icon.ico" if os.name == "nt" else "icon.png")
    if icon.is_file():
        from PySide6.QtGui import QIcon

        app.setWindowIcon(QIcon(str(icon)))  # every window of the program: main, preview, editor
    theme.apply(app)
    from PySide6.QtCore import QLocale

    # the language chosen last time; the first time, the one of the system (Spanish or English)
    first = "es" if QLocale.system().language() == QLocale.Spanish else "en"
    lang = a.lang or str(QSettings("ShotSync", "ShotSync").value("lang", first))
    i18n.set_language(lang)
    if not pyav_ready():
        return 1
    from ..launcher.backend import PACKAGE_DIR, console_python

    w = AnalysisView(read_options(lang), str(PACKAGE_DIR), console_python())
    screen = app.primaryScreen().availableGeometry()
    w.resize(min(1500, screen.width() - 40), min(950, screen.height() - 40))
    w.move(screen.center() - w.rect().center())
    w.showMaximized()
    code = app.exec()
    if w.job is not None:  # (closing the window stops a running analysis or export: closeEvent)
        w.job.cancel()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
