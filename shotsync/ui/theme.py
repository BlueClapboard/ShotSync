"""The look of the Qt interface: the same colours, sizes and type as the former web page (style.css, editor.js),
in one place, as a palette of named colours and a Qt style sheet for the whole window."""

from __future__ import annotations

# the colours of the page (style.css :root)
BG = "#15171b"
PANEL = "#1c1f25"
PANEL2 = "#232831"
BORDER = "#2c313a"
BORDER_CONTROL = "#363c47"
BORDER_HOVER = "#566070"
TEXT = "#e6e8ec"
MUTED = "#9aa1ad"
SOURCE = "#e8912d"
TARGET = "#3d8fd6"
ACCENT = "#2f6fd0"
OK = "#3b7a57"
IMAGE = "#8a5cc4"
UNVERIFIED = "#ef5a52"
TARGET_AUDIO = "#2c5d8f"
SOURCE_AUDIO = "#2a4a3a"
DIFF = "#f0c93a"
BAD = "#e46a6a"
WARN = "#e8d44d"
GOOD = "#5fc48a"
DANGER = "#6e2b2b"
LINK = "#7fb4ff"

# the editor (editor.js)
EDITOR = {
    "background": "#1b1b1b",
    "track": "#202020",
    "track_sync": "#181818",
    "track_gap": "#111111",
    "selection": "#ffffff",
    "playhead": "#2d8ceb",
    "badge_on": "#2d8ceb",
    "badge_fixed": "#3a4f66",
    "badge_off": "#6a6a6a",
}
SYNC_COLORS = {"ok": OK, "srcaudio": SOURCE_AUDIO, "targetaudio": TARGET_AUDIO, "unverified": UNVERIFIED,
               "diff": DIFF, "segA": "#5d6fa8", "segB": "#4a5a8c"}  # fmt: skip
CLIP_COLORS = {"src": ("#7f77c6", "#5f57a8"), "dst": ("#56569a", "#42427e"), "audio": ("#3f8a4e", "#2f6e3c"),
               "audioDim": ("#2f6a3c", "#2f6e3c"), "target": ("#4c7fb5", "#3a6798")}  # fmt: skip
MARKER_COLORS = ("#f2c94c", "#e46a6a", "#5fc48a", "#5aa2ff", "#c084fc", "#f0f0f0")

# sizes of the editor's timeline (px)
LABEL_WIDTH = 168
RULER_HEIGHT = 26
TRACK_GAP = 2
CLIP_STRIP = 14
TRACKS = (("sync", "Sync", 24), ("picture", "Source", 44), ("frames", "Target", 60), ("source", "Source", 92),
          ("target", "Target", 80))  # fmt: skip

FONT_FAMILIES = '"Inter", "Segoe UI", "Helvetica Neue", "Ubuntu", sans-serif'
FONT_SIZE = 13

STYLE = f"""
* {{ font-family: {FONT_FAMILIES}; font-size: {FONT_SIZE}px; color: {TEXT}; }}
QMainWindow, QDialog, QWidget#page {{ background: {BG}; }}
QFrame#panel {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 10px; }}
QLabel[muted="true"] {{ color: {MUTED}; }}
QLabel[heading="true"] {{ font-size: 15px; font-weight: 600; }}
QPushButton {{ background: {PANEL2}; border: 1px solid {BORDER_CONTROL}; border-radius: 8px; padding: 6px 12px; }}
QPushButton:hover {{ border-color: {BORDER_HOVER}; }}
QPushButton:disabled {{ color: #6b7280; }}
QPushButton[primary="true"] {{ background: {ACCENT}; border-color: {ACCENT}; color: #ffffff; font-weight: 600; }}
QPushButton[danger="true"] {{ background: {DANGER}; border-color: #8a3a3a; }}
QPushButton:checked {{ background: #2b3440; color: #ffffff; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ background: {PANEL2}; border: 1px solid {BORDER_CONTROL};
    border-radius: 8px; padding: 5px 8px; min-height: 20px; selection-background-color: {ACCENT}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border-color: {BORDER_HOVER}; }}
QComboBox QAbstractItemView {{ background: {PANEL2}; border: 1px solid {BORDER_CONTROL}; selection-background-color: #2b3440; }}
QCheckBox, QRadioButton {{ spacing: 8px; }}
QMenu {{ background: #262626; border: 1px solid #3a3a3a; padding: 4px 0; }}
QMenu::item {{ padding: 6px 28px 6px 14px; }}
QMenu::item:selected {{ background: #2d8ceb; color: #ffffff; }}
QMenu::item:disabled {{ color: #6b6b6b; }}
QMenu::separator {{ height: 1px; background: #3a3a3a; margin: 4px 0; }}
QToolTip {{ background: #262626; color: {TEXT}; border: 1px solid #3a3a3a; padding: 4px 6px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle {{ background: {BORDER_CONTROL}; border-radius: 4px; min-height: 24px; min-width: 24px; }}
QScrollBar::handle:hover {{ background: {BORDER_HOVER}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 6px 12px; border: 0; }}
QTabBar::tab:selected {{ color: #ffffff; border-bottom: 2px solid {ACCENT}; }}
"""


def apply(app) -> None:
    """The look of the program for a QApplication: the Fusion style (the same on every system) + the sheet."""
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
