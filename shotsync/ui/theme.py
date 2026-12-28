"""The look of the window: its colours, sizes and type in one place, as a palette of named colours and a Qt
style sheet for the whole window."""

from __future__ import annotations

from pathlib import Path

# the colours of the window
BG = "#15171b"
PANEL = "#1c1f25"
PANEL2 = "#232831"
BORDER = "#2c313a"
BORDER_CONTROL = "#363c47"
BORDER_HOVER = "#566070"
TEXT = "#e6e8ec"
MUTED = "#9aa1ad"
SOURCE = "#e8912d"
REFERENCE = "#3d8fd6"
ACCENT = "#2f6fd0"
OK = "#3b7a57"
IMAGE = "#8a5cc4"
UNVERIFIED = "#ef5a52"
REFERENCE_AUDIO = "#2c5d8f"
SOURCE_AUDIO = "#2a4a3a"
DIFF = "#f0c93a"
BAD = "#e46a6a"
WARN = "#e8d44d"
GOOD = "#5fc48a"
DANGER = "#6e2b2b"
LINK = "#7fb4ff"

# the editor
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
SYNC_COLORS = {"ok": OK, "srcaudio": SOURCE_AUDIO, "referenceaudio": REFERENCE_AUDIO, "unverified": UNVERIFIED,
               "diff": DIFF, "segA": "#5d6fa8", "segB": "#4a5a8c"}  # fmt: skip
CLIP_COLORS = {"src": ("#7f77c6", "#5f57a8"), "ref": ("#56569a", "#42427e"), "audio": ("#3f8a4e", "#2f6e3c"),
               "audioDim": ("#2f6a3c", "#2f6e3c"), "reference": ("#4c7fb5", "#3a6798")}  # fmt: skip
MARKER_COLORS = ("#f2c94c", "#e46a6a", "#5fc48a", "#5aa2ff", "#c084fc", "#f0f0f0")

# sizes of the editor's timeline (px)
LABEL_WIDTH = 168
SUBS_HEIGHT = 44  # the S1 track (forced subtitles: output/forced_subs), above the others while there is one
FORCED = {"on": "#e6e8ec", "on_text": "#15171b", "off": "#2b2e34", "off_text": "#8a909b", "edge": "#c9ced6",
          "badge": "#b5831f", "range": "rgba(76,127,181,.16)"}  # fmt: skip
RULER_HEIGHT = 26
TRACK_GAP = 2
CLIP_STRIP = 14
TRACKS = (("sync", "Sync", 24), ("picture", "Source", 44), ("frames", "Reference", 60), ("source", "Source", 92),
          ("reference", "Reference", 80))  # fmt: skip

FONT_FAMILIES = '"Inter", "Segoe UI", "Helvetica Neue", "Ubuntu", sans-serif'
FONT_SIZE = 13

_HERE = Path(__file__).resolve().parent.as_posix()  # (the chevron of the lists and the tick of the boxes)

# (button: padding 6px 12px, line-height 1.45 → 19 px of text; disabled: opacity .45, done with the colours)
STYLE = f"""
* {{ font-family: {FONT_FAMILIES}; font-size: {FONT_SIZE}px; color: {TEXT}; }}
QMainWindow, QDialog, QWidget#page {{ background: {BG}; }}
QFrame#panel {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 10px; }}
QLabel[muted="true"] {{ color: {MUTED}; }}
QLabel[heading="true"] {{ font-size: 15px; font-weight: 600; }}
QPushButton {{ background: {PANEL2}; border: 1px solid {BORDER_CONTROL}; border-radius: 8px; padding: 6px 12px; min-height: 19px; }}
QPushButton:hover {{ border-color: {BORDER_HOVER}; }}
QPushButton:disabled {{ background: rgba(35, 40, 49, 115); border-color: rgba(54, 60, 71, 115); color: rgba(230, 232, 236, 115); }}
QPushButton[primary="true"] {{ background: {ACCENT}; border-color: {ACCENT}; color: #ffffff; font-weight: 600; }}
QPushButton[primary="true"]:disabled {{ background: rgba(47, 111, 208, 115); border-color: rgba(47, 111, 208, 0); color: rgba(255, 255, 255, 115); }}
QPushButton[danger="true"] {{ background: {DANGER}; border-color: #8a3a3a; }}
QPushButton[danger="true"]:disabled {{ background: rgba(110, 43, 43, 115); border-color: rgba(138, 58, 58, 115); color: rgba(230, 232, 236, 115); }}
QPushButton:checked {{ background: #2b3440; color: #ffffff; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ background: {PANEL2}; border: 1px solid {BORDER_CONTROL};
    border-radius: 8px; padding: 5px 8px; min-height: 20px; selection-background-color: {ACCENT}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border-color: {BORDER_HOVER}; }}
QLineEdit::placeholder {{ color: #7d8492; }}
QComboBox {{ padding-right: 26px; }}
QComboBox::drop-down {{ border: 0; width: 24px; subcontrol-origin: padding; subcontrol-position: center right; }}
QComboBox::down-arrow {{ image: url({_HERE}/chevron.svg); width: 12px; height: 12px; }}
QComboBox {{ combobox-popup: 0; }}
QComboBox:disabled {{ background: rgba(35, 40, 49, 115); border-color: rgba(54, 60, 71, 115); color: rgba(230, 232, 236, 100); }}
QComboBoxPrivateContainer {{ background: {PANEL2}; border: 1px solid {BORDER_CONTROL}; padding: 0; margin: 0; }}
QComboBox QAbstractItemView {{ background: {PANEL2}; border: 1px solid {BORDER_CONTROL}; selection-background-color: #2b3440; outline: 0; }}
QCheckBox, QRadioButton {{ spacing: 8px; }}
QCheckBox:disabled {{ color: #7d8492; }}
QCheckBox::indicator {{ width: 13px; height: 13px; border: 1px solid #858b95; border-radius: 3px; background: #2a2e35; }}
QCheckBox::indicator:hover {{ border-color: #b4bac4; }}
QCheckBox::indicator:checked {{ background: #4c8ee8; border-color: #4c8ee8; image: url({_HERE}/check.svg); }}
QCheckBox::indicator:disabled {{ border-color: #4a4f58; background: #23262c; }}
QMenu {{ background: #262626; border: 1px solid #3a3a3a; padding: 4px 0; }}
QMenu::item {{ padding: 6px 28px 6px 14px; }}
QMenu::item:selected {{ background: #2d8ceb; color: #ffffff; }}
QMenu::item:disabled {{ color: #6b6b6b; }}
QMenu::separator {{ height: 1px; background: #3a3a3a; margin: 4px 0; }}
QToolTip {{ background: #262626; color: {TEXT}; border: 1px solid #3a3a3a; padding: 4px 6px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle {{ background: {BORDER_CONTROL}; border: 2px solid transparent; border-radius: 5px; min-height: 24px; min-width: 24px; }}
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
