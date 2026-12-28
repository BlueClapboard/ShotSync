"""The editor as a screen of the program window (EditorScreen): the two pictures compared, the timeline with its tracks and tools, the times, the level meters; it plays, edits and saves the edits in the analysis."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,  # fmt: skip
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .. import prefs, theme
from ..editmodel import EditModel
from ..i18n import T
from ..timeline import Timeline
from ..widgets import FlowLayout, Toast
from .forced import EditorForced
from .layout import EditorLayout
from .levels import EditorLevels
from .playing import EditorPlayback
from .tools import EditorTools
from .widgets import MODES, TOOLS_STYLE, Viewer


class EditorScreen(EditorLayout, EditorPlayback, EditorTools, EditorLevels, EditorForced, QWidget):
    """The editor as a screen of the program window: the analysis view shows it in place of itself and comes
    back with "← Back" or Esc."""

    saved = Signal()  # the edits were written in the analysis
    back = Signal()  # "← Back" / Esc, once the changes not saved were saved or discarded
    pitch_changed = Signal(bool)  # the pitch changed in its list: the main window keeps the choice
    _match_ready = Signal()
    _levels_ready = Signal()  # (from the background: more levels of the reference audio known)
    _forced_ready = Signal(object)  # (from the background: the lines of the forced subtitles read)

    def __init__(self, data: dict, keep_pitch: bool = True, silent_gaps: bool = False, eq_auto: bool = True,
                 polarity_option: str = "auto"):  # fmt: skip
        super().__init__()
        self.setObjectName("page")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.data, self.keep_pitch, self.silent_gaps, self.eq_auto = data, keep_pitch, silent_gaps, eq_auto
        self.polarity_option = polarity_option  # (the polarity of the source audio: audio/polarity)
        self.eq_learnt = None  # the spectrum learnt in EQ Match (Learn from the selection)
        self.eq_preview = {}  # (a, b) -> the equalization the EQ Match window lets hear before Apply
        self.eq_dialog = None
        self.analysis = json.loads(Path(data["raw"]["path"]).read_text(encoding="utf-8"))
        self.model = EditModel(data["raw"], data["fps"], data["duration"])
        self.source, self.reference = data["source_path"], data["reference_path"]
        self.mode, self.alpha = self._saved_view()
        self.rev_timer = None  # J: backwards, the picture every 100 ms
        self.src_state = None  # (source time, inside a segment) of the frame shown
        self.loop = False  # playing from in to out again and again (Ctrl+Shift+Space)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 16)
        lay.setSpacing(10)
        lay.addLayout(self._top_bar())
        lay.addLayout(self._view_bar())
        stage = QFrame()
        stage.setObjectName("stage")
        stage.setStyleSheet(f"QFrame#stage {{ background:#0c0e12; border:1px solid {theme.BORDER}; border-radius:8px; }}")
        stage.setMinimumHeight(160)
        sl = QVBoxLayout(stage)
        sl.setContentsMargins(1, 1, 1, 1)
        self.viewer = Viewer()
        sl.addWidget(self.viewer)
        from .review import ReviewPanel

        self.review = ReviewPanel(self)  # ("To review": at the right of the pictures, shown with its button)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(stage, 1)
        row.addWidget(self.review)
        lay.addLayout(row, 1)
        self.stage = stage
        self.note = QLabel()
        self.note.setStyleSheet("color:#e0b85a; font-size:12px;")
        self.note.setMinimumHeight(16)
        lay.addWidget(self.note)
        bar = QHBoxLayout()
        bar.setSpacing(14)
        self.tools_box = QWidget()
        self.tools_box.setObjectName("tools")
        self.tools_box.setStyleSheet(TOOLS_STYLE)
        self.tools_lay = FlowLayout(self.tools_box, 14, 6)
        pol = QSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        pol.setHeightForWidth(True)
        self.tools_box.setSizePolicy(pol)
        bar.addWidget(self._shortcuts_button(), 0, Qt.AlignVCenter)
        bar.addWidget(self.review.button, 0, Qt.AlignVCenter)
        bar.addWidget(self.tools_box, 1)
        bar.addWidget(self.sync_box, 0, Qt.AlignVCenter)
        bar.addWidget(self.pitch_box, 0, Qt.AlignVCenter)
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
        self.timeline = Timeline(self.model, self.source, self.reference, data.get("audio_speed", 1.0))
        from ...audio.polarity import effective

        self.timeline.waves["source"].set_sign(effective(self.polarity_option, self.analysis.get("source_polarity")))
        from ...audio.extraction import trim_of

        self.timeline.source_trim = trim_of(self.analysis.get("loudness"))  # (it clips: drawn lowered, as it plays)
        import math

        # (the reference audio where it fills a range: drawn at the level it plays at, as the player)
        from ...playback.graphs import _reference_base

        self.timeline.reference_gain_db = 20 * math.log10(max(_reference_base(self.analysis), 1e-6))
        self.timeline.gap_level = self.level_db
        # (the whole reference audio: played and drawn as loud as the source audio)
        self.a2_gain_db = self.reference_track_gain_db()
        self.timeline.reference_track_gain_db = self.a2_gain_db
        self.timeline.eq_auto_active = bool(self.eq_auto and self.analysis.get("eq"))
        from .widgets import SplitHandle

        bottom = QVBoxLayout()  # (the handle in the gap above the timeline, not one more gap)
        bottom.setSpacing(0)
        panel = self._timeline_panel()
        bottom.addWidget(SplitHandle(self.timeline_area, self.stage))  # (the room of the timeline against the pictures)
        bottom.addWidget(panel)
        lay.addLayout(bottom)
        self.toast = Toast(self)
        self.timeline.seek.connect(self._seek)
        self.timeline.scrub.connect(self._scrub)
        self.timeline.play_at.connect(self._play_at)
        self.timeline.tracks_changed.connect(self._tracks)
        self.timeline.edited.connect(self._edited)
        self.drag_timer = QTimer(self)  # (while a clip is dragged: the source picture at most ~25 times a second)
        self.drag_timer.setSingleShot(True)
        self.drag_timer.setInterval(40)
        self.drag_timer.timeout.connect(self._drag_picture)
        self.timeline.drag_moved.connect(lambda: self.drag_timer.isActive() or self.drag_timer.start())
        self.timeline.message.connect(self._message)
        self.timeline.selection_changed.connect(self._info)
        self.timeline.tool_changed.connect(lambda _t: (self._info(), self._tool_state()))
        self.timeline.context.connect(self._menu)
        self._sync_box()  # (Original / Waveform, as the analysis left it)
        self._forced_setup()  # (S1, the forced subtitles: its lines read if the analysis has the track)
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
        self._levels_setup()
        self._new_player(0.0)
        self._times()
        self._info()  # (the hint of the toolbar, the buttons)
        self.timeline.setFocus()

    # --- layout --------------------------------------------------------------------------------------------







    # --- the player ----------------------------------------------------------------------------------------

    def _message(self, text: str) -> None:
        self.toast.show_text(text, 4000)
        self._tool_state()  # (S: snap on / off comes as a message)















    # --- the right button ------------------------------------------------------------------------------





    # --- the tools of the selection (under the pictures) ------------------------------------------------


    # --- the waveform check of an audio clip (editing.audio_match) ---------------------------------------




    # --- Audio gain window -------------------------------------------------------------------------------


    # --- saving ------------------------------------------------------------------------------------------

    @staticmethod
    def _saved_view() -> tuple:
        """How the pictures were shown the last time (picture in picture the first time), and the opacity of
        Overlaid."""
        st = prefs.settings()
        mode = str(st.value("editor/mode", "pip"))
        try:
            alpha = min(1.0, max(0.0, float(st.value("editor/alpha", 0.5))))
        except (TypeError, ValueError):
            alpha = 0.5
        return (mode if mode in dict(MODES) else "pip"), alpha

    def save(self) -> bool:
        from ..editing import save_edits

        if not self.model.dirty:
            return True
        from .. import jobs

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
        """Save only with changes, undo / redo only when there is something to undo / redo."""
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
        if k == Qt.Key_Escape:  # Esc goes back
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
        if self.eq_dialog is not None:  # (the EQ Match window goes with the editor)
            self.eq_dialog.close()
        if self.player:
            self.player.shutdown()
        from ...video import stills

        stills.close_all()  # (the decoders of the pictures: the graphics card's memory is given back)

    def go_back(self) -> None:
        if self.confirm_leave():
            self.stop()
            self.back.emit()
