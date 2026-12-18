"""The editor of the program window (ui/analysis.py shows it in place of the analysis view): the two pictures
compared, the controls of what is selected, the timeline with its tools, the level meters; the same layout and
behaviour as the editor of the former web page.

    python -m shotsync.ui.editor --target <video> [--source <video>] [--analysis <file>] [--lang es]   (on its own, for testing)
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,  # fmt: skip
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from . import i18n, icons, theme
from .editmodel import EditModel
from .i18n import T
from .timeline import RULER, Timeline, ZoomBar, tc
from .widgets import FlowLayout, Segmented, Toast, svg_icon

# the controls of the selection (#ed-tools: small buttons, labels in grey)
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
    """A time typed in the corner (edParseTc): h:mm:ss:ff as the ruler counts it, or digits only (hhmmssff)."""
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
    """The level meters on the right of the timeline (edDrawMeters): one per channel of the audio being played,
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
            self.player.stop()
            self.player.setParent(None)
            self.player.deleteLater()
        self.player = player
        player.setParent(self)
        player.setGeometry(self.rect())
        player.show()

    def resizeEvent(self, _e) -> None:
        if self.player is not None:
            self.player.setGeometry(self.rect())


class EditorScreen(QWidget):
    """The editor as a screen of the program window: the analysis view shows it in place of itself and comes
    back with "← Back" or Esc (as the editor of the former web page)."""

    saved = Signal()  # the edits were written in the analysis
    back = Signal()  # "← Back" / Esc, once the changes not saved were saved or discarded
    _match_ready = Signal()

    def __init__(self, data: dict, keep_pitch: bool = True, silent_gaps: bool = False):
        super().__init__()
        self.setObjectName("page")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.data, self.keep_pitch, self.silent_gaps = data, keep_pitch, silent_gaps
        self.analysis = json.loads(Path(data["raw"]["path"]).read_text(encoding="utf-8"))
        self.model = EditModel(data["raw"], data["fps"], data["duration"])
        self.source, self.target = data["source_path"], data["target_path"]
        self.mode, self.alpha = "side", 0.5
        self.rev_timer = None  # J: backwards, the picture every 100 ms
        self.src_state = None  # (source time, inside a segment) of the frame shown
        self.loop = False  # playing from in to out again and again (Ctrl+Shift+Space)
        lay = QVBoxLayout(self)  # (#editor-screen: padding 14px 20px 16px, gap 10px)
        lay.setContentsMargins(20, 14, 20, 16)
        lay.setSpacing(10)
        lay.addLayout(self._top_bar())
        lay.addLayout(self._view_bar())
        stage = QFrame()  # (#ed-stage: the pictures)
        stage.setObjectName("stage")
        stage.setStyleSheet(f"QFrame#stage {{ background:#0c0e12; border:1px solid {theme.BORDER}; border-radius:8px; }}")
        stage.setMinimumHeight(160)
        sl = QVBoxLayout(stage)
        sl.setContentsMargins(1, 1, 1, 1)
        self.viewer = Viewer()
        sl.addWidget(self.viewer)
        lay.addWidget(stage, 1)
        self.note = QLabel()  # (.ed-note: there is no source picture here)
        self.note.setStyleSheet("color:#e0b85a; font-size:12px;")
        self.note.setMinimumHeight(16)
        lay.addWidget(self.note)
        bar = QHBoxLayout()  # (.ed-toolbar: the controls of the selection, the help, play)
        bar.setSpacing(14)
        self.tools_box = QWidget()
        self.tools_box.setObjectName("tools")
        self.tools_box.setStyleSheet(TOOLS_STYLE)
        self.tools_lay = FlowLayout(self.tools_box, 14, 6)
        pol = QSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        pol.setHeightForWidth(True)
        self.tools_box.setSizePolicy(pol)
        bar.addWidget(self.tools_box, 1)
        helpq = QLabel("?")
        helpq.setFixedSize(22, 22)
        helpq.setAlignment(Qt.AlignCenter)
        helpq.setStyleSheet(f"border:1px solid #363c47; border-radius:11px; color:{theme.MUTED}; font-size:12px;")
        helpq.setToolTip(T(icons.HELP_TIP))
        helpq.setCursor(Qt.WhatsThisCursor)
        bar.addWidget(helpq, 0, Qt.AlignVCenter)
        self.play_btn = QPushButton("▶")
        self.play_btn.setProperty("primary", True)
        self.play_btn.setMinimumWidth(56)
        self.play_btn.setToolTip(T("Play / pause (space)"))
        self.play_btn.setFocusPolicy(Qt.NoFocus)
        self.play_btn.clicked.connect(self.toggle)
        bar.addWidget(self.play_btn, 0, Qt.AlignVCenter)
        lay.addLayout(bar)
        self.inputs = {}
        self.match = None  # the waveform check of the selected clip
        self._measure_timer = QTimer(self)
        self._measure_timer.setSingleShot(True)
        self._measure_timer.setInterval(300)
        self._measure_timer.timeout.connect(self._measure)
        self._match_ready.connect(self._tools, Qt.QueuedConnection)
        self.timeline = Timeline(self.model, self.source, self.target, data.get("audio_speed", 1.0))
        lay.addWidget(self._timeline_panel())
        self.toast = Toast(self)
        self.timeline.seek.connect(self._seek)
        self.timeline.scrub.connect(self._scrub)
        self.timeline.play_at.connect(self._play_at)
        self.timeline.tracks_changed.connect(self._tracks)
        self.timeline.edited.connect(self._edited)
        self.timeline.message.connect(self._message)
        self.timeline.selection_changed.connect(self._info)
        self.timeline.tool_changed.connect(lambda _t: (self._info(), self._tool_state()))
        self.timeline.context.connect(self._menu)
        self.timeline.marker_edit.connect(lambda: (self._tools(), self._focus("marker")))
        self.rebuild = QTimer(self)  # the player plays the changes, a moment after the last one
        self.rebuild.setSingleShot(True)
        self.rebuild.setInterval(300)
        self.rebuild.timeout.connect(self._replay)
        self.status_timer = QTimer(self)  # the times, the note and the level meters (20 a second playing, 4 paused)
        self.status_timer.timeout.connect(self._status)
        self.status_timer.start(250)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)  # (a normal timer of Windows wakes every ~15.6 ms: uneven frames)
        self.timer.timeout.connect(self._advance)
        self._new_player(0.0)
        self._times()
        self._info()  # (the hint of the toolbar, the buttons)
        self.timeline.setFocus()

    # --- layout --------------------------------------------------------------------------------------------

    def _top_bar(self):
        """(.ed-bar) ← Back, the title, what is selected (on the right), undo, redo, Save."""
        bar = QHBoxLayout()
        bar.setSpacing(16)
        back = QPushButton(T("← Back"))
        back.setFocusPolicy(Qt.NoFocus)
        back.setToolTip("Esc")
        back.clicked.connect(self.go_back)
        bar.addWidget(back)
        title = QLabel(f"<b style='font-size:15px'>{T('Editor')}</b>&nbsp;&nbsp;<span style='color:{theme.MUTED}; font-size:13px'>"
                       f"{self.target.replace(chr(92), '/').split('/')[-1]}</span>")  # fmt: skip
        title.setTextFormat(Qt.RichText)
        bar.addWidget(title)
        self.dirty_label = QLabel(T("• Unsaved changes"))
        self.dirty_label.setStyleSheet("color:#e0b85a; font-size:12.5px;")
        self.dirty_label.hide()
        bar.addWidget(self.dirty_label)
        self.info = QLabel()  # (#ed-info)
        self.info.setStyleSheet("color:#c9ced6; font-size:12.5px;")
        self.info.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.info.setMinimumWidth(40)  # a long text is cut, it never widens the window
        self.info.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        bar.addWidget(self.info, 1)
        self.undo_btn, self.redo_btn = QPushButton("↶"), QPushButton("↷")
        for b, tip, key in ((self.undo_btn, "Undo (Ctrl+Z)", "undo"), (self.redo_btn, "Redo (Ctrl+Y)", "redo")):
            b.setFocusPolicy(Qt.NoFocus)
            b.setStyleSheet("padding:4px 10px; font-size:15px; min-height:22px;")
            b.setToolTip(T(tip))
            b.clicked.connect(lambda _c=False, k=key: self._key_edit(k))
            bar.addWidget(b)
        self.save_btn = QPushButton(T("Save"))
        self.save_btn.setProperty("primary", True)
        self.save_btn.setFocusPolicy(Qt.NoFocus)
        self.save_btn.setToolTip(T("Saves the changes made in the editor to the analysis (a copy of the original is kept)"))
        self.save_btn.clicked.connect(self.save)
        bar.addWidget(self.save_btn)
        return bar

    def _view_bar(self):
        """(.ed-viewbar) how the two pictures are shown, and the time of each one."""
        bar = QHBoxLayout()
        bar.setSpacing(16)
        self.modes = Segmented([(k, T(label)) for k, label in MODES], self.mode)
        for k, tip in (("pip", "The target picture with the source in a corner: drag it to move it, drag its top left corner to resize it"),
                       ("wipe", "Source on the left, target on the right: drag the line"),
                       ("diff", "What changes between the two pictures is light; what matches is black")):  # fmt: skip
            self.modes.buttons[k].setToolTip(T(tip))
        self.modes.chosen.connect(self._set_mode)
        bar.addWidget(self.modes)
        self.alpha_box = QWidget()
        al = QHBoxLayout(self.alpha_box)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(8)
        lab = QLabel(T("Source"))
        lab.setStyleSheet(f"color:{theme.MUTED}; font-size:12.5px;")
        al.addWidget(lab)
        self.alpha_slider = QSlider(Qt.Horizontal)
        self.alpha_slider.setRange(0, 100)
        self.alpha_slider.setValue(int(self.alpha * 100))
        self.alpha_slider.setFixedWidth(140)
        self.alpha_slider.setFocusPolicy(Qt.NoFocus)
        self.alpha_slider.valueChanged.connect(lambda v: self._set_alpha(v / 100))
        al.addWidget(self.alpha_slider)
        self.alpha_box.setVisible(self.mode == "overlay")
        bar.addWidget(self.alpha_box)
        bar.addStretch(1)
        self.times = QLabel()  # (.ed-times)
        self.times.setTextFormat(Qt.RichText)
        self.times.setStyleSheet(f"color:{theme.MUTED}; font-size:12.5px;")
        bar.addWidget(self.times)
        return bar

    def _timeline_panel(self) -> QWidget:
        """(#editor-view) the tool column, the timeline with its corner (the playhead time, snap), the zoom bar,
        the level meters on the right and the legend."""
        panel = QFrame()
        panel.setObjectName("edview")
        panel.setStyleSheet("QFrame#edview { background:#1b1b1b; border:1px solid #2a2a2a; border-radius:10px; }")
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(10, 8, 10, 4)
        pl.setSpacing(0)
        row = QHBoxLayout()
        row.setSpacing(6)
        col = QVBoxLayout()  # (.ed-toolcol)
        col.setContentsMargins(0, 2, 0, 0)
        col.setSpacing(4)
        self.tool_buttons = {}
        for tool, tip, svg in icons.TOOLS:
            b = QPushButton()
            b.setCheckable(True)
            b.setFixedSize(30, 28)
            b.setFocusPolicy(Qt.NoFocus)
            size = 19 if tool == "cut" else 16
            b.setIcon(svg_icon(svg, size, "#cfcfcf", "#ffffff"))
            b.setIconSize(QSize(size, size))
            b.setToolTip(T(tip))
            b.setStyleSheet("QPushButton { background:#262626; border:1px solid #333333; border-radius:5px; padding:0; min-height:26px; min-width:28px; }"
                            "QPushButton:hover:!checked { background:#2e2e2e; }"
                            "QPushButton:checked { background:#2d8ceb; border-color:#2d8ceb; }")  # fmt: skip
            b.clicked.connect(lambda _c=False, t=tool: (self.timeline.set_tool(t), self.timeline.setFocus()))
            col.addWidget(b)
            self.tool_buttons[tool] = b
        col.addStretch(1)
        row.addLayout(col)
        main = QVBoxLayout()
        main.setSpacing(0)
        main.addWidget(self.timeline)
        zoom = ZoomBar(self.timeline)
        main.addWidget(zoom)
        row.addLayout(main, 1)
        self.meters = Meters(self.timeline)
        row.addWidget(self.meters, 0, Qt.AlignTop)
        pl.addLayout(row)
        # the corner of the timeline (.ed-corner): the time of the playhead (type a time + Enter) and snap
        corner = QWidget(self.timeline)
        corner.setGeometry(0, 0, 164, 26)
        corner.setStyleSheet("background:#1d1d1d;")
        cl = QHBoxLayout(corner)
        cl.setContentsMargins(2, 0, 0, 0)
        cl.setSpacing(6)
        self.tc_box = QLineEdit()
        self.tc_box.setFixedWidth(116)
        self.tc_box.setToolTip(T("Playhead position: type a time and press Enter"))
        self.tc_box.setStyleSheet("QLineEdit { background:transparent; border:1px solid transparent; border-radius:4px; color:#2d8ceb;"
                                  " font-size:16px; font-weight:500; padding:1px 4px; min-height:0; }"
                                  "QLineEdit:hover { border-color:#333333; }"
                                  "QLineEdit:focus { background:#111111; border-color:#2d8ceb; }")  # fmt: skip
        self.tc_box.returnPressed.connect(self._tc_typed)
        cl.addWidget(self.tc_box)
        self.snap_btn = QPushButton()
        self.snap_btn.setCheckable(True)
        self.snap_btn.setFixedSize(26, 22)
        self.snap_btn.setFocusPolicy(Qt.NoFocus)
        self.snap_btn.setIcon(svg_icon(icons.SNAP, 14, "#8a8a8a", "#2d8ceb"))
        self.snap_btn.setIconSize(QSize(14, 14))
        self.snap_btn.setToolTip(T(icons.SNAP_TIP))
        self.snap_btn.setStyleSheet("QPushButton { background:transparent; border:1px solid #444444; border-radius:4px; padding:0; min-height:20px; min-width:24px; }"
                                    "QPushButton:checked { border-color:#2d8ceb; }")  # fmt: skip
        self.snap_btn.clicked.connect(self._toggle_snap)
        cl.addWidget(self.snap_btn)
        cl.addStretch(1)
        legend = QHBoxLayout()  # (.ed-legend: padding 8px 0 6px 204px)
        legend.setContentsMargins(204 - 10, 8, 0, 6)
        legend.setSpacing(14)
        for key, text in (("ok", "Synced / validated by the waveform"), ("srcaudio", "Source audio not validated"), ("targetaudio", "Target audio"),
                          ("unverified", "Range not confirmed"), ("diff", "Edit difference"), ("edited", "Edited")):  # fmt: skip
            legend.addWidget(swatch(key, T(text)))
        legend.addStretch(1)
        pl.addLayout(legend)
        self._tool_state()
        return panel

    def _tool_state(self) -> None:
        """The tool column and the snap button as the timeline has them (also after a key: V, C, S…)."""
        for t, b in self.tool_buttons.items():
            b.setChecked(self.timeline.tool == t)
        self.snap_btn.setChecked(self.timeline.snap)

    def _toggle_snap(self) -> None:
        self.timeline.snap = not self.timeline.snap
        self._tool_state()
        self.toast.show_text(T("Snap on" if self.timeline.snap else "Snap off"))
        self.timeline.setFocus()

    def _tc_typed(self) -> None:
        t = parse_tc(self.tc_box.text(), self.model.fps)
        if t is not None:
            self.timeline._go(max(0.0, min(self.model.duration, t)))
        self.timeline.setFocus()

    # --- the player ----------------------------------------------------------------------------------------

    def player_data(self) -> dict:
        """The analysis as the player plays it, with the edits of the model (as the web editor sends them)."""
        M = self.model.model
        return {**self.analysis, "segments": M["segments"], "audio": M["audio"], "gap_gains": M["gap_gains"],
                "blank_ranges": M["blanks"]}  # fmt: skip

    def _new_player(self, t: float, playing: bool = False) -> None:
        from ..launcher.qteditor import EditorPlayer

        old = self.viewer.player
        view = (old.picture.mode, old.picture.alpha) if old else (self.mode, self.alpha)
        pip = (old.picture.pip_w, old.picture.pip_dx, old.picture.pip_dy, old.picture.wipe) if old else None
        mute = old.mute if old else None
        p = EditorPlayer(self.player_data(), self.source, self.target, self.keep_pitch, self.silent_gaps, i18n.language(), self.viewer)
        p.set_view(*view)
        if mute is not None:
            p.mute = mute
        if pip:
            p.picture.pip_w, p.picture.pip_dx, p.picture.pip_dy, p.picture.wipe = pip
        self.viewer.set_player(p)
        p.set_tracks(self.track_state())
        p.paused = not playing
        p.start(t)
        self.timer.start(4)
        self._pace()

    @property
    def player(self):
        return self.viewer.player

    def track_state(self) -> dict:
        """What the player shows and plays: the eyes of V2 / V1, M / S of A1 and A2 (a solo silences the other)."""
        trk = self.timeline.trk
        s, t = trk["source"], trk["target"]
        return {"show_src": trk["picture"]["eye"], "show_dst": trk["frames"]["eye"],
                "mute_src": s["mute"] or (t["solo"] and not s["solo"]), "mute_tgt": t["mute"] or (s["solo"] and not t["solo"])}  # fmt: skip

    def _tracks(self) -> None:
        if self.player:
            self.player.set_tracks(self.track_state())

    def _pace(self) -> None:
        """Every 4 ms while it plays (to feed the sound card and show the frames on time), 10 times a second
        paused."""
        want = 100 if self.player is None or self.player.paused else 4
        if self.timer.interval() != want:
            self.timer.setInterval(want)

    def _advance(self) -> None:
        p = self.player
        if p is None:
            return
        p.advance()
        io = self.timeline.in_out()
        if self.loop and io and not p.paused and p.pos >= io[1]:
            p.play_from(io[0])  # the loop from the in point to the out point
        if not p.paused:
            self.model.pos = p.pos
            self.timeline.follow()
            self.timeline.move_playhead()  # (the tracks stay drawn: only the playhead moves)
            self._times()
        self.play_btn.setText("❚❚" if not p.paused else "▶")
        self._pace()

    def _edited(self) -> None:
        self._buttons()
        self._info()
        self.rebuild.start()

    def _replay(self) -> None:
        """The player plays the edits from the same point (playing if it was): the same player with the new
        data, so the pictures stay on screen and nothing is measured again."""
        p = self.player
        if p is None:
            self._new_player(self.model.pos)
            return
        p.update_data(self.player_data(), p.pos if not p.paused else self.model.pos)
        self._pace()

    def _message(self, text: str) -> None:
        self.toast.show_text(text, 4000)
        self._tool_state()  # (S: snap on / off comes as a message)

    def _info(self) -> None:
        """What is selected, in a line (as the web editor's information under the pictures)."""
        m, fps = self.model, self.model.fps
        s, items = m.sel, m.sel_list()
        if len(items) > 1:
            ns = sum(1 for q in items if q.kind == "segment")
            text = T("{0} items selected", len(items)) + (f" · {T('{0} segments', ns)}" if ns else "") + \
                (f" · {T('{0} audio clips', len(items) - ns)}" if len(items) - ns else "")  # fmt: skip
        elif not s:
            text = ""
        elif s.kind == "segment":
            i = m.model["segments"].index(s.obj)
            a, b, off = m.d["segments"][i]
            seg = s.obj
            of, shots, conf, frames = seg["offset_frames"], seg.get("shots") or 0, seg.get("confidence") or 0, seg["a1"] - seg["a0"] + 1
            text = (f"{T('Segment')} {i + 1} · {tc(a, fps)} – {tc(b, fps)} · {T('offset')} {off:+.3f} s ({of:+g} {T('fr')}) · "
                    f"{T('{0} shots', shots)} · {T('{0} frames', frames)} · {T('confidence')} {float(conf):.2f}"
                    + (f" · {T('edited')}" if m.d["segments_edited"][i] else ""))  # fmt: skip
        elif s.kind == "clip":
            i = m.group_index(s.obj)
            a, b, kind, A = m.d["audio"][i]
            how = {"waveform": "validated by the waveform", "image": "picture only", "unverified": "unverified"}.get(kind, kind)
            G = m.groups[i]
            not_validated = sum(x["end"] - x["start"] for x in G["frags"] if x.get("measured") != "waveform") if len(G["frags"]) > 1 else 0
            info = self.data.get("audio_info") or []
            conf = info[i][0] if i < len(info) and info[i] else 0
            gain = m.d["audio_gain"][i]
            text = (f"{T('Audio clip')} · {tc(a, fps)} – {tc(b, fps)} · {T('offset')} {A * 1000:.2f} ms · {T(how)}"
                    + (f" ({T('{0} s not validated', f'{not_validated:.1f}')})" if not_validated else "")
                    + (f" · {T('reliability')} {float(conf):.1f}" if conf else "")
                    + (f" · {T('gain')} {gain:+g} dB" if gain else "")
                    + (f" · {T('edited')}" if m.d["audio_edited"][i] else ""))  # fmt: skip
        elif s.kind == "gap":
            what = ("Silence here" if s.blank else "Target audio here") if s.track == "audio" else "No synced picture here"
            gg = m.gap_gain(s) if s.track == "audio" and not s.blank else 0
            text = f"{T(what)} · {tc(s.a, fps)} – {tc(s.b, fps)} · {s.b - s.a:.2f} s" + (f" · {T('level over the automatic one')} {gg:+g} dB" if gg else "")
        elif s.kind == "xfade":
            b = m.xfade_of(s)
            text = (f"{T('Crossfade')} · {tc(b['t0'], fps)} · {b['ms']:g} ms"
                    + (f" · {T('automatic')}: {b['auto']} ms" if b.get("user") else f" ({T('automatic')})")) if b else ""  # fmt: skip
        elif s.kind == "marker":
            text = f"{T('Clip marker' if s.clip else 'Marker')} · {tc(m.marker_t(s), fps)}" + (f" · {s.obj['text']}" if s.obj.get("text") else "")
        else:
            text = ""
        self.info.setText(text)
        self._buttons()
        self._measure_timer.start()
        self._tools()

    def _times(self) -> None:
        now = tc(self.model.pos, self.model.fps)
        if not self.tc_box.hasFocus() and self.tc_box.text() != now:
            self.tc_box.setText(now)
        st = self.src_state
        src = tc(st[0], self.analysis["source"]["fps"]) if st and st[0] >= 0 else "–"
        text = (f"<b style='color:{theme.TEXT}'>{T('SOURCE')}</b>&nbsp;&nbsp;{src}&nbsp;&nbsp;&nbsp;&nbsp;"
                f"<b style='color:{theme.TEXT}'>{T('TARGET')}</b>&nbsp;&nbsp;{now}")  # fmt: skip
        if self.times.text() != text:  # (only when a frame changes, not every 4 ms)
            self.times.setText(text)

    def _status(self) -> None:
        """Where the source picture is, the note under the pictures and the level meters (edPollOnce)."""
        p = self.player
        if p is None:
            return
        try:
            st = p.status()
        except Exception:  # noqa: BLE001 (the player is being made again)
            return
        self.src_state = (st.get("src_t", -1), st.get("inside"))
        self.note.setText(T("There is no source picture in this part.") if st.get("inside") is False else "")
        self.meters.update_levels(st.get("levels"), st.get("channels") or [])
        self._times()
        want = 50 if not p.paused or self.rev_timer else 250
        if self.status_timer.interval() != want:
            self.status_timer.setInterval(want)

    def _seek(self, t: float) -> None:
        self.stop_rev()
        self.model.pos = t
        if self.player:
            self.player.seek(t)
        self._times()

    def _scrub(self, t: float) -> None:
        """The playhead being dragged (like Premiere): playing stops, quick pictures follow the mouse and the
        exact frame comes when the mouse lets go (_seek)."""
        self.stop_rev()
        self.model.pos = t
        p = self.player
        if p:
            if not p.paused:
                p.toggle()
            p.scrub(t)
        self._times()

    def _play_at(self, t: float) -> None:
        self.stop_rev()
        self.model.pos = t
        if self.player:
            self.player.play_from(t)
        self._times()

    def toggle(self) -> None:
        self.stop_rev()
        self.loop = False
        if self.player:
            if self.player.paused:
                self.player.play_from(self.model.pos)
            else:
                self.player.toggle()
                self.model.pos = self._frame(self.player.pos)
                self.player.seek(self.model.pos)
            self._pace()
        self._times()
        self.timeline.update()

    def pause(self) -> None:
        if self.player and not self.player.paused:
            self.toggle()

    def step(self, k: int) -> None:
        self.stop_rev()
        f = 1 / self.model.fps
        self.pause()
        self.model.pos = max(0.0, min(self.model.duration - f, self.model.pos + k * f))
        if self.player:
            self.player.seek(self.model.pos)
        self.timeline.follow()
        self.timeline.update()
        self._times()

    def _frame(self, t: float) -> float:
        fps = self.model.fps
        return max(0.0, min(self.model.duration - 1 / fps, int(t * fps + 1e-6) / fps))

    def start_rev(self) -> None:
        """J: backwards at normal speed, without sound (the picture every 100 ms), as the web editor."""
        if self.rev_timer:
            return
        self.pause()
        last = [time.monotonic()]

        def tick():
            now = time.monotonic()
            t = self._frame(max(0.0, self.model.pos - (now - last[0])))
            last[0] = now
            self.model.pos = t
            if self.player:
                self.player.seek(t)
            self.timeline.follow()
            self.timeline.update()
            self._times()
            if t <= 0:
                self.stop_rev()

        self.rev_timer = QTimer(self)
        self.rev_timer.timeout.connect(tick)
        self.rev_timer.start(100)

    def stop_rev(self) -> None:
        if self.rev_timer:
            self.rev_timer.stop()
            self.rev_timer = None

    def _set_mode(self, mode: str) -> None:
        self.mode = mode
        self.modes.choose(mode)
        self.alpha_box.setVisible(mode == "overlay")
        if self.player:
            self.player.set_view(self.mode, self.alpha)
        self.timeline.setFocus()

    def _set_alpha(self, a: float) -> None:
        self.alpha = a
        if self.player:
            self.player.set_view(self.mode, self.alpha)

    # --- the right button ------------------------------------------------------------------------------

    def _menu(self, it, t: float, gpos) -> None:
        m, tl = self.model, self.timeline
        menu = QMenu(self)

        def add(label, key, fn, ok=True):
            a = menu.addAction(T(label) + (f"\t{key}" if key else ""))
            a.setEnabled(bool(ok))
            a.triggered.connect(lambda _c=False: (fn(), self._after()))

        if it is None or it.kind == "marker":
            if it is not None:
                add("Delete marker", "Supr", lambda: self._op("remove"))
                menu.addSeparator()
            add("Add marker", "M", lambda: (setattr(m, "pos", t), m.add_marker(t)))
        else:
            row = tl.sel_row()
            locked = tl.locked(row)
            r = m.sel_range()
            fps = m.fps
            inside = bool(r) and r[0] + 0.5 / fps < m.pos < r[1] - 0.5 / fps
            items = m.sel_list()
            if len(items) > 1:
                lk = any(tl.locked("picture" if q.kind == "segment" else "source") for q in items)
                add("Audio gain…", "G", self.gain_dialog, any(q.kind == "clip" for q in items) and not tl.locked("source"))
                menu.addSeparator()
                add("Delete (silence)", "Supr", lambda: self._op("remove"), not lk)
                add("Delete and close the gap", "Mayús+Supr", lambda: self._done(m.ripple_delete()), not lk)
            elif it.kind == "clip":
                G = m.group(it.obj)
                fi, fo = G["frags"][0].get("fade_in"), G["frags"][-1].get("fade_out")
                add("Split at the playhead", "Ctrl+K", lambda: self._op("split"), inside and not locked)
                menu.addSeparator()
                add("Remove fade in" if fi else "Fade in", "", lambda: self._op("fadetoggle", 0), not locked)
                add("Remove fade out" if fo else "Fade out", "", lambda: self._op("fadetoggle", 1), not locked)
                add("Remove fades", "", lambda: self._done(m.do(lambda: (m.set_fade("in", None), m.set_fade("out", None)))),
                    (fi is not None or fo is not None) and not locked)  # fmt: skip
                add("Audio gain…", "G", self.gain_dialog, not locked)
                menu.addSeparator()
                add("Delete (silence)", "Supr", lambda: self._op("remove"), not locked)
                add("Use the target audio here", "", lambda: self._op("cliptarget"), not locked)
                add("Zoom to the clip", "F", tl.zoom_to_selection)
                menu.addSeparator()
                add("Delete and close the gap", "Mayús+Supr", lambda: self._done(m.ripple_delete()), not locked)
            elif it.kind == "segment":
                add("Split at the playhead", "Ctrl+K", lambda: self._op("split"), inside and not locked)
                menu.addSeparator()
                add("Source picture one frame earlier", "Alt+←", lambda: self._op("slip", -1), not locked)
                add("Source picture one frame later", "Alt+→", lambda: self._op("slip", 1), not locked)
                add("Zoom to the segment", "F", tl.zoom_to_selection)
                menu.addSeparator()
                add("Delete and close the gap", "Mayús+Supr", lambda: self._done(m.ripple_delete()), not locked)
                add("Delete", "Supr", lambda: self._op("remove"), not locked)
            elif it.kind == "xfade":
                b = m.xfade_of(it)
                add("Length…", "", lambda: self._focus("xfade"), not locked)
                add("Hard cut (0 ms)", "Supr", lambda: self._op("xfset", 0), not locked and b and b["ms"] != 0)
                a = menu.addAction(f"{T('Automatic')} ({b['auto'] if b else ''} ms)")
                a.setEnabled(bool(not locked and b and b["user"]))
                a.triggered.connect(lambda _c=False: (self._op("xfauto"), self._after()))
            else:  # a range with nothing
                if it.track == "audio" and it.blank:
                    add("Use the target audio here", "", lambda: self._op("target"), not locked)
                    add("Put the source audio here", "", lambda: self._op("fill"), not locked)
                    menu.addSeparator()
                elif it.track == "audio":
                    add("Put the source audio here", "", lambda: self._op("fill"), not locked)
                    add("Leave in silence", "Supr", lambda: self._op("remove"), not locked)
                    add("Gain…", "G", lambda: self._focus("gain"), not locked)
                    menu.addSeparator()
                add("Close the gap", "Mayús+Supr", lambda: self._done(m.ripple_delete()), not locked)
                add("Zoom to the gap", "F", tl.zoom_to_selection)
        menu.exec(gpos)

    def _after(self) -> None:
        self._info()
        self.timeline.update()

    def _op(self, name: str, *args) -> None:
        if self.timeline.locked(self.timeline.sel_row()):
            self._message(T("The track is locked."))
            return
        self._done(self.model.op(name, *args))

    def _done(self, msg) -> None:
        self.timeline._done(msg)

    # --- the tools of the selection (under the pictures) ------------------------------------------------

    def _tools(self) -> None:
        """The controls of what is selected (edTools): groups of a label and its buttons that wrap onto the next
        line when they do not fit, and a hint in grey."""
        lay = self.tools_lay
        while lay.count():
            w = lay.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self.inputs = {}
        m, s = self.model, self.model.sel
        items = m.sel_list()
        cur = [None]

        def group(tip=""):  # (.ed-group: gap 4px)
            w = QWidget()
            if tip:
                w.setToolTip(T(tip))
            g = QHBoxLayout(w)
            g.setContentsMargins(0, 0, 0, 0)
            g.setSpacing(4)
            lay.addWidget(w)
            cur[0] = g
            return g

        def add(w):
            (cur[0] or group()).addWidget(w)

        def btn(text, fn, tip="", sel=False):
            b = QPushButton(text)
            b.setFocusPolicy(Qt.NoFocus)
            if tip:
                b.setToolTip(T(tip))
            if sel:
                b.setCheckable(True)
                b.setChecked(True)
            b.clicked.connect(lambda _c=False: (fn(), self._after()))
            add(b)
            return b

        def label(text):  # (.ed-label)
            lab = QLabel(text)
            lab.setProperty("muted", True)
            lab.setContentsMargins(0, 0, 4, 0)
            add(lab)

        def hint(text):  # (.ed-hint)
            lab = QLabel(T(text))
            lab.setProperty("muted", True)
            lay.addWidget(lab)
            cur[0] = None

        def number(key, value, width, lo, hi, on_set, empty=False):
            box = QLineEdit("" if value is None or value == "" else f"{value:g}")
            box.setFixedWidth(width)
            if empty:
                box.setPlaceholderText("auto")

            def commit():
                text = box.text().strip().replace(",", ".")
                if text == "" and empty:
                    on_set(None)
                    return
                try:
                    v = float(text)
                except ValueError:
                    return
                on_set(max(lo, min(hi, v)))

            box.editingFinished.connect(lambda: (commit(), self.timeline.setFocus(), self._after()))
            self.inputs[key] = box
            add(box)
            return box

        def gain_controls(text, value):  # (edGainControls)
            group()
            label(T(text))
            btn("−1 dB", lambda: self._op("gain", -1), "Ctrl+−")
            number("gain", value, 58, -20, 20, lambda v: self._op("gainset", v))
            label("dB")
            btn("+1 dB", lambda: self._op("gain", 1), "Ctrl++")
            btn("0 dB", lambda: self._op("gainset", 0), "Back to the original level")

        if len(items) > 1:
            clips = [q for q in items if q.kind == "clip"]
            if clips:
                gs = [float(m.group(q.obj)["frags"][0].get("gain_db") or 0) for q in clips]
                gain_controls("Gain of the selected clips", gs[0] if all(g == gs[0] for g in gs) else None)
            group()
            btn(T("Delete"), lambda: self._op("remove"), "Removes everything selected (Delete)")
            btn(T("Ripple delete"), lambda: self._done(m.ripple_delete()), "Removes everything selected and closes the gaps (Shift+Delete)")
            hint("Shift or Ctrl + click adds or takes out an item. Ctrl+Shift+A: select nothing.")
        elif s is not None and s.kind == "marker":
            group()
            label(f"{T('Clip marker' if s.clip else 'Marker')} {tc(m.marker_t(s), m.fps)}")
            box = QLineEdit(s.obj.get("text", ""))
            box.setPlaceholderText(T("Text of the marker"))
            box.setFixedWidth(220)

            def set_text():
                mk, text = s.obj, box.text()
                if text != mk.get("text", ""):
                    self._done(m.do(lambda: mk.__setitem__("text", text) if text else mk.pop("text", None)))
                self.timeline.setFocus()

            box.editingFinished.connect(set_text)
            self.inputs["marker"] = box
            add(box)
            for col in theme.MARKER_COLORS:
                sw = QPushButton()
                sw.setFixedSize(18, 18)
                sw.setFocusPolicy(Qt.NoFocus)
                chosen = (s.obj.get("color") or theme.MARKER_COLORS[0]) == col
                sw.setStyleSheet(f"QPushButton {{ background:{col}; border:2px solid {'#ffffff' if chosen else 'transparent'}; border-radius:9px; padding:0; min-height:14px; min-width:14px; }}")
                sw.setToolTip(T("Colour"))
                sw.clicked.connect(lambda _c=False, c=col: (self._done(m.do(lambda: s.obj.__setitem__("color", c))), self._tools()))
                add(sw)
            group()
            btn(T("Delete"), lambda: self._op("remove"), "Removes the marker (Delete)")
        elif s is None:
            hint("Click a segment, an audio clip or a gap to edit it; drag their edges to move them.")
        elif s.kind == "segment":
            group()
            label(T("Picture offset"))
            btn(f"−1 {T('fr')}", lambda: self._op("slip", -1), "The source picture one frame earlier (Alt+←)")
            btn(f"+1 {T('fr')}", lambda: self._op("slip", 1), "The source picture one frame later (Alt+→)")
            group()
            btn(T("Split"), lambda: self._op("split"), "Splits the segment at the playhead (Ctrl+K)")
            btn(T("Delete"), lambda: self._op("remove"), "Removes the segment: there, no source picture (Delete)")
        elif s.kind == "clip":
            i = m.group_index(s.obj)
            f = 1 / m.fps
            group()
            label(T("Audio offset"))
            for text, sec, tip in ((f"−1 {T('fr')}", -f, "Alt+←"), ("−10 ms", -0.01, ""), ("−1 ms", -0.001, ""),
                                   (f"−1 {T('smp')}", -1 / 48000, "One audio sample earlier (1/48000 s)"),
                                   (f"+1 {T('smp')}", 1 / 48000, "One audio sample later (1/48000 s)"), ("+1 ms", 0.001, ""),
                                   ("+10 ms", 0.01, ""), (f"+1 {T('fr')}", f, "Alt+→")):  # fmt: skip
                btn(text, lambda v=sec: self._op("shift", v), tip)
            gain_controls("Gain", m.d["audio_gain"][i])
            G = m.group(s.obj)
            fi, fo = G["frags"][0].get("fade_in"), G["frags"][-1].get("fade_out")
            group("Crossfade at the start and at the end of the clip, in ms; empty: the usual one")
            label(T("Fades"))
            label(T("in"))
            number("fade_in", fi, 62, 0, 5000, lambda v: self._done(m.op("fade", "in", v)), empty=True)
            label(T("out"))
            number("fade_out", fo, 62, 0, 5000, lambda v: self._done(m.op("fade", "out", v)), empty=True)
            label("ms")
            btn(T("Fade in"), lambda: self._op("fadetoggle", 0),
                "Removes the fade in" if fi else "A fade in of 500 ms (or drag the handle at the top left corner of the clip)", sel=bool(fi))  # fmt: skip
            btn(T("Fade out"), lambda: self._op("fadetoggle", 1),
                "Removes the fade out" if fo else "A fade out of 500 ms (or drag the handle at the top right corner of the clip)", sel=bool(fo))  # fmt: skip
            group()
            btn(T("Split"), lambda: self._op("split"), "Splits the clip at the playhead (Ctrl+K)")
            btn(T("Delete"), lambda: self._op("remove"), "Removes the clip: there, silence (Delete)")
            btn(T("Use the target audio"), lambda: self._op("cliptarget"), "Removes the clip: there, the target audio plays")
            group()  # (.ed-match: gap 8px)
            cur[0].setSpacing(8)
            self._match_controls(add, btn)
        elif s.kind == "xfade":
            b = m.xfade_of(s)
            if b:
                group("Length of the crossfade at this cut, in ms (it starts at the cut)")
                label(T("Crossfade"))
                number("xfade", b["ms"], 62, 0, b["max"], lambda v: self._op("xfset", v))
                label("ms")
                group()
                btn(T("Hard cut"), lambda: self._op("xfset", 0), "No crossfade at this cut (Delete)")
                btn(f"{T('Automatic')} ({b['auto']} ms)", lambda: self._op("xfauto"), "Back to the usual crossfade")
                hint("Drag the box to change its length.")
        elif s.kind == "gap" and s.track == "audio" and s.blank:
            group()
            btn(T("Use the target audio"), lambda: self._op("target"), "The target audio plays in this range again")
            btn(T("Use the source audio"), lambda: self._op("fill"), "Fills this range with the source audio, at the offset of the nearest clip")
            hint("Silence: nothing plays here.")
        elif s.kind == "gap" and s.track == "audio":
            gain_controls("Level over the automatic one", m.gap_gain(s))
            group()
            btn(T("Use the source audio"), lambda: self._op("fill"), "Fills this range with the source audio, at the offset of the nearest clip")
            btn(T("Silence"), lambda: self._op("remove"), "Leaves this range silent: no target audio (Delete)")
        else:
            hint("No source picture in this range.")
        self.tools_box.updateGeometry()

    # --- the waveform check of an audio clip (editing.audio_match), as the web editor -----------------------

    def _measure(self) -> None:
        """A moment after a clip is selected: how well its offset matches the waveform (in the background)."""
        m, s = self.model, self.model.sel
        if not s or s.kind != "clip" or len(m.sel_list()) > 1 or not m.group(s.obj):
            return
        G = m.group(s.obj)
        g = (G["frags"][0]["start"], G["frags"][-1]["end"], G["frags"][0]["A"])
        if self.match and self.match["obj"] is s.obj and self.match["g"] == g:
            return
        self.match = want = {"obj": s.obj, "g": g, "pending": True, "res": None}
        self._tools()

        def run():
            try:
                from ..launcher.editing import audio_match

                res = audio_match(self.analysis, self.source, self.target, g[0], g[1], g[2])
            except Exception:  # noqa: BLE001 (shown as not measured)
                res = {"ok": False}
            want["res"], want["pending"] = res, False
            self._match_ready.emit()

        threading.Thread(target=run, daemon=True).start()

    def _match_controls(self, add, btn) -> None:
        mt, s = self.match, self.model.sel
        if not mt or not s or mt["obj"] is not s.obj:
            return
        res = mt["res"] or {}
        if mt["pending"]:
            text = T("Measuring the waveform…")
        elif not res.get("ok"):
            text = T("Too short to measure the waveform" if res.get("error") == "short" else "The waveform cannot be measured (analyse again to keep the audio)")
        elif res.get("deviation") is None:
            text = T("The waveform does not match clearly here ({0} of {1} windows above the noise)", res.get("windows"), res.get("measured"))
        else:
            dv = res["deviation"] * 1000
            text = T("Waveform: deviation {0} ms · reliability {1} · {2} of {3} windows", f"{dv:+.1f}", f"{res['reliability']:.1f}",
                     res["windows"], res["measured"])  # fmt: skip
            if res["high"] - res["low"] > 0.02:
                text += " · " + T("varies from {0} to {1} ms inside the clip", f"{res['low'] * 1000:+.0f}", f"{res['high'] * 1000:+.0f}")
        add(QLabel(text))
        if res.get("ok") and res.get("deviation") is not None and abs(res["deviation"] * 1000) >= 0.5:
            dv = res["deviation"]
            btn(T("Adjust ({0} ms)", f"{dv * 1000:+.1f}"), lambda: self._done(self.model.fit(mt["g"][2], dv)),
                "Applies the offset that matches the waveform best over the whole clip")  # fmt: skip

    def _focus(self, key: str) -> None:
        box = self.inputs.get(key)
        if box:
            box.setFocus()
            box.selectAll()

    # --- Audio gain window -------------------------------------------------------------------------------

    def gain_dialog(self) -> None:
        """The Audio gain window (as in Premiere) for the selected source clips."""
        from ..launcher.qtapp import GainDialog

        m, tl = self.model, self.timeline
        if tl.locked("source"):
            self._message(T("The track is locked."))
            return
        clips = [q for q in m.sel_list() if q.kind == "clip"]
        if not clips:
            if m.sel and m.sel.kind == "gap" and m.sel.track == "audio" and not m.sel.blank:
                self._focus("gain")
            return
        firsts = [q.obj for q in clips]
        groups = [m.group(f) for f in firsts]
        gains = [float(G["frags"][0].get("gain_db") or 0) for G in groups]
        w = tl.waves["source"]
        k = self.data.get("audio_speed", 1.0) / (w.speed or self.data.get("audio_speed", 1.0)) if w.mm is not None else 1.0
        ranges, owner = [], []
        for i, G in enumerate(groups):
            for x in G["frags"]:
                ranges.append([(x["start"] - x["A"]) * k, (x["end"] - x["A"]) * k])
                owner.append(i)
        text = {"title": T("Audio gain"), "set": T("Set gain to:"), "adjust": T("Adjust gain by:"),
                "max": T("Normalize max peak to:"), "all": T("Normalize all peaks to:"), "peak": T("Peak amplitude:"),
                "calc": T("Calculating…"), "ok": T("OK"), "cancel": T("Cancel"), "silence": T("silence"),
                "nopeak": T("could not be measured"), "comma": i18n.language() == "es"}  # fmt: skip

        def done(r):
            if r.get("cancel") or not r.get("gains"):
                return
            if not all(m.valid(q) for q in clips):
                self._message(T("The clips changed meanwhile: nothing was done."))
                return
            self._done(m.set_gains(firsts, r["gains"]))
            if r.get("clamped"):
                self._message(T("Some clips needed more than ±20 dB: they were left at the limit."))

        dlg = GainDialog(self, {"id": 1, "gains": gains, "ranges": ranges, "owner": owner, "source": self.source,
                                "target": self.target, "text": text}, done)  # fmt: skip
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.exec()
        self._after()

    # --- saving ------------------------------------------------------------------------------------------

    def save(self) -> bool:
        from ..launcher.editing import save_edits

        if not self.model.dirty:
            return True
        from . import jobs

        if jobs.running():
            self._message(T("The analysis cannot be saved now."))
            return False
        try:
            r = save_edits(self.data["raw"]["path"], **self.model.save_payload(), source=self.source)
        except (OSError, ValueError, KeyError) as e:
            self._message(T("Cannot read: {0}", e))
            return False
        self.model.saved = self.model.snapshot()
        self.analysis = json.loads(Path(self.data["raw"]["path"]).read_text(encoding="utf-8"))
        self._buttons()
        self._message(T("Saved in the analysis. The analysis as it was made is kept in {0}", r["original"]) if r.get("original")
                      else T("Saved in the analysis."))  # fmt: skip
        self.saved.emit()
        return True

    # --- keys ----------------------------------------------------------------------------------------------

    def _buttons(self) -> None:
        """(edButtons) Save only with changes, undo / redo only when there is something to undo / redo."""
        m = self.model
        self.save_btn.setEnabled(m.dirty)
        self.undo_btn.setEnabled(bool(m.undo_stack))
        self.redo_btn.setEnabled(bool(m.redo_stack))
        self.dirty_label.setVisible(m.dirty)

    def _key_edit(self, what: str) -> None:
        (self.model.undo if what == "undo" else self.model.redo)()
        self._done(None)

    def keyPressEvent(self, e) -> None:
        k, shift = e.key(), bool(e.modifiers() & Qt.ShiftModifier)
        ctrl = bool(e.modifiers() & Qt.ControlModifier)
        if k == Qt.Key_Escape:  # as the web editor: Esc goes back
            self.go_back()
        elif ctrl and k == Qt.Key_S:
            self.save()
        elif not ctrl and k == Qt.Key_G:
            self.gain_dialog()
        elif k == Qt.Key_Space and ctrl and shift:
            io = self.timeline.in_out()
            if not io:
                self._message(T("Set an in point (I) and an out point (O) first."))
            elif self.player:
                self.stop_rev()
                self.loop = True
                self.player.play_from(io[0])
                self._pace()
        elif k == Qt.Key_Space:
            self.toggle()
        elif k == Qt.Key_End:
            self._seek(self._frame(self.model.duration - 1 / self.model.fps))
        elif k == Qt.Key_L:
            self.stop_rev()
            if self.player and self.player.paused:
                self.player.play_from(self.model.pos)
        elif k == Qt.Key_K:
            self.stop_rev()
            self.pause()
        elif k == Qt.Key_J:
            self.start_rev()
        elif k == Qt.Key_Left:
            self._seek(self._frame(self.model.pos - 1)) if shift else self.step(-1)
        elif k == Qt.Key_Right:
            self._seek(self._frame(self.model.pos + 1)) if shift else self.step(1)
        elif k == Qt.Key_Home:
            self._seek(0.0)
        else:
            super().keyPressEvent(e)

    def confirm_leave(self) -> bool:
        """Leaving the editor: with changes not saved, Save / Discard / Cancel. True when it can go."""
        if not self.model.dirty:
            return True
        box = QMessageBox(self)
        box.setWindowTitle(T("Editor"))
        box.setText(T("You have changes that are not saved."))
        box.setInformativeText(T("Save the changes before closing?"))
        save = box.addButton(T("Save"), QMessageBox.AcceptRole)
        box.addButton(T("Discard"), QMessageBox.DestructiveRole)
        cancel = box.addButton(T("Cancel"), QMessageBox.RejectRole)
        box.setDefaultButton(save)
        box.exec()
        return not (box.clickedButton() is cancel or (box.clickedButton() is save and not self.save()))

    def stop(self) -> None:
        """The player and the timers stop (before the screen goes away)."""
        self.stop_rev()
        self.timer.stop()
        if self.player:
            self.player.stop()
        from ..video import stills

        stills.close_all()  # (the decoders of the pictures: the graphics card's memory is given back)

    def go_back(self) -> None:
        if self.confirm_leave():
            self.stop()
            self.back.emit()


class EditorWindow(QMainWindow):
    """The editor on its own (python -m shotsync.ui.editor, for testing): the screen in a window."""

    def __init__(self, data: dict, keep_pitch: bool = True, silent_gaps: bool = False):
        super().__init__()
        self.screen_ = EditorScreen(data, keep_pitch, silent_gaps)
        self.saved = self.screen_.saved
        self.setCentralWidget(self.screen_)
        self.setWindowTitle(f"{T('Editor')} · {self.screen_.target.replace(chr(92), '/').split('/')[-1]}")
        self.left = False
        self.screen_.back.connect(lambda: (setattr(self, "left", True), self.close()))
        area = self.screen().availableGeometry()  # inside the free part of the screen (a taskbar on top too)
        self.resize(min(1400, area.width() - 40), min(900, area.height() - 40))
        self.move(area.center() - self.rect().center())

    def closeEvent(self, e) -> None:
        if not self.left and not self.screen_.confirm_leave():
            e.ignore()
            return
        self.screen_.stop()
        super().closeEvent(e)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m shotsync.ui.editor")
    ap.add_argument("--target", required=True)
    ap.add_argument("--source", default="")
    ap.add_argument("--analysis", default="")
    ap.add_argument("--lang", default="es")
    a = ap.parse_args(argv)
    from .. import applog

    applog.start()
    i18n.set_language(a.lang)
    from ..launcher.backend import analysis_model

    data = analysis_model(a.analysis, a.target, a.source)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    theme.apply(app)
    from .analysis import pyav_ready

    if not pyav_ready():
        return 1
    if not data.get("ok"):
        print("There is no analysis for these videos yet.", file=sys.stderr)
        return 1
    w = EditorWindow(data)
    w.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
