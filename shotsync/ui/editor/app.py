"""The editor on its own, in a window (for testing): python -m shotsync.ui.editor --reference <video> [--source <video>] [--analysis <file>] [--lang es]"""

from __future__ import annotations

import argparse
import sys

from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
)

from .. import i18n, theme
from ..i18n import T
from .screen import EditorScreen


class EditorWindow(QMainWindow):
    """The editor on its own (python -m shotsync.ui.editor, for testing): the screen in a window."""

    def __init__(self, data: dict, keep_pitch: bool = True, silent_gaps: bool = False):
        super().__init__()
        self.screen_ = EditorScreen(data, keep_pitch, silent_gaps)
        self.saved = self.screen_.saved
        self.setCentralWidget(self.screen_)
        self.setWindowTitle(f"{T('Editor')} · {self.screen_.reference.replace(chr(92), '/').split('/')[-1]}")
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
    ap.add_argument("--reference", required=True)
    ap.add_argument("--source", default="")
    ap.add_argument("--analysis", default="")
    ap.add_argument("--lang", default="es")
    a = ap.parse_args(argv)
    from ... import applog

    applog.start()
    i18n.set_language(a.lang)
    from ..data import analysis_model

    data = analysis_model(a.analysis, a.reference, a.source)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    theme.apply(app)
    from ..analysis import pyav_ready

    if not pyav_ready():
        return 1
    if not data.get("ok"):
        print("There is no analysis for these videos yet.", file=sys.stderr)
        return 1
    w = EditorWindow(data)
    w.show()
    return app.exec()
