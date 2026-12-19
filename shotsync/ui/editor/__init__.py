"""The editor of the program window (the main window shows it in its place): the two pictures compared, the controls of what is selected, the timeline with its tools, the level meters.

    python -m shotsync.ui.editor --reference <video> [--source <video>] [--analysis <file>] [--lang es]   (on its own, for testing)"""

from .app import EditorWindow, main
from .screen import EditorScreen
from .widgets import MODES

__all__ = ['EditorScreen', 'EditorWindow', 'main', 'MODES']
