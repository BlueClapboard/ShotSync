"""Starting the main window: what it needs (ffmpeg, PyAV), the language, its size."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
)

from .. import i18n, prefs, theme
from ..i18n import T
from .common import read_options
from .window import AnalysisView


def pyav_ready() -> bool:
    """PyAV is there (the pictures of the editor and of the preview); if not, a window says how to install it."""
    from ...video import stills

    command = stills.missing()
    if command is None:
        return True
    from PySide6.QtWidgets import QMessageBox

    from ... import applog

    applog.error("PyAV is not installed in %s (Python %s)", sys.executable, sys.version.split()[0])

    if sys.version_info < (3, 12):
        text = T("ShotSync needs PyAV (the av package), which needs Python 3.12 or later; this Python is {1}.\n\nInstall Python 3.12 or later, then: pip install -r requirements.txt", command, f"{sys.version_info.major}.{sys.version_info.minor}")
    else:
        text = T("ShotSync needs PyAV (the av package) to show and play the videos, and it is not installed in this Python.\n\nInstall it with:\n{0}\n\nand open ShotSync again.", command)
    box = QMessageBox(QMessageBox.Critical, "ShotSync", text)
    box.setTextInteractionFlags(Qt.TextSelectableByMouse)  # (the command can be copied)
    box.exec()
    return False


def to_front(w) -> None:
    """The window in front, once it is open (at start-up). Windows only lets a program come to the front right
    after a click: started from the .bat, while it loads (Qt, PyAV...) that moment may have passed, and the window
    would open behind the others (only flashing in the taskbar). There it joins for an instant the input of the
    window that is in front, comes in front and lets go (it does not stay on top of the others)."""
    w.raise_()
    w.activateWindow()
    if os.name != "nt":
        return
    try:
        import ctypes

        u, k = ctypes.windll.user32, ctypes.windll.kernel32
        hwnd = int(w.winId())
        fg = u.GetForegroundWindow()
        if not fg or fg == hwnd:
            return
        theirs, mine = u.GetWindowThreadProcessId(fg, None), k.GetCurrentThreadId()
        joined = theirs != mine and u.AttachThreadInput(mine, theirs, True)
        try:
            u.BringWindowToTop(hwnd)
            u.SetForegroundWindow(hwnd)
        finally:
            if joined:
                u.AttachThreadInput(mine, theirs, False)
    except (AttributeError, OSError):
        pass


def main(argv=None) -> int:
    """The ShotSync window (python -m shotsync.launcher, ShotSync.bat / .command / .sh). Returns the exit code."""
    import shutil

    ap = argparse.ArgumentParser(prog="shotsync.launcher", description="ShotSync window")
    ap.add_argument("--lang", default="", help="en or es (default: the one chosen last time)")
    a = ap.parse_args(argv)
    from ... import applog

    applog.start()
    from ... import missing_tools

    lost = missing_tools()  # (the portable version: only its own tools, never those of the system)
    if lost:
        applog.error("ShotSync's own tools are missing in its folder 'tools': %s", ", ".join(lost))
        print(f"ShotSync's own tools are missing in its folder 'tools': {', '.join(lost)}. "
              "Install ShotSync again.", file=sys.stderr)
        return 1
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
    icon = Path(__file__).resolve().parent.parent / ("icon.ico" if os.name == "nt" else "icon.png")
    if icon.is_file():
        from PySide6.QtGui import QIcon

        app.setWindowIcon(QIcon(str(icon)))  # every window of the program: main, preview, editor
    theme.apply(app)
    from PySide6.QtCore import QLocale

    # the language chosen last time; the first time, the one of the system (Spanish or English)
    first = "es" if QLocale.system().language() == QLocale.Spanish else "en"
    lang = a.lang or str(prefs.settings().value("lang", first))
    i18n.set_language(lang)
    if not pyav_ready():
        return 1
    from ..data import PACKAGE_DIR, console_python

    w = AnalysisView(read_options(lang), str(PACKAGE_DIR), console_python())
    screen = app.primaryScreen().availableGeometry()
    w.resize(min(1500, screen.width() - 40), min(950, screen.height() - 40))
    w.move(screen.center() - w.rect().center())
    w.showMaximized()
    QTimer.singleShot(0, lambda: to_front(w))  # (once it is shown)
    code = app.exec()
    if w.job is not None:  # (closing the window stops a running analysis or export: closeEvent)
        w.job.cancel()
    return code
