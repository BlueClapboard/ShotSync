"""The main window of ShotSync: the two videos with their tracks, the sync bar, the points to review, the outputs and their options; it runs the analysis and opens the editor.

Run on its own for testing:  python -m shotsync.ui.analysis --lang es"""

from .app import main, pyav_ready
from .common import read_options
from .window import AnalysisView

__all__ = ['AnalysisView', 'read_options', 'pyav_ready', 'main']
