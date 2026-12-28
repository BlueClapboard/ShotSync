"""The parts of the editor screen and how they are laid out (a part of EditorScreen)."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from .. import icons, prefs, theme
from ..i18n import T
from ..timeline import ZoomBar
from ..widgets import Segmented, svg_icon
from .widgets import MODES, Meters, parse_tc, swatch


class EditorLayout:
    """How the editor screen is built: the top bar, the view bar, the timeline panel with its tools and corner."""

    def _top_bar(self):
        """← Back, the title, what is selected (on the right), undo, redo, Save."""
        bar = QHBoxLayout()
        bar.setSpacing(16)
        back = QPushButton(T("← Back"))
        back.setFocusPolicy(Qt.NoFocus)
        back.setToolTip("Esc")
        back.clicked.connect(self.go_back)
        bar.addWidget(back)
        title = QLabel(f"<b style='font-size:15px'>{T('Editor')}</b>&nbsp;&nbsp;<span style='color:{theme.MUTED}; font-size:13px'>"
                       f"{self.reference.replace(chr(92), '/').split('/')[-1]}</span>")  # fmt: skip
        title.setTextFormat(Qt.RichText)
        bar.addWidget(title)
        self.dirty_label = QLabel(T("• Unsaved changes"))
        self.dirty_label.setStyleSheet("color:#e0b85a; font-size:12.5px;")
        self.dirty_label.hide()
        bar.addWidget(self.dirty_label)
        self.info = QLabel()
        self.info.setStyleSheet("color:#c9ced6; font-size:12.5px;")
        self.info.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.info.setMinimumWidth(40)  # a long text is cut, it never widens the window
        self.info.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        bar.addWidget(self.info, 1)
        self.undo_btn, self.redo_btn = QPushButton("↶"), QPushButton("↷")
        for b, tip, key in ((self.undo_btn, "Undo (Ctrl+Z)", "undo"), (self.redo_btn, "Redo (Ctrl+Y)", "redo")):
            b.setFocusPolicy(Qt.NoFocus)
            b.setStyleSheet("padding:4px 10px; font-size:15px; min-height:22px;")
            b.setToolTip(T(tip))
            b.clicked.connect(lambda _c=False, k=key: self._key_edit(k))
            bar.addWidget(b)
        self.save_btn = QPushButton(T("Save"))
        self.save_btn.setProperty("primary", True)
        self.save_btn.setFocusPolicy(Qt.NoFocus)
        self.save_btn.setToolTip(T("Saves the changes made in the editor to the analysis (a copy of the original is kept)"))
        self.save_btn.clicked.connect(self.save)
        bar.addWidget(self.save_btn)
        return bar

    def _view_bar(self):
        """how the two pictures are shown, and the time of each one."""
        bar = QHBoxLayout()
        bar.setSpacing(16)
        self.modes = Segmented([(k, T(label)) for k, label in MODES], self.mode)
        for k, tip in (("pip", "The reference picture with the source in a corner: drag it to move it, drag its top left corner to resize it"),
                       ("wipe", "Source on the left, reference on the right: drag the line"),
                       ("diff", "What changes between the two pictures is light; what matches is black")):  # fmt: skip
            self.modes.buttons[k].setToolTip(T(tip))
        self.modes.chosen.connect(self._set_mode)
        bar.addWidget(self.modes)
        self.alpha_box = QWidget()
        al = QHBoxLayout(self.alpha_box)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(8)
        lab = QLabel(T("Source"))
        lab.setStyleSheet(f"color:{theme.MUTED}; font-size:12.5px;")
        al.addWidget(lab)
        self.alpha_slider = QSlider(Qt.Horizontal)
        self.alpha_slider.setRange(0, 100)
        self.alpha_slider.setValue(int(self.alpha * 100))
        self.alpha_slider.setFixedWidth(140)
        self.alpha_slider.setFocusPolicy(Qt.NoFocus)
        self.alpha_slider.valueChanged.connect(lambda v: self._set_alpha(v / 100))
        al.addWidget(self.alpha_slider)
        self.alpha_box.setVisible(self.mode == "overlay")
        bar.addWidget(self.alpha_box)
        bar.addStretch(1)
        # the window's "Pitch of the source audio": the same choice, changed here or there
        self.pitch_box = QComboBox()
        self.pitch_box.addItem(T("With pitch correction"), True)
        self.pitch_box.addItem(T("Without pitch correction"), False)
        self.pitch_box.setCurrentIndex(0 if self.keep_pitch else 1)
        self.pitch_box.setFocusPolicy(Qt.NoFocus)
        self.pitch_box.setToolTip(T("Pitch of the source audio when its speed is changed (the same option as in the main window and the export)"))
        self.pitch_box.activated.connect(lambda _i: self.set_keep_pitch(self.pitch_box.currentData(), emit=True))
        # the sync of the source audio of the whole film: Original / Waveform (editmodel.set_sync)
        self.sync_box = QComboBox()
        self.sync_box.setFocusPolicy(Qt.NoFocus)
        self.sync_box.activated.connect(lambda _i: self._set_sync(self.sync_box.currentData()))
        # (placed above the timeline, left of the "?": see EditorScreen)
        self.times = QLabel()
        self.times.setTextFormat(Qt.RichText)
        self.times.setStyleSheet(f"color:{theme.MUTED}; font-size:12.5px;")
        bar.addWidget(self.times)
        return bar

    def _shortcuts_button(self) -> QPushButton:
        """Keyboard shortcuts: a window with what each key does, by groups, only to read (editor/shortcuts)."""
        b = QPushButton(T("Keyboard shortcuts"))
        b.setFocusPolicy(Qt.NoFocus)
        b.clicked.connect(self._show_shortcuts)
        self.shortcuts_window = None
        return b

    def _show_shortcuts(self) -> None:
        from .shortcuts import ShortcutsWindow

        if self.shortcuts_window is None:
            self.shortcuts_window = ShortcutsWindow(self)
        self.shortcuts_window.show()
        self.shortcuts_window.raise_()
        self.shortcuts_window.activateWindow()

    def _timeline_panel(self) -> QWidget:
        """the tool column, the timeline with its corner (the playhead time, snap), the zoom bar,
        the level meters on the right and the legend."""
        panel = QFrame()
        panel.setObjectName("edview")
        panel.setStyleSheet("QFrame#edview { background:#1b1b1b; border:1px solid #2a2a2a; border-radius:10px; }")
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(10, 8, 10, 4)
        pl.setSpacing(0)
        row = QHBoxLayout()
        row.setSpacing(6)
        col = QVBoxLayout()
        col.setContentsMargins(0, 2, 0, 0)
        col.setSpacing(4)
        self.tool_buttons = {}
        for tool, tip, svg in icons.TOOLS:
            b = QPushButton()
            b.setCheckable(True)
            b.setFixedSize(30, 28)
            b.setFocusPolicy(Qt.NoFocus)
            size = 19 if tool == "cut" else 16
            b.setIcon(svg_icon(svg, size, "#cfcfcf", "#ffffff"))
            b.setIconSize(QSize(size, size))
            b.setToolTip(T(tip))
            b.setStyleSheet("QPushButton { background:#262626; border:1px solid #333333; border-radius:5px; padding:0; min-height:26px; min-width:28px; }"
                            "QPushButton:hover:!checked { background:#2e2e2e; }"
                            "QPushButton:checked { background:#2d8ceb; border-color:#2d8ceb; }")  # fmt: skip
            b.clicked.connect(lambda _c=False, t=tool: (self.timeline.set_tool(t), self.timeline.setFocus()))
            col.addWidget(b)
            self.tool_buttons[tool] = b
        col.addStretch(1)
        row.addLayout(col)
        from .effects import EffectsPanel

        self.effects = EffectsPanel(self._shape_to_selection, self._open_eq_match, self._forced_button)  # (the fade types, dragged to the timeline)
        row.addWidget(self.effects)
        from .widgets import TimelineArea

        main = QVBoxLayout()
        main.setSpacing(0)
        content = QWidget()  # (the tracks and the level meters beside them, in a panel that scrolls: TimelineArea)
        cl = QHBoxLayout(content)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(6)
        cl.addWidget(self.timeline, 1, Qt.AlignTop)
        self.meters = Meters(self.timeline)
        cl.addWidget(self.meters, 0, Qt.AlignTop)
        self.timeline_area = TimelineArea(content, self.timeline)
        main.addWidget(self.timeline_area)
        zl = QHBoxLayout()
        zl.setContentsMargins(0, 0, 0, 0)
        zl.addWidget(ZoomBar(self.timeline), 1)
        self.meters.twin = QWidget()  # (the zoom bar ends where the tracks end)
        zl.addWidget(self.meters.twin)
        main.addLayout(zl)
        self.meters._resize()
        self.timeline.on_heights = lambda: (self.meters._resize(), self.timeline_area.updateGeometry())
        row.addLayout(main, 1)
        pl.addLayout(row)
        # the corner of the timeline: the time of the playhead (type a time + Enter) and snap
        corner = QWidget(self.timeline)
        corner.setGeometry(0, 0, theme.LABEL_WIDTH, 26)
        corner.setStyleSheet("background:#1d1d1d;")
        cl = QHBoxLayout(corner)
        cl.setContentsMargins(2, 0, 0, 0)
        cl.setSpacing(4)
        self.tc_box = QLineEdit()
        self.tc_box.setFixedWidth(104)
        self.tc_box.setToolTip(T("Playhead position: type a time and press Enter"))
        self.tc_box.setStyleSheet("QLineEdit { background:transparent; border:1px solid transparent; border-radius:4px; color:#2d8ceb;"
                                  " font-size:16px; font-weight:500; padding:1px 4px; min-height:0; }"
                                  "QLineEdit:hover { border-color:#333333; }"
                                  "QLineEdit:focus { background:#111111; border-color:#2d8ceb; }")  # fmt: skip
        self.tc_box.returnPressed.connect(self._tc_typed)
        cl.addWidget(self.tc_box)
        self.snap_btn = QPushButton()
        self.snap_btn.setCheckable(True)
        self.snap_btn.setFixedSize(26, 22)
        self.snap_btn.setFocusPolicy(Qt.NoFocus)
        self.snap_btn.setIcon(svg_icon(icons.SNAP, 14, "#8a8a8a", "#2d8ceb"))
        self.snap_btn.setIconSize(QSize(14, 14))
        self.snap_btn.setToolTip(T(icons.SNAP_TIP))
        self.snap_btn.setStyleSheet("QPushButton { background:transparent; border:1px solid #444444; border-radius:4px; padding:0; min-height:20px; min-width:24px; }"
                                    "QPushButton:checked { border-color:#2d8ceb; }")  # fmt: skip
        self.snap_btn.clicked.connect(self._toggle_snap)
        cl.addWidget(self.snap_btn)
        self.units_btn = QPushButton()
        self.units_btn.setCheckable(True)
        self.units_btn.setFixedSize(26, 22)
        self.units_btn.setFocusPolicy(Qt.NoFocus)
        self.units_btn.setIcon(svg_icon(icons.AUDIO_UNITS, 14, "#8a8a8a", "#2d8ceb"))
        self.units_btn.setIconSize(QSize(14, 14))
        self.units_btn.setToolTip(T(icons.AUDIO_UNITS_TIP))
        self.units_btn.setStyleSheet(self.snap_btn.styleSheet())
        self.units_btn.clicked.connect(self._toggle_units)
        cl.addWidget(self.units_btn)
        cl.addStretch(1)
        legend = QHBoxLayout()
        legend.setContentsMargins(204 - 10, 8, 0, 6)
        legend.setSpacing(14)
        for key, text in (("ok", "Synced (by the picture or the sound)"), ("srcaudio", "Source audio unchecked"), ("referenceaudio", "Reference audio"),
                          ("unverified", "Unchecked (neither picture nor sound)"), ("diff", "Edit difference"), ("edited", "Edited")):  # fmt: skip
            legend.addWidget(swatch(key, T(text)))
        legend.addStretch(1)
        pl.addLayout(legend)
        self.timeline.audio_units = prefs.settings().value("editor/audio_units", "false") in (True, "true")
        self.model.sample_units = self.timeline.audio_units
        self._tc_font()
        self._tool_state()
        return panel

    def _tool_state(self) -> None:
        """The tool column and the snap button as the timeline has them (also after a key: V, C, S…)."""
        for t, b in self.tool_buttons.items():
            b.setChecked(self.timeline.tool == t)
        self.snap_btn.setChecked(self.timeline.snap)
        self.units_btn.setChecked(self.timeline.audio_units)

    def _toggle_snap(self) -> None:
        self.timeline.snap = not self.timeline.snap
        self._tool_state()
        self.toast.show_text(T("Snap on" if self.timeline.snap else "Snap off"))
        self.timeline.setFocus()

    def _tc_font(self) -> None:
        """The time in the corner: smaller in the audio units, where it carries five digits of samples."""
        css = self.tc_box.styleSheet()
        size = "font-size:12px" if self.timeline.audio_units else "font-size:16px"
        self.tc_box.setStyleSheet(css.replace("font-size:16px", size).replace("font-size:12px", size))

    def _toggle_units(self) -> None:
        self.timeline.audio_units = not self.timeline.audio_units
        self.model.sample_units = self.timeline.audio_units
        prefs.settings().setValue("editor/audio_units", "true" if self.timeline.audio_units else "false")
        self._tc_font()
        self._times()
        self._tool_state()
        self.toast.show_text(T("Audio units: the audio moves by samples" if self.timeline.audio_units
                               else "Video units: everything moves by frames"))  # fmt: skip
        self.timeline.setFocus()

    def _tc_typed(self) -> None:
        t = parse_tc(self.tc_box.text(), self.model.fps, self.timeline.audio_units)
        if t is not None:
            self.timeline._go(max(0.0, min(self.model.duration, t)))
        self.timeline.setFocus()
