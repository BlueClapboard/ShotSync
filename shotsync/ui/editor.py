"""The editor window in Qt (phase 2 of the migration): for now the timeline of a saved analysis, to look at
(zoom, scroll, the playhead); the player and editing come in the next steps.

    python -m shotsync.ui.editor --target <video> [--source <video>] [--analysis <file>] [--lang es]
"""

from __future__ import annotations

import argparse
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QMainWindow, QVBoxLayout, QWidget

from . import i18n, theme
from .editmodel import EditModel
from .i18n import T
from .timeline import Timeline, ZoomBar, tc


class EditorWindow(QMainWindow):
    def __init__(self, data: dict):
        super().__init__()
        self.data = data
        self.model = EditModel(data["raw"], data["fps"], data["duration"])
        self.setWindowTitle(f"{T('Editor')} · {data['target_path'].replace(chr(92), '/').split('/')[-1]}")
        page = QWidget()
        page.setObjectName("page")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.viewer = QLabel(T("The player goes here (next step)."))
        self.viewer.setAlignment(Qt.AlignCenter)
        self.viewer.setProperty("muted", True)
        self.viewer.setMinimumHeight(240)
        self.viewer.setStyleSheet("background:#0e0f12;")
        lay.addWidget(self.viewer, 1)
        bar = QHBoxLayout()
        bar.setContentsMargins(12, 6, 12, 6)
        self.tc = QLabel()
        self.tc.setStyleSheet(f"color:{theme.EDITOR['playhead']}; font-size:16px; font-weight:600;")
        bar.addWidget(self.tc)
        bar.addStretch(1)
        hint = QLabel(T("Wheel: zoom · Shift+wheel: scroll · \\: the whole film · click the ruler: move the playhead"))
        hint.setProperty("muted", True)
        bar.addWidget(hint)
        lay.addLayout(bar)
        self.timeline = Timeline(self.model, data["source_path"], data["target_path"], data.get("audio_speed", 1.0))
        lay.addWidget(self.timeline)
        lay.addWidget(ZoomBar(self.timeline))
        self.setCentralWidget(page)
        self.timeline.seek.connect(lambda _t: self._times())
        self._times()
        self.resize(1400, 860)
        screen = self.screen().availableGeometry()  # inside the free part of the screen (a taskbar on top too)
        self.resize(min(1400, screen.width() - 40), min(860, screen.height() - 40))
        self.move(screen.center() - self.rect().center())
        self.timeline.setFocus()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Escape:  # as the web editor: Esc closes it
            self.close()
        else:
            super().keyPressEvent(e)

    def _times(self) -> None:
        self.tc.setText(f"{tc(self.model.pos, self.model.fps)}   /   {tc(self.model.duration, self.model.fps)}")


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
