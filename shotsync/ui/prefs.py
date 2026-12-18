"""Where the window keeps what it remembers (the videos, the options, the language): Qt's settings of the user
(the registry on Windows, a .plist on macOS, an .ini on Linux). SHOTSYNC_SETTINGS=<file.ini> keeps them in that
file instead (the interface tests: they never touch the person's own settings)."""

from __future__ import annotations

import os

from PySide6.QtCore import QSettings


def settings() -> QSettings:
    path = os.environ.get("SHOTSYNC_SETTINGS")
    return QSettings(path, QSettings.IniFormat) if path else QSettings("ShotSync", "ShotSync")
