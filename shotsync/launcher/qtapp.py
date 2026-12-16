"""The ShotSync window: the launcher page shown by Qt (its own web engine, not the browser), and the preview
in a window of the program (qtplayer).

The page talks to the launcher server as always (a local server, only reachable from this computer); for
the preview the server calls this module (server.PREVIEW) instead of an external player.
"""

from __future__ import annotations

import json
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


class QtPreview(QObject):
    """What the launcher server calls for the preview (play, jump, status), from its own threads: the
    window itself is only touched in the window thread, through signals."""

    _open = Signal(dict, str, str, float, bool, bool, str)
    _jump = Signal(float)

    def __init__(self, window: PreviewWindow):
        super().__init__()
        self.window = window
        self.lock = threading.Lock()
        self._open.connect(window.open, Qt.QueuedConnection)
        self._jump.connect(lambda delta: window.player and window.player.seek(window.player.now() + delta), Qt.QueuedConnection)

    def play(self, source: str, target: str, analysis: str, t: float, pitch: str = "keep", silent_gaps: bool = False,
             language: str = "en", find_analysis=None) -> dict:  # fmt: skip
        found = find_analysis(analysis, target) if find_analysis else {"ok": bool(analysis), "path": analysis}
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

    def status(self) -> dict:
        running = self.window.running()
        return {"running": running, "pos": self.window.player.pos if running else None}


class Page(QWebEnginePage):
    """Links to other sites open in the system browser, not inside the program."""

    def __init__(self, home: str, parent=None):
        super().__init__(parent)
        self.home = home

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
    app = QApplication.instance() or QApplication([])
    app.setApplicationName("ShotSync")
    icon = Path(__file__).parent / "static" / "icon.png"
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))
    win = QMainWindow()
    win.setWindowTitle("ShotSync")
    win.setStyleSheet("QMainWindow { background:#15171b; }")
    view = QWebEngineView()
    view.setPage(Page(url, view))
    view.setUrl(QUrl(url))
    win.setCentralWidget(view)
    preview = PreviewWindow(win)
    set_preview(QtPreview(preview))
    win.resize(1500, 950)
    win.showMaximized()
    code = app.exec()
    if preview.player is not None:
        preview.player.stop()
    return code
