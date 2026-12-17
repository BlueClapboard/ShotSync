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
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QMainWindow, QPushButton, QSizeGrip, QVBoxLayout, QWidget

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


class EditorHost(QObject):
    """The editor's viewer (qteditor), placed over the editor screen of the page where the page says (in
    page pixels). Its commands come from the page through the server (QtPreview.editor)."""

    def __init__(self, view: QWebEngineView, preview: PreviewWindow):
        super().__init__()
        self.view, self.preview, self.player, self.key = view, preview, None, None
        self.tracks = {}  # the eye and the mute of the editor's tracks (kept when the player is made again)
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

    def status(self) -> dict:
        p = self.player
        if p is None or not p.isVisible():
            return {"open": False}
        return {"open": True, **p.status()}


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
        if c.get("cmd") == "open":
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
                 "lang": c.get("lang", "en")}  # fmt: skip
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
