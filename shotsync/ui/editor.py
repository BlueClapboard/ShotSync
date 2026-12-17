"""The editor window in Qt (phase 2 of the migration): the player of both pictures and the timeline of a saved
analysis in one window. So far: look (zoom, scroll), move the playhead and play (Space, J/K/L, arrows, a
double click on the tracks); editing comes in the next steps.

    python -m shotsync.ui.editor --target <video> [--source <video>] [--analysis <file>] [--lang es]
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,  # fmt: skip
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from . import i18n, theme
from .editmodel import EditModel
from .i18n import T
from .timeline import LABEL, Timeline, ZoomBar, tc

MODES = (("side", "Side by side"), ("pip", "PIP"), ("wipe", "Wipe"), ("overlay", "Overlaid"), ("diff", "Difference"))


class Viewer(QWidget):
    """Where the player sits: it fills the space it is given."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.player = None
        self.setStyleSheet("background:#0e0f12;")
        self.setMinimumHeight(200)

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
        self.loop = False  # playing from in to out again and again (Ctrl+Shift+Space)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(self._top_bar())
        self.viewer = Viewer()
        lay.addWidget(self.viewer, 1)
        lay.addLayout(self._transport())
        self.tools_lay = QHBoxLayout()
        self.tools_lay.setContentsMargins(12, 0, 12, 6)
        self.tools_lay.setSpacing(6)
        tools = QWidget()
        tools.setLayout(self.tools_lay)
        # in a strip that scrolls sideways: a long row (an audio clip has many buttons) never widens the window
        strip = QScrollArea()
        strip.setWidget(tools)
        strip.setWidgetResizable(True)
        strip.setFrameShape(QFrame.NoFrame)
        strip.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        strip.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        strip.setFixedHeight(50)
        strip.setFocusPolicy(Qt.NoFocus)
        strip.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        lay.addWidget(strip)
        self.inputs = {}
        self.match = None  # the waveform check of the selected clip
        self._measure_timer = QTimer(self)
        self._measure_timer.setSingleShot(True)
        self._measure_timer.setInterval(300)
        self._measure_timer.timeout.connect(self._measure)
        self._match_ready.connect(self._tools, Qt.QueuedConnection)
        self.timeline = Timeline(self.model, self.source, self.target, data.get("audio_speed", 1.0))
        lay.addWidget(self.timeline)
        lay.addWidget(ZoomBar(self.timeline))
        self.timeline.seek.connect(self._seek)
        self.timeline.play_at.connect(self._play_at)
        self.timeline.tracks_changed.connect(self._tracks)
        self.timeline.edited.connect(self._edited)
        self.timeline.message.connect(self._message)
        self.timeline.selection_changed.connect(self._info)
        self.timeline.tool_changed.connect(lambda _t: self._info())
        self.timeline.context.connect(self._menu)
        self.timeline.marker_edit.connect(lambda: (self._tools(), self._focus("marker")))
        self.rebuild = QTimer(self)  # the player plays the changes, a moment after the last one
        self.rebuild.setSingleShot(True)
        self.rebuild.setInterval(300)
        self.rebuild.timeout.connect(self._replay)
        self.msg_timer = QTimer(self)
        self.msg_timer.setSingleShot(True)
        self.msg_timer.timeout.connect(lambda: self.msg.setText(""))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._advance)
        self._new_player(0.0)
        self._times()
        self.timeline.setFocus()

    # --- layout --------------------------------------------------------------------------------------------

    def _top_bar(self):
        bar = QHBoxLayout()
        bar.setContentsMargins(12, 8, 12, 8)
        back = QPushButton(T("← Back"))
        back.setFocusPolicy(Qt.NoFocus)
        back.setToolTip("Esc")
        back.clicked.connect(self.go_back)
        bar.addWidget(back)
        bar.addSpacing(8)
        title = QLabel(T("Editor"))
        title.setProperty("heading", True)
        bar.addWidget(title)
        name = QLabel(self.target.replace("\\", "/").split("/")[-1])
        name.setProperty("muted", True)
        bar.addWidget(name)
        self.dirty_label = QLabel(T("• Unsaved changes"))
        self.dirty_label.setStyleSheet(f"color:{theme.WARN};")
        self.dirty_label.hide()
        bar.addWidget(self.dirty_label)
        bar.addStretch(1)
        for label, fn in (("↶", lambda: self._key_edit("undo")), ("↷", lambda: self._key_edit("redo"))):
            b = QPushButton(label)
            b.setFocusPolicy(Qt.NoFocus)
            b.setFixedWidth(36)
            b.setToolTip(T("Undo") + " (Ctrl+Z)" if label == "↶" else T("Redo") + " (Ctrl+Y)")
            b.clicked.connect(fn)
            bar.addWidget(b)
        self.save_btn = QPushButton(T("Save"))
        self.save_btn.setProperty("primary", True)
        self.save_btn.setFocusPolicy(Qt.NoFocus)
        self.save_btn.setToolTip("Ctrl+S")
        self.save_btn.clicked.connect(self.save)
        bar.addWidget(self.save_btn)
        bar.addSpacing(16)
        self.mode_group = QButtonGroup(self)
        for key, label in MODES:
            b = QPushButton(T(label))
            b.setCheckable(True)
            b.setChecked(key == self.mode)
            b.clicked.connect(lambda _c=False, k=key: self._set_mode(k))
            self.mode_group.addButton(b)
            bar.addWidget(b)
        self.alpha_slider = QSlider(Qt.Horizontal)
        self.alpha_slider.setRange(0, 100)
        self.alpha_slider.setValue(int(self.alpha * 100))
        self.alpha_slider.setFixedWidth(120)
        self.alpha_slider.valueChanged.connect(lambda v: self._set_alpha(v / 100))
        self.alpha_slider.setVisible(False)
        bar.addWidget(self.alpha_slider)
        return bar

    def _transport(self):
        bar = QHBoxLayout()
        bar.setContentsMargins(12, 6, 12, 6)
        self.tc = QLabel()
        self.tc.setStyleSheet(f"color:{theme.EDITOR['playhead']}; font-size:16px; font-weight:600;")
        self.tc.setFixedWidth(LABEL - 12)
        bar.addWidget(self.tc)
        self.play_btn = QPushButton("▶")
        self.play_btn.setFixedWidth(44)
        self.play_btn.setFocusPolicy(Qt.NoFocus)
        self.play_btn.clicked.connect(self.toggle)
        bar.addWidget(self.play_btn)
        self.total = QLabel()
        self.total.setProperty("muted", True)
        bar.addWidget(self.total)
        self.info = QLabel()
        self.info.setStyleSheet("padding-left:16px;")
        self.info.setMinimumWidth(40)  # a long text is cut, it never widens the window
        self.info.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        bar.addWidget(self.info, 1)
        self.msg = QLabel()
        self.msg.setStyleSheet(f"color:{theme.WARN};")
        bar.addWidget(self.msg)
        return bar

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
            self.timeline.update()
            self._times()
        self.play_btn.setText("❚❚" if not p.paused else "▶")
        self._pace()

    def _edited(self) -> None:
        self.dirty_label.setVisible(self.model.dirty)
        self._info()
        self.rebuild.start()

    def _replay(self) -> None:
        """A new player with the edits, at the same point (playing if it was)."""
        p = self.player
        playing = bool(p and not p.paused)
        t = p.pos if playing else self.model.pos
        self._new_player(t, playing)

    def _message(self, text: str) -> None:
        self.msg.setText(text)
        self.msg_timer.start(4000)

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
            text = f"{T('Segment')} {i + 1} · {tc(a, fps)} – {tc(b, fps)} · {T('offset')} {off:+.3f} s"
        elif s.kind == "clip":
            i = m.group_index(s.obj)
            a, b, _k, A = m.d["audio"][i]
            gain = m.d["audio_gain"][i]
            text = f"{T('Audio clip')} · {tc(a, fps)} – {tc(b, fps)} · {T('offset')} {A * 1000:.2f} ms" + (f" · {T('gain')} {gain:+g} dB" if gain else "")
        elif s.kind == "gap":
            what = ("Silence here" if s.blank else "Target audio here") if s.track == "audio" else "No synced picture here"
            text = f"{T(what)} · {tc(s.a, fps)} – {tc(s.b, fps)} · {s.b - s.a:.2f} s"
        elif s.kind == "xfade":
            b = m.xfade_of(s)
            text = f"{T('Crossfade')} · {tc(b['t0'], fps)} · {b['ms']:g} ms" if b else ""
        elif s.kind == "marker":
            text = f"{T('Clip marker' if s.clip else 'Marker')} · {tc(m.marker_t(s), fps)}" + (f" · {s.obj['text']}" if s.obj.get("text") else "")
        else:
            text = ""
        self.info.setText(text)
        self._measure_timer.start()
        self._tools()

    def _times(self) -> None:
        self.tc.setText(tc(self.model.pos, self.model.fps))
        self.total.setText(f"/ {tc(self.model.duration, self.model.fps)}")

    def _seek(self, t: float) -> None:
        self.stop_rev()
        self.model.pos = t
        if self.player:
            self.player.seek(t)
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
        self.alpha_slider.setVisible(mode == "overlay")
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
        """The controls of what is selected, as the web editor's bar under the pictures."""
        lay = self.tools_lay
        while lay.count():
            w = lay.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self.inputs = {}
        m, s = self.model, self.model.sel
        items = m.sel_list()

        def btn(label, fn, tip=""):
            b = QPushButton(T(label))
            b.setFocusPolicy(Qt.NoFocus)
            if tip:
                b.setToolTip(T(tip))
            b.clicked.connect(lambda _c=False: (fn(), self._after()))
            lay.addWidget(b)
            return b

        def label(text):
            lab = QLabel(T(text))
            lab.setProperty("muted", True)
            lay.addWidget(lab)

        def number(key, value, lo, hi, step, on_set, empty=False):
            box = QLineEdit("" if value is None else f"{value:g}")
            box.setFixedWidth(70)
            if empty:
                box.setPlaceholderText("auto")
            box.setValidator(None)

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
            lay.addWidget(box)
            return box

        def gain_controls(text, value):
            label(text)
            btn("−1 dB", lambda: self._op("gain", -1))
            number("gain", value, -20, 20, 0.5, lambda v: self._op("gainset", v))
            label("dB")
            btn("+1 dB", lambda: self._op("gain", 1))
            btn("0 dB", lambda: self._op("gainset", 0), "Back to the original level")

        if len(items) > 1:
            clips = [q for q in items if q.kind == "clip"]
            if clips:
                gs = [float(m.group(q.obj)["frags"][0].get("gain_db") or 0) for q in clips]
                gain_controls("Gain of the selected clips", gs[0] if all(g == gs[0] for g in gs) else None)
                btn("Audio gain…", self.gain_dialog)
            btn("Delete", lambda: self._op("remove"), "Removes everything selected (Delete)")
            btn("Ripple delete", lambda: self._done(m.ripple_delete()), "Removes everything selected and closes the gaps (Shift+Delete)")
        elif s is None:
            pass
        elif s.kind == "clip":
            i = m.group_index(s.obj)
            f = 1 / m.fps
            label("Audio offset")
            for text, sec, tip in ((f"−1 {T('fr')}", -f, "Alt+←"), ("−10 ms", -0.01, ""), ("−1 ms", -0.001, ""),
                                   (f"−1 {T('smp')}", -1 / 48000, "One audio sample earlier (1/48000 s)"),
                                   (f"+1 {T('smp')}", 1 / 48000, "One audio sample later (1/48000 s)"), ("+1 ms", 0.001, ""),
                                   ("+10 ms", 0.01, ""), (f"+1 {T('fr')}", f, "Alt+→")):  # fmt: skip
                btn(text, lambda v=sec: self._op("shift", v), tip)
            gain_controls("Gain", m.d["audio_gain"][i])
            btn("Audio gain…", self.gain_dialog)
            G = m.group(s.obj)
            fi, fo = G["frags"][0].get("fade_in"), G["frags"][-1].get("fade_out")
            label("Fades")
            label("in")
            number("fade_in", fi, 0, 5000, 10, lambda v: self._done(m.op("fade", "in", v)), empty=True)
            label("out")
            number("fade_out", fo, 0, 5000, 10, lambda v: self._done(m.op("fade", "out", v)), empty=True)
            label("ms")
            btn("Split", lambda: self._op("split"), "Splits the clip at the playhead (Ctrl+K)")
            btn("Delete", lambda: self._op("remove"), "Removes the clip: there, silence (Delete)")
            btn("Use the target audio", lambda: self._op("cliptarget"), "Removes the clip: there, the target audio plays")
            self._match_controls(lay, btn)
        elif s.kind == "segment":
            label("Source picture")
            btn("−1 fr.", lambda: self._op("slip", -1), "Alt+←")
            btn("+1 fr.", lambda: self._op("slip", 1), "Alt+→")
            btn("Split", lambda: self._op("split"), "Splits the segment at the playhead (Ctrl+K)")
            btn("Delete", lambda: self._op("remove"))
        elif s.kind == "xfade":
            b = m.xfade_of(s)
            if b:
                label("Crossfade")
                number("xfade", b["ms"], 0, b["max"], 10, lambda v: self._op("xfset", v))
                label("ms")
                btn("Hard cut", lambda: self._op("xfset", 0), "No crossfade at this cut (Delete)")
                btn(f"{T('Automatic')} ({b['auto']} ms)", lambda: self._op("xfauto"), "Back to the usual crossfade")
        elif s.kind == "gap" and s.track == "audio" and s.blank:
            btn("Use the target audio", lambda: self._op("target"), "The target audio plays in this range again")
            btn("Use the source audio", lambda: self._op("fill"), "Fills this range with the source audio, at the offset of the nearest clip")
        elif s.kind == "gap" and s.track == "audio":
            gain_controls("Level over the automatic one", m.gap_gain(s))
            btn("Use the source audio", lambda: self._op("fill"), "Fills this range with the source audio, at the offset of the nearest clip")
            btn("Silence", lambda: self._op("remove"), "Leaves this range silent: no target audio (Delete)")
        elif s.kind == "marker":
            label("Clip marker" if s.clip else "Marker")
            box = QLineEdit(s.obj.get("text", ""))
            box.setPlaceholderText(T("Text of the marker"))
            box.setFixedWidth(260)

            def set_text():
                mk, text = s.obj, box.text()
                if text != mk.get("text", ""):
                    self._done(m.do(lambda: mk.__setitem__("text", text) if text else mk.pop("text", None)))
                self.timeline.setFocus()

            box.editingFinished.connect(set_text)
            self.inputs["marker"] = box
            lay.addWidget(box)
            for col in theme.MARKER_COLORS:
                sw = QPushButton()
                sw.setFixedSize(22, 22)
                sw.setFocusPolicy(Qt.NoFocus)
                chosen = (s.obj.get("color") or theme.MARKER_COLORS[0]) == col
                sw.setStyleSheet(f"background:{col}; border:{'2px solid #ffffff' if chosen else '1px solid #333'}; border-radius:4px; padding:0;")
                sw.setToolTip(T("Colour"))
                sw.clicked.connect(lambda _c=False, c=col: (self._done(m.do(lambda: s.obj.__setitem__("color", c))), self._tools()))
                lay.addWidget(sw)
            btn("Delete", lambda: self._op("remove"), "Removes the marker (Delete)")
        lay.addStretch(1)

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

    def _match_controls(self, lay, btn) -> None:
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
        lab = QLabel(text)
        lab.setProperty("muted", True)
        lay.addWidget(lab)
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
        self.dirty_label.hide()
        self._message(T("Saved in the analysis. The analysis as it was made is kept in {0}", r["original"]) if r.get("original")
                      else T("Saved in the analysis."))  # fmt: skip
        self.saved.emit()
        return True

    # --- keys ----------------------------------------------------------------------------------------------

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
    i18n.set_language(a.lang)
    from ..launcher.backend import analysis_model

    data = analysis_model(a.analysis, a.target, a.source)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    theme.apply(app)
    if not data.get("ok"):
        print("There is no analysis for these videos yet.", file=sys.stderr)
        return 1
    w = EditorWindow(data)
    w.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
