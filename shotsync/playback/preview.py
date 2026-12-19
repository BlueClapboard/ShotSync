"""Windows of the program that the editor and the analysis view share: the preview window (it plays the synced
film from the original files with the player) and the Audio gain window of the editor."""

from __future__ import annotations

import json
import threading

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QRadioButton,
    QSizeGrip,
    QVBoxLayout,
    QWidget,
)

from .player import Player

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

    def open(self, d: dict, source: str, reference: str, t: float, keep_pitch: bool, silent_gaps: bool, language: str):
        key = (json.dumps(d, sort_keys=True), source, reference, silent_gaps, language)  # (its pitch: its own button)
        if key != self.key:  # another analysis or other options: a new player
            if self.player is not None:
                self.player.shutdown()
                self.player.setParent(None)
                self.player.deleteLater()
            self.player = Player(d, source, reference, keep_pitch, silent_gaps, language)
            self.inner.insertWidget(1, self.player, 1)
            self.key = key
        else:
            self.player.set_keep_pitch(keep_pitch)  # (it opens with the window's choice)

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
            self.player.shutdown()
            self.player.paused = True
        e.accept()

    def running(self) -> bool:
        return self.isVisible() and self.player is not None


def _pace(timer: QTimer, player) -> None:
    """The player's timer: every 4 ms while it plays (to feed the sound card and show the frames on time), only
    10 times a second paused (there is nothing to do: it waits for the next play without using processor)."""
    want = 100 if player.paused else 4
    if timer.interval() != want:
        timer.setInterval(want)


GAIN_STYLE = """
QDialog { background:#232323; }
QLabel, QRadioButton { color:#dddddd; font-size:13px; }
QRadioButton:disabled, QLabel:disabled { color:#777777; }
QDoubleSpinBox { background:#111111; color:#ffffff; border:1px solid #555555; border-radius:4px; padding:3px 6px; min-width:64px; }
QDoubleSpinBox:disabled { color:#666666; border-color:#3a3a3a; }
QDoubleSpinBox:focus { border:2px solid #ffffff; }
#note { color:#e0b050; font-size:12px; }
#ok { background:#2d8ceb; color:#ffffff; border:0; border-radius:15px; padding:6px 22px; }
#ok:hover { background:#4a9ef0; }
#cancel { background:transparent; color:#dddddd; border:1px solid #666666; border-radius:15px; padding:6px 18px; }
#cancel:hover { border-color:#999999; }
"""


class GainDialog(QDialog):
    """The editor's Audio gain window (as in Premiere), a window of the program so that it is above the viewer:
    set or adjust the gain of the selected source clips, or normalize the highest peak of all of them (the same
    change for all) or each one's peak. The peaks of the original audio are measured when it opens."""

    _peaks = Signal(list)

    def __init__(self, parent, c: dict, done):
        super().__init__(parent)
        self.c, self.done_cb, self.peaks = c, done, None
        tx = c.get("text", {})
        self.tx = tx
        self.setWindowTitle(tx.get("title", "Audio gain"))
        self.setModal(True)
        self.setStyleSheet(GAIN_STYLE)
        self.gains = [float(g) for g in c.get("gains", [])]
        grid, self.group, self.boxes, self.radios = QGridLayout(), QButtonGroup(self), {}, {}
        same = all(g == self.gains[0] for g in self.gains) if self.gains else True
        rows = (("set", tx.get("set", "Set gain to:"), self.gains[0] if same and self.gains else 0.0),
                ("adjust", tx.get("adjust", "Adjust gain by:"), 0.0), ("max", tx.get("max", "Normalize max peak to:"), 0.0),
                ("all", tx.get("all", "Normalize all peaks to:"), 0.0))  # fmt: skip
        for n, (key, label, val) in enumerate(rows):
            r, box = QRadioButton(label), QDoubleSpinBox()
            box.setRange(-96.0, 96.0)
            box.setDecimals(1)
            box.setSingleStep(0.5)
            box.setValue(val)
            box.setButtonSymbols(QDoubleSpinBox.NoButtons)
            box.installEventFilter(self)
            self.group.addButton(r)
            grid.addWidget(r, n, 0)
            grid.addWidget(box, n, 1)
            grid.addWidget(QLabel("dB"), n, 2)
            self.radios[key], self.boxes[key] = r, box
        self.radios["adjust"].setChecked(True)
        self.peak = QLabel(f"{tx.get('peak', 'Peak amplitude:')} {tx.get('calc', 'Calculating…')}")
        self.note = QLabel("")
        self.note.setObjectName("note")
        ok, cancel = QPushButton(tx.get("ok", "OK")), QPushButton(tx.get("cancel", "Cancel"))
        ok.setObjectName("ok")
        cancel.setObjectName("cancel")
        ok.setDefault(True)
        ok.clicked.connect(self._accept)
        cancel.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(ok)
        buttons.addWidget(cancel)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 18, 16)
        lay.addLayout(grid)
        lay.addSpacing(10)
        lay.addWidget(self.peak)
        lay.addWidget(self.note)
        lay.addLayout(buttons)
        self._enable()
        self._peaks.connect(self._got_peaks, Qt.QueuedConnection)
        threading.Thread(target=self._measure, daemon=True).start()
        self.rejected.connect(lambda: self.done_cb({"id": c.get("id"), "cancel": True}))
        QTimer.singleShot(0, lambda: (self.boxes["adjust"].setFocus(), self.boxes["adjust"].selectAll()))

    def eventFilter(self, obj, ev):  # a click in a box chooses its option
        from PySide6.QtCore import QEvent

        if ev.type() == QEvent.FocusIn:
            for k, b in self.boxes.items():
                if b is obj and self.radios[k].isEnabled():
                    self.radios[k].setChecked(True)
        return False

    def _enable(self) -> None:
        for k in ("max", "all"):
            self.radios[k].setEnabled(self.peaks is not None)
            self.boxes[k].setEnabled(self.peaks is not None)

    def _measure(self) -> None:
        try:
            from ..ui.data import clip_peaks

            ranges, paths = self.c.get("ranges", []), self.c.get("paths")
            if paths:  # (ranges of different videos: each one from its own)
                raw = [None] * len(ranges)
                for path in dict.fromkeys(paths):
                    idx = [i for i, p in enumerate(paths) if p == path]
                    for i, v in zip(idx, clip_peaks(path, self.c.get("reference", ""), [ranges[i] for i in idx])):
                        raw[i] = v
            else:
                raw = clip_peaks(self.c.get("source", ""), self.c.get("reference", ""), ranges)
            # (the source audio that clips, lowered as a whole: its peaks as they are then, dB per range)
            trims = self.c.get("trims") or [float(self.c.get("trim") or 0.0)] * len(raw)
            raw = [None if v is None else v + t for v, t in zip(raw, trims)]
        except Exception:  # noqa: BLE001 (shown as not measured)
            raw = None
        try:
            self._peaks.emit([raw])
        except RuntimeError:  # (the window was closed before the measuring ended: nobody to tell)
            pass

    def _got_peaks(self, box: list) -> None:
        raw = box[0]
        if raw is None:
            self.peak.setText(f"{self.tx.get('peak', 'Peak amplitude:')} {self.tx.get('nopeak', 'could not be measured')}")
            return
        per = [None] * len(self.gains)
        for p, i in zip(raw, self.c.get("owner", [])):
            if p is not None and 0 <= i < len(per):
                per[i] = p if per[i] is None else max(per[i], p)
        peaks = [None if p is None else round(p + g, 1) for p, g in zip(per, self.gains)]
        vals = [p for p in peaks if p is not None]
        if vals:
            self.peaks = peaks
            text = f"{max(vals):.1f} dB".replace(".", "," if self.tx.get("comma") else ".")
        else:
            text = self.tx.get("silence", "silence")
        self.peak.setText(f"{self.tx.get('peak', 'Peak amplitude:')} {text}")
        self._enable()

    def _accept(self) -> None:
        mode = next(k for k, r in self.radios.items() if r.isChecked())
        v = self.boxes[mode].value()
        if mode == "set":
            want = [v for _ in self.gains]
        elif mode == "adjust":
            want = [g + v for g in self.gains]
        elif self.peaks is None:
            return
        elif mode == "max":
            top = max(p for p in self.peaks if p is not None)
            want = [g + (v - top) for g in self.gains]
        else:
            want = [g if p is None else g + (v - p) for g, p in zip(self.gains, self.peaks)]
        out = [round(max(-20.0, min(20.0, g)), 1) for g in want]
        clamped = any(abs(g - o) > 0.05 for g, o in zip(want, out))
        self.done_cb({"id": self.c.get("id"), "gains": out, "clamped": clamped})
        self.blockSignals(True)  # (not a cancel)
        self.accept()
