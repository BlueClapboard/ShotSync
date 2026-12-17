"""The ShotSync window: the launcher page shown by Qt (its own web engine, not the browser), and the preview
in a window of the program (qtplayer).

The page talks to the launcher server as always (a local server, only reachable from this computer); for
the preview the server calls this module (server.PREVIEW) instead of an external player.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (QApplication, QButtonGroup, QDialog, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QMainWindow, QPushButton, QRadioButton, QSizeGrip, QVBoxLayout, QWidget)

from .qtplayer import Player

WINDOW_STYLE = """
#window { background:#15171b; border:1px solid #363c47; border-radius:10px; }
#titlebar { background:#1c1f25; border-top-left-radius:10px; border-top-right-radius:10px; border-bottom:1px solid #262a31; }
#title { color:#e6e8ec; font-weight:600; font-size:13px; }
#close { color:#9aa1ad; background:transparent; border:0; font-size:14px; padding:4px 10px; border-radius:6px; }
#close:hover { background:#6e2b2b; color:#fff; }
"""


class TitleBar(QWidget):
    """Dark title bar: dragging it moves the window (the system moves it: the same on Windows, macOS and
    Linux)."""

    def __init__(self, title: str, on_close):
        super().__init__()
        self.setObjectName("titlebar")
        self.setAttribute(Qt.WA_StyledBackground)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 6, 6, 6)
        self.label = QLabel(title)
        self.label.setObjectName("title")
        close = QPushButton("✕")
        close.setObjectName("close")
        close.setCursor(Qt.PointingHandCursor)
        close.clicked.connect(on_close)
        lay.addWidget(self.label)
        lay.addStretch(1)
        lay.addWidget(close)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.window().windowHandle() is not None:
            self.window().windowHandle().startSystemMove()


class PreviewWindow(QWidget):
    """The preview window: without the system frame, in the program's style; it opens centred over the
    program the first time and then where it was left."""

    def __init__(self, main: QMainWindow):
        super().__init__(main, Qt.Window | Qt.FramelessWindowHint)
        self.main, self.player, self.key, self.placed = main, None, None, False
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setStyleSheet(WINDOW_STYLE)
        frame = QFrame()
        frame.setObjectName("window")
        self.inner = QVBoxLayout(frame)
        self.inner.setContentsMargins(1, 1, 1, 1)
        self.inner.setSpacing(0)
        self.titlebar = TitleBar("", self.close)
        self.inner.addWidget(self.titlebar)
        grip = QHBoxLayout()
        grip.setContentsMargins(0, 0, 2, 2)
        grip.addStretch(1)
        grip.addWidget(QSizeGrip(self))
        self.inner.addLayout(grip)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(frame)
        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.player and self.player.tick())

    def open(self, d: dict, source: str, target: str, t: float, keep_pitch: bool, silent_gaps: bool, language: str):
        key = (json.dumps(d, sort_keys=True), source, target, keep_pitch, silent_gaps, language)
        if key != self.key:  # another analysis or other options: a new player
            if self.player is not None:
                self.player.stop()
                self.player.setParent(None)
                self.player.deleteLater()
            self.player = Player(d, source, target, keep_pitch, silent_gaps, language)
            self.inner.insertWidget(1, self.player, 1)
            self.key = key
        self.titlebar.label.setText("Previsualización" if language == "es" else "Preview")
        self.setWindowTitle("ShotSync - " + self.titlebar.label.text())
        if not self.placed:
            g = self.main.frameGeometry()
            w, h = int(g.width() * 0.7), int(g.height() * 0.75)
            self.resize(w, h)
            self.move(g.x() + (g.width() - w) // 2, g.y() + (g.height() - h) // 2)
            self.placed = True
        self.show()
        self.raise_()
        self.activateWindow()
        self.player.setFocus()
        self.player.play_from(t)
        self.timer.start(4)

    def closeEvent(self, e):
        self.timer.stop()
        if self.player is not None:
            self.player.stop()
            self.player.paused = True
        e.accept()

    def running(self) -> bool:
        return self.isVisible() and self.player is not None


def _pace(timer: QTimer, player) -> None:
    """The player's timer: every 4 ms while it plays (to feed the sound card and show the frames on time), only
    10 times a second paused (there is nothing to do: it waits for the next play without using processor)."""
    want = 100 if player.paused else 4
    if timer.interval() != want:
        timer.setInterval(want)


GAIN_STYLE = """
QDialog { background:#232323; }
QLabel, QRadioButton { color:#dddddd; font-size:13px; }
QRadioButton:disabled, QLabel:disabled { color:#777777; }
QDoubleSpinBox { background:#111111; color:#ffffff; border:1px solid #555555; border-radius:4px; padding:3px 6px; min-width:64px; }
QDoubleSpinBox:disabled { color:#666666; border-color:#3a3a3a; }
QDoubleSpinBox:focus { border:2px solid #ffffff; }
#note { color:#e0b050; font-size:12px; }
#ok { background:#2d8ceb; color:#ffffff; border:0; border-radius:15px; padding:6px 22px; }
#ok:hover { background:#4a9ef0; }
#cancel { background:transparent; color:#dddddd; border:1px solid #666666; border-radius:15px; padding:6px 18px; }
#cancel:hover { border-color:#999999; }
"""


class GainDialog(QDialog):
    """The editor's Audio gain window (as in Premiere), a window of the program so that it is above the viewer:
    set or adjust the gain of the selected source clips, or normalize the highest peak of all of them (the same
    change for all) or each one's peak. The peaks of the original audio are measured when it opens."""

    _peaks = Signal(list)

    def __init__(self, parent, c: dict, done):
        super().__init__(parent)
        self.c, self.done_cb, self.peaks = c, done, None
        tx = c.get("text", {})
        self.tx = tx
        self.setWindowTitle(tx.get("title", "Audio gain"))
        self.setModal(True)
        self.setStyleSheet(GAIN_STYLE)
        self.gains = [float(g) for g in c.get("gains", [])]
        grid, self.group, self.boxes, self.radios = QGridLayout(), QButtonGroup(self), {}, {}
        same = all(g == self.gains[0] for g in self.gains) if self.gains else True
        rows = (("set", tx.get("set", "Set gain to:"), self.gains[0] if same and self.gains else 0.0),
                ("adjust", tx.get("adjust", "Adjust gain by:"), 0.0), ("max", tx.get("max", "Normalize max peak to:"), 0.0),
                ("all", tx.get("all", "Normalize all peaks to:"), 0.0))  # fmt: skip
        for n, (key, label, val) in enumerate(rows):
            r, box = QRadioButton(label), QDoubleSpinBox()
            box.setRange(-96.0, 96.0)
            box.setDecimals(1)
            box.setSingleStep(0.5)
            box.setValue(val)
            box.setButtonSymbols(QDoubleSpinBox.NoButtons)
            box.installEventFilter(self)
            self.group.addButton(r)
            grid.addWidget(r, n, 0)
            grid.addWidget(box, n, 1)
            grid.addWidget(QLabel("dB"), n, 2)
            self.radios[key], self.boxes[key] = r, box
        self.radios["adjust"].setChecked(True)
        self.peak = QLabel(f"{tx.get('peak', 'Peak amplitude:')} {tx.get('calc', 'Calculating…')}")
        self.note = QLabel("")
        self.note.setObjectName("note")
        ok, cancel = QPushButton(tx.get("ok", "OK")), QPushButton(tx.get("cancel", "Cancel"))
        ok.setObjectName("ok")
        cancel.setObjectName("cancel")
        ok.setDefault(True)
        ok.clicked.connect(self._accept)
        cancel.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(ok)
        buttons.addWidget(cancel)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 18, 16)
        lay.addLayout(grid)
        lay.addSpacing(10)
        lay.addWidget(self.peak)
        lay.addWidget(self.note)
        lay.addLayout(buttons)
        self._enable()
        self._peaks.connect(self._got_peaks, Qt.QueuedConnection)
        threading.Thread(target=self._measure, daemon=True).start()
        self.rejected.connect(lambda: self.done_cb({"id": c.get("id"), "cancel": True}))
        QTimer.singleShot(0, lambda: (self.boxes["adjust"].setFocus(), self.boxes["adjust"].selectAll()))

    def eventFilter(self, obj, ev):  # a click in a box chooses its option
        from PySide6.QtCore import QEvent

        if ev.type() == QEvent.FocusIn:
            for k, b in self.boxes.items():
                if b is obj and self.radios[k].isEnabled():
                    self.radios[k].setChecked(True)
        return False

    def _enable(self) -> None:
        for k in ("max", "all"):
            self.radios[k].setEnabled(self.peaks is not None)
            self.boxes[k].setEnabled(self.peaks is not None)

    def _measure(self) -> None:
        try:
            from .server import clip_peaks

            raw = clip_peaks(self.c.get("source", ""), self.c.get("target", ""), self.c.get("ranges", []))
        except Exception:  # noqa: BLE001 (shown as not measured)
            raw = None
        self._peaks.emit([raw])

    def _got_peaks(self, box: list) -> None:
        raw = box[0]
        if raw is None:
            self.peak.setText(f"{self.tx.get('peak', 'Peak amplitude:')} {self.tx.get('nopeak', 'could not be measured')}")
            return
        per = [None] * len(self.gains)
        for p, i in zip(raw, self.c.get("owner", [])):
            if p is not None and 0 <= i < len(per):
                per[i] = p if per[i] is None else max(per[i], p)
        peaks = [None if p is None else round(p + g, 1) for p, g in zip(per, self.gains)]
        vals = [p for p in peaks if p is not None]
        if vals:
            self.peaks = peaks
            text = f"{max(vals):.1f} dB".replace(".", "," if self.tx.get("comma") else ".")
        else:
            text = self.tx.get("silence", "silence")
        self.peak.setText(f"{self.tx.get('peak', 'Peak amplitude:')} {text}")
        self._enable()

    def _accept(self) -> None:
        mode = next(k for k, r in self.radios.items() if r.isChecked())
        v = self.boxes[mode].value()
        if mode == "set":
            want = [v for _ in self.gains]
        elif mode == "adjust":
            want = [g + v for g in self.gains]
        elif self.peaks is None:
            return
        elif mode == "max":
            top = max(p for p in self.peaks if p is not None)
            want = [g + (v - top) for g in self.gains]
        else:
            want = [g if p is None else g + (v - p) for g, p in zip(self.gains, self.peaks)]
        out = [round(max(-20.0, min(20.0, g)), 1) for g in want]
        clamped = any(abs(g - o) > 0.05 for g, o in zip(want, out))
        self.done_cb({"id": self.c.get("id"), "gains": out, "clamped": clamped})
        self.blockSignals(True)  # (not a cancel)
        self.accept()


class EditorHost(QObject):
    """The editor's viewer (qteditor), placed over the editor screen of the page where the page says (in
    page pixels). Its commands come from the page through the server (QtPreview.editor)."""

    def __init__(self, view: QWebEngineView, preview: PreviewWindow):
        super().__init__()
        self.view, self.preview, self.player, self.key = view, preview, None, None
        self.tracks = {}  # the eye and the mute of the editor's tracks (kept when the player is made again)
        self.gain_result = None  # what the Audio gain window decided, read by the page (status)
        self.qt_window = None  # the editor in Qt (ui/editor.py), a window of its own
        self.qt_saves = 0  # how many times it saved: the page reads the analysis again when it changes
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._advance)

    def _advance(self) -> None:
        if self.player:
            self.player.advance()
            _pace(self.timer, self.player)

    def command(self, c: dict) -> None:
        from .qteditor import EditorPlayer

        k = c.get("cmd")
        if k == "open":
            self.preview.close()  # one sound at a time
            d = c["d"]
            key = (json.dumps(d, sort_keys=True), c["source"], c["target"], c["keep_pitch"], c["silent_gaps"], c["lang"])
            if key != self.key:
                if self.player is not None:
                    self.player.stop()
                    self.player.setParent(None)
                    self.player.deleteLater()
                self.player = EditorPlayer(d, c["source"], c["target"], c["keep_pitch"], c["silent_gaps"], c["lang"], self.view)
                self.key = key
            self.player.set_view(c.get("mode", "side"), float(c.get("alpha", 0.5)))
            self.tracks = c.get("tracks") or self.tracks
            self.player.set_tracks(self.tracks)
            self.place(c.get("rect"))
            self.player.show()
            self.player.raise_()
            self.player.paused = True
            self.player.start(float(c.get("t", 0.0)))
            self.timer.start(4)
            return
        if k == "qtopen":  # the editor in Qt, in a window of its own (the editor of the page stays as reserve)
            self.open_qt(c)
            return
        if k == "gaindlg":  # the Audio gain window, above the viewer
            def done(r):
                self.gain_result = r

            self.gain_result = None
            dlg = GainDialog(self.view.window(), c, done)
            dlg.setAttribute(Qt.WA_DeleteOnClose)
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()
            return
        if self.player is None:
            return
        if k == "rect":
            self.place(c.get("rect"))
        elif k == "close":
            self.timer.stop()
            self.player.paused = True
            self.player.stop()
            self.player.hide()
        elif k == "toggle":
            self.player.toggle()
        elif k == "play":
            self.player.play_from(float(c["t"]))
        elif k == "pause":
            if not self.player.paused:
                self.player.toggle()
        elif k == "seek":
            self.player.seek(float(c["t"]))
        elif k == "step":
            self.player.step(int(c["k"]))
        elif k == "view":
            self.player.set_view(c.get("mode", "side"), float(c.get("alpha", 0.5)))
        elif k == "tracks":  # the eye and the mute of the editor's tracks
            self.tracks = c
            self.player.set_tracks(c)
        elif k == "model":  # the editor's changes, played before they are saved: a new player at the same point
            old = self.player
            d = {**old.d, "segments": c["segments"], "audio": c["audio"], "gap_gains": c.get("gap_gains", old.d.get("gap_gains", [])),
                 "blank_ranges": c.get("blanks", old.d.get("blank_ranges", []))}
            pos, paused, view = old.pos, old.paused, (old.picture.mode, old.picture.alpha)
            pip = (old.picture.pip_w, old.picture.pip_dx, old.picture.pip_dy, old.picture.wipe)
            geo = old.geometry()
            old.stop()
            old.setParent(None)
            old.deleteLater()
            self.player = EditorPlayer(d, old.source, old.target, old.keep_pitch, old.silent_gaps, self.key[-1], self.view)
            self.key = (json.dumps(d, sort_keys=True),) + self.key[1:]
            self.player.set_view(*view)
            self.player.mute = old.mute
            self.player.set_tracks(self.tracks)
            p = self.player.picture
            p.pip_w, p.pip_dx, p.pip_dy, p.wipe = pip
            self.player.setGeometry(geo)
            self.player.show()
            self.player.raise_()
            self.player.paused = paused
            self.player.start(pos)
        if self.timer.isActive():
            _pace(self.timer, self.player)  # at once: a play does not wait for the next quiet tick

    def place(self, rect) -> None:
        if not rect or self.player is None:
            return
        z = self.view.zoomFactor()
        x, y, w, h = (int(round(v * z)) for v in rect)
        self.player.setGeometry(x, y, max(10, w), max(10, h))
        self.player.raise_()

    def open_qt(self, c: dict) -> None:
        from ..ui import i18n, theme
        from ..ui.editor import EditorWindow
        from .server import analysis_model

        w = self.qt_window
        if w is not None and w.isVisible():
            w.raise_()
            w.activateWindow()
            return
        i18n.set_language(c.get("lang", "en"))
        data = analysis_model(c["analysis_path"], c["target"], c["source"])
        if not data.get("ok"):
            return
        self.preview.close()  # one sound at a time
        if self.player is not None and self.player.isVisible():
            self.command({"cmd": "close"})
        w = EditorWindow(data, c["keep_pitch"], c["silent_gaps"])
        w.setStyleSheet(theme.STYLE)  # only this window: the page keeps its look
        w.setAttribute(Qt.WA_DeleteOnClose)
        w.saved.connect(self._qt_saved)
        w.destroyed.connect(lambda *_: setattr(self, "qt_window", None))
        self.qt_window = w
        w.show()
        w.raise_()
        w.activateWindow()

    def _qt_saved(self) -> None:
        self.qt_saves += 1

    def status(self) -> dict:
        p = self.player
        qt = {"gain": self.gain_result, "qt_saves": self.qt_saves, "qt_open": self.qt_window is not None}
        if p is None or not p.isVisible():
            return {"open": False, **qt}
        return {"open": True, **p.status(), **qt}


class QtPreview(QObject):
    """What the launcher server calls for the preview (play, jump, status), from its own threads: the
    window itself is only touched in the window thread, through signals."""

    _open = Signal(dict, str, str, float, bool, bool, str)
    _jump = Signal(float)
    _editor = Signal(dict)

    def __init__(self, window: PreviewWindow, editor: EditorHost):
        super().__init__()
        self.window, self.editor_host = window, editor
        self._editor.connect(editor.command, Qt.QueuedConnection)
        self.lock = threading.Lock()
        self._open.connect(window.open, Qt.QueuedConnection)
        self._jump.connect(lambda delta: window.player and window.player.seek(window.player.now() + delta), Qt.QueuedConnection)

    def play(self, source: str, target: str, analysis: str, t: float, pitch: str = "keep", silent_gaps: bool = False,
             language: str = "en", find_analysis=None) -> dict:  # fmt: skip
        found = find_analysis(analysis, target, source) if find_analysis else {"ok": bool(analysis), "path": analysis}
        if not found.get("ok"):
            return {"ok": False, "error": "There is no analysis for these videos yet."}
        d = json.loads(Path(found["path"]).read_text(encoding="utf-8"))
        source = source if source and Path(source).is_file() else d["source"]["path"]
        target = target if target and Path(target).is_file() else d["target"]["path"]
        self._open.emit(d, source, target, float(max(0.0, t)), pitch == "keep", bool(silent_gaps), language)
        return {"ok": True, "start": t}

    def jump(self, delta: float) -> dict:
        if not self.window.running():
            return {"ok": False}
        self._jump.emit(float(delta))
        return {"ok": True}

    def editor(self, c: dict, find_analysis=None) -> dict:
        """A command of the editor's viewer (open, close, rect, toggle, play, pause, seek, step, view)."""
        if c.get("cmd") in ("open", "qtopen"):
            target = c.get("target", "")
            found = find_analysis(c.get("analysis", ""), target, c.get("source", "")) if find_analysis else {"ok": False}
            if not found.get("ok"):
                return {"ok": False, "error": "There is no analysis for these videos yet."}
            d = json.loads(Path(found["path"]).read_text(encoding="utf-8"))
            source = c.get("source", "")
            c = {**c, "d": d,
                 "source": source if source and Path(source).is_file() else d["source"]["path"],
                 "target": target if target and Path(target).is_file() else d["target"]["path"],
                 "keep_pitch": c.get("pitch", "keep") == "keep", "silent_gaps": bool(c.get("silent_gaps")),
                 "lang": c.get("lang", "en"), "analysis_path": found["path"]}  # fmt: skip
        self._editor.emit(c)
        return {"ok": True}

    def editor_status(self) -> dict:
        return self.editor_host.status()

    def status(self) -> dict:
        running = self.window.running()
        return {"running": running, "pos": self.window.player.pos if running else None}


class Page(QWebEnginePage):
    """Links to other sites open in the system browser, not inside the program."""

    def __init__(self, home: str, parent=None):
        super().__init__(parent)
        self.home = home

    def javaScriptConsoleMessage(self, level, message, line, source):  # errors of the page go to the log
        if level != QWebEnginePage.JavaScriptConsoleMessageLevel.InfoMessageLevel or message.startswith("[shotsync]"):
            print(f"[page] {message} ({Path(source).name}:{line})", flush=True)

    def acceptNavigationRequest(self, url, kind, main_frame):
        if not url.toString().startswith(self.home):
            QDesktopServices.openUrl(url)
            return False
        return super().acceptNavigationRequest(url, kind, main_frame)

    def createWindow(self, _kind):  # target="_blank": the system browser too
        page = Page(self.home, self)
        page.urlChanged.connect(lambda u: (QDesktopServices.openUrl(u), page.deleteLater()))
        return page


def run(url: str, set_preview) -> int:
    """Opens the program window on the launcher page; set_preview(obj) makes the server use the preview
    window. Returns when the window is closed."""
    if os.name == "nt":  # its own entry in the taskbar, with its icon (not grouped with Python's)
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ShotSync.ShotSync")
        except (AttributeError, OSError):
            pass
    app = QApplication.instance() or QApplication([])
    app.setApplicationName("ShotSync")
    static = Path(__file__).parent / "static"
    icon = static / ("icon.ico" if os.name == "nt" else "icon.png")
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))  # every window of the program: main, preview, editor
    win = QMainWindow()
    win.setWindowTitle("ShotSync")
    win.setStyleSheet("QMainWindow { background:#15171b; }")
    view = QWebEngineView()
    view.setPage(Page(url, view))
    view.setUrl(QUrl(url))
    win.setCentralWidget(view)
    preview = PreviewWindow(win)
    editor = EditorHost(view, preview)
    set_preview(QtPreview(preview, editor))
    win.resize(1500, 950)
    win.showMaximized()
    code = app.exec()
    for p in (preview.player, editor.player):
        if p is not None:
            p.stop()
    return code
