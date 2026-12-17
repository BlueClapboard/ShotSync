"""The editor window in Qt (phase 2 of the migration): the player of both pictures and the timeline of a saved
analysis in one window. So far: look (zoom, scroll), move the playhead and play (Space, J/K/L, arrows, a
double click on the tracks); editing comes in the next steps.

    python -m shotsync.ui.editor --target <video> [--source <video>] [--analysis <file>] [--lang es]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSlider,
    QVBoxLayout,  # fmt: skip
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


class EditorWindow(QMainWindow):
    def __init__(self, data: dict, keep_pitch: bool = True, silent_gaps: bool = False):
        super().__init__()
        self.data, self.keep_pitch, self.silent_gaps = data, keep_pitch, silent_gaps
        self.analysis = json.loads(Path(data["raw"]["path"]).read_text(encoding="utf-8"))
        self.model = EditModel(data["raw"], data["fps"], data["duration"])
        self.source, self.target = data["source_path"], data["target_path"]
        self.mode, self.alpha = "side", 0.5
        self.rev_timer = None  # J: backwards, the picture every 100 ms
        self.setWindowTitle(f"{T('Editor')} · {self.target.replace(chr(92), '/').split('/')[-1]}[*]")
        page = QWidget()
        page.setObjectName("page")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(self._top_bar())
        self.viewer = Viewer()
        lay.addWidget(self.viewer, 1)
        lay.addLayout(self._transport())
        self.timeline = Timeline(self.model, self.source, self.target, data.get("audio_speed", 1.0))
        lay.addWidget(self.timeline)
        lay.addWidget(ZoomBar(self.timeline))
        self.setCentralWidget(page)
        self.timeline.seek.connect(self._seek)
        self.timeline.play_at.connect(self._play_at)
        self.timeline.tracks_changed.connect(self._tracks)
        self.timeline.edited.connect(self._edited)
        self.timeline.message.connect(self._message)
        self.timeline.selection_changed.connect(self._info)
        self.timeline.tool_changed.connect(lambda _t: self._info())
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
        screen = self.screen().availableGeometry()  # inside the free part of the screen (a taskbar on top too)
        self.resize(min(1400, screen.width() - 40), min(900, screen.height() - 40))
        self.move(screen.center() - self.rect().center())
        self.timeline.setFocus()

    # --- layout --------------------------------------------------------------------------------------------

    def _top_bar(self):
        bar = QHBoxLayout()
        bar.setContentsMargins(12, 8, 12, 8)
        title = QLabel(T("Editor"))
        title.setProperty("heading", True)
        bar.addWidget(title)
        name = QLabel(self.target.replace("\\", "/").split("/")[-1])
        name.setProperty("muted", True)
        bar.addWidget(name)
        bar.addStretch(1)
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
        if not p.paused:
            self.model.pos = p.pos
            self.timeline.follow()
            self.timeline.update()
            self._times()
        self.play_btn.setText("❚❚" if not p.paused else "▶")
        self._pace()

    def _edited(self) -> None:
        self.setWindowModified(self.model.dirty)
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
        else:
            text = ""
        self.info.setText(text)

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

    # --- keys ----------------------------------------------------------------------------------------------

    def keyPressEvent(self, e) -> None:
        k, shift = e.key(), bool(e.modifiers() & Qt.ShiftModifier)
        if k == Qt.Key_Escape:  # as the web editor: Esc closes it
            self.close()
        elif k == Qt.Key_Space:
            self.toggle()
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

    def closeEvent(self, e) -> None:
        self.stop_rev()
        self.timer.stop()
        if self.player:
            self.player.stop()
        super().closeEvent(e)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m shotsync.ui.editor")
    ap.add_argument("--target", required=True)
    ap.add_argument("--source", default="")
    ap.add_argument("--analysis", default="")
    ap.add_argument("--lang", default="es")
    a = ap.parse_args(argv)
    i18n.set_language(a.lang)
    from ..launcher.server import analysis_model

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
