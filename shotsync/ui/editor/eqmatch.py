"""The EQ Match window of the editor (as iZotope RX's EQ Match): the equalization of the target audio ranges
selected on the timeline. Its reference is the automatic one (the source audio around each range, audio/eq) or
one learnt from a selection (Learn); with an amount and a smoothing. It is heard while it is changed (the editor
plays it, and the box compares with and without it) and kept only with Apply."""

from __future__ import annotations

import math
import threading

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

from ...audio import eq
from ..i18n import T
from ..timeline import tc
from ..widgets import Segmented

REF, TGT, CURVE = "#e0b85a", "#3d8fd6", "#f2f2f2"


def _mean(spectra):
    spectra = [x for x in spectra if x is not None]
    if not spectra:
        return None
    return 10 * np.log10((10 ** (np.array(spectra, dtype=np.float64) / 10)).mean(axis=0))


def _level(x):
    """The spectrum moved so that its mean from 200 Hz to 5 kHz is 0 dB (the two drawn one over the other)."""
    if x is None:
        return None
    m = (eq.BANDS >= 200) & (eq.BANDS <= 5000)
    return np.asarray(x, np.float64) - float(np.mean(np.asarray(x)[m]))


class Spectrum(QWidget):
    """The reference (amber) and the selected ranges (blue), and the curve of the EQ (white, ±12 dB)."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(190)
        self.ref = self.tgt = self.curve = None

    def set_data(self, ref, tgt, curve) -> None:
        self.ref, self.tgt, self.curve = _level(ref), _level(tgt), None if curve is None else np.asarray(curve)
        self.update()

    def paintEvent(self, _e) -> None:
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        W, H = self.width(), self.height()
        L, R, Tp, B = 8, 48, 8, 20
        g.fillRect(self.rect(), QColor("#121418"))
        g.setFont(QFont("", 8))

        def fx(v):
            return L + (math.log10(v) - math.log10(20)) / 3 * (W - L - R)

        for v, txt in ((50, "50"), (100, "100"), (200, "200"), (500, "500"), (1000, "1k"), (2000, "2k"), (5000, "5k"),
                       (10000, "10k"), (20000, "20k")):  # fmt: skip
            x = fx(v)
            g.setPen(QPen(QColor("#22262d"), 1))
            g.drawLine(QPointF(x, Tp), QPointF(x, H - B))
            g.setPen(QColor("#6f7680"))
            g.drawText(QRectF(x - 20, H - B + 3, 40, 14), Qt.AlignCenter, txt)

        def fy_db(d):
            return Tp + (12 - d) / 24 * (H - Tp - B)

        for d in (12, 6, 0, -6, -12):
            y = fy_db(d)
            g.setPen(QPen(QColor("#3a404a" if d == 0 else "#2c313a"), 1))
            g.drawLine(QPointF(L, y), QPointF(W - R, y))
            g.setPen(QColor("#6f7680"))
            g.drawText(QRectF(W - R + 4, y - 7, R - 4, 14), Qt.AlignLeft | Qt.AlignVCenter, f"{d:+d} dB" if d else "0 dB")

        def fy(d):  # (the spectra: 30 dB above to 30 dB below their middle)
            return Tp + (30 - d) / 60 * (H - Tp - B)

        for arr, col, wdt, scale in ((self.ref, REF, 1.4, fy), (self.tgt, TGT, 1.4, fy), (self.curve, CURVE, 2.2, fy_db)):
            if arr is None:
                continue
            g.setPen(QPen(QColor(col), wdt))
            g.drawPolyline(QPolygonF([QPointF(fx(v), scale(float(np.clip(d, -60, 60)))) for v, d in zip(eq.BANDS, arr)]))
        g.end()


class EQMatchDialog(QDialog):
    _measured = Signal()  # (from the background: the spectrum of a selected range is known)

    def __init__(self, editor):
        super().__init__(editor)
        self.ed = editor
        self.setWindowTitle("EQ Match")
        self.setModal(False)
        self.resize(780, 470)
        self.mode = "auto" if editor.analysis.get("eq") else "learn"
        self.spectra = {}  # (a, b) of a target range -> its spectrum (None while it is measured)
        self.learnt_what = ""
        self._measured.connect(self.refresh, Qt.QueuedConnection)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 14)
        lay.setSpacing(10)
        self.what = QLabel()
        self.what.setProperty("muted", True)
        lay.addWidget(self.what)
        self.spectrum = Spectrum()
        lay.addWidget(self.spectrum, 1)
        leg = QHBoxLayout()
        for col, txt in ((REF, T("Reference")), (TGT, T("Selected ranges")), (CURVE, T("EQ curve"))):
            d = QLabel(f"<span style='color:{col}'>●</span> {txt}")
            d.setStyleSheet("font-size:12px; color:#c9ced6;")
            leg.addWidget(d)
        leg.addStretch(1)
        lay.addLayout(leg)
        r1 = QHBoxLayout()
        r1.addWidget(QLabel(T("Reference:")))
        self.modes = Segmented([("auto", T("Automatic (the source audio around)")), ("learn", T("Learnt"))], self.mode)
        self.modes.chosen.connect(self._mode)
        r1.addWidget(self.modes)
        self.learn_btn = QPushButton(T("Learn from the selection"))
        self.learn_btn.setToolTip(T("The spectrum of the selected source clip or target audio range becomes the reference"))
        self.learn_btn.clicked.connect(self.learn)
        r1.addWidget(self.learn_btn)
        self.learnt = QLabel()
        self.learnt.setProperty("muted", True)
        r1.addWidget(self.learnt)
        r1.addStretch(1)
        lay.addLayout(r1)
        r2 = QHBoxLayout()
        r2.addWidget(QLabel(T("Amount")))
        self.amount = QSlider(Qt.Horizontal)
        self.amount.setRange(0, 100)
        self.amount.setValue(100)
        self.amount.setFixedWidth(200)
        self.amount.valueChanged.connect(self.refresh)
        r2.addWidget(self.amount)
        self.amount_lab = QLabel()
        self.amount_lab.setFixedWidth(50)
        r2.addWidget(self.amount_lab)
        r2.addSpacing(12)
        r2.addWidget(QLabel(T("Smoothing")))
        self.smooth = QSlider(Qt.Horizontal)
        self.smooth.setRange(0, len(eq.SMOOTHINGS) - 1)
        self.smooth.setValue(next(i for i, (w, _n) in enumerate(eq.SMOOTHINGS) if w == eq.SMOOTHING))
        self.smooth.setFixedWidth(160)
        self.smooth.valueChanged.connect(self.refresh)
        r2.addWidget(self.smooth)
        self.smooth_lab = QLabel()
        self.smooth_lab.setFixedWidth(70)
        r2.addWidget(self.smooth_lab)
        r2.addStretch(1)
        lay.addLayout(r2)
        r3 = QHBoxLayout()
        self.listen = QCheckBox(T("Listen with the EQ (compare A/B)"))
        self.listen.setChecked(True)
        self.listen.toggled.connect(self.refresh)
        r3.addWidget(self.listen)
        r3.addStretch(1)
        self.remove_btn = QPushButton(T("Remove EQ"))
        self.remove_btn.clicked.connect(self.remove)
        r3.addWidget(self.remove_btn)
        self.apply_btn = QPushButton()
        self.apply_btn.setProperty("primary", True)
        self.apply_btn.clicked.connect(self.apply)
        r3.addWidget(self.apply_btn)
        lay.addLayout(r3)
        editor.timeline.selection_changed.connect(self.refresh)
        self.refresh()

    # --- what it works on

    def ranges(self) -> list:
        """The target audio ranges selected on the timeline."""
        m = self.ed.model
        items = m.sel_list() if len(m.sel_list()) > 1 else ([m.sel] if m.sel else [])
        return [q for q in items if q.kind == "gap" and q.track == "audio" and not q.blank and m.valid(q)]

    def _measure(self, ranges) -> None:
        """The spectra of the ranges not measured yet, in the background."""
        todo = [(g.a, g.b) for g in ranges if (g.a, g.b) not in self.spectra]
        if not todo:
            return
        for k in todo:
            self.spectra[k] = None
        track = int(self.ed.analysis.get("options", {}).get("target_track") or 0)

        def run():
            for a, b in todo:
                try:
                    self.spectra[(a, b)] = eq.measure_range(self.ed.target, track, a, b - a)
                except Exception:  # noqa: BLE001 (shown as not measured)
                    self.spectra[(a, b)] = None
                self._measured.emit()

        threading.Thread(target=run, daemon=True).start()

    def _width(self) -> int:
        return eq.SMOOTHINGS[self.smooth.value()][0]

    def _auto_curve(self, g, manual):
        """The automatic curve of a range (as the export makes it), by the amount."""
        a = self.ed.analysis
        opts = a.get("options", {})
        speed = float(a.get("audio_speed") or a.get("speed") or 1.0)
        ps = eq.load_profile(self.ed.source, int(opts.get("source_track") or 0), speed)
        pt = eq.load_profile(self.ed.target, int(opts.get("target_track") or 0), 1.0)
        prof = (ps, pt) if ps is not None and pt is not None else None
        r = next((x for x in self.ed.model.target_ranges() if abs(x[0] - g.a) < 1e-6 and abs(x[1] - g.b) < 1e-6), None)
        left, right, edge = (r[2], r[3], r[5]) if r else (None, None, False)
        return eq.range_curve(g.a, g.b, left[:3] if left else None, right[:3] if right else None, edge, a.get("eq"),
                              prof, speed, self.ed.keep_pitch, manual)  # fmt: skip

    def entries(self, ranges):
        """What Apply keeps for each range (None: the automatic one as the option says), or None if it is not ready."""
        amount = self.amount.value() / 100
        if self.mode == "auto":
            if not self.ed.analysis.get("eq"):
                return None
            if amount == 1.0 and self.ed.eq_auto:
                return [None] * len(ranges)
            return [{"amount": amount}] * len(ranges)
        if self.ed.eq_learnt is None:
            return None
        out = []
        for g in ranges:
            spec = self.spectra.get((g.a, g.b))
            c = eq.curve(self.ed.eq_learnt, spec, 1.0, self._width()) if spec is not None else None
            if c is None:
                return None
            out.append({"curve": [float(v) for v in c], "amount": amount})
        return out

    # --- the window drawn again, and what is heard

    def refresh(self, *_a) -> None:
        if not self.isVisible():
            return
        ranges = self.ranges()
        self._measure(ranges)
        n = len(ranges)
        self.what.setText(T("Select on the timeline one or more ranges with the target audio.") if not n else
                          T("1 range with the target audio selected") if n == 1 else
                          T("{0} ranges with the target audio selected", n))  # fmt: skip
        self.amount_lab.setText(f"{self.amount.value()} %")
        self.smooth_lab.setText(T(eq.SMOOTHINGS[self.smooth.value()][1]))
        self.smooth.setEnabled(self.mode == "learn")
        self.learnt.setText(self.learnt_what if self.mode == "learn" else
                            ("" if self.ed.analysis.get("eq") else T("analyse again for the automatic one")))  # fmt: skip
        tgt = _mean([self.spectra.get((g.a, g.b)) for g in ranges])
        amount = self.amount.value() / 100
        ref = curve = None
        if self.mode == "learn" and self.ed.eq_learnt is not None:
            ref = self.ed.eq_learnt
            curve = eq.curve(ref, tgt, amount, self._width()) if tgt is not None else None
        elif self.mode == "auto" and ranges and self.ed.analysis.get("eq"):
            curves = [self._auto_curve(g, {"amount": amount}) for g in ranges]
            curves = [c for c in curves if c is not None]
            curve = np.mean(curves, axis=0) if curves else None
            ref = None if tgt is None or curve is None else tgt + curve
        self.spectrum.set_data(ref, tgt, curve)
        entries = self.entries(ranges) if ranges else None
        self.apply_btn.setText(T("Apply to 1 range") if n == 1 else T("Apply to {0} ranges", n) if n else T("Apply"))
        self.apply_btn.setEnabled(bool(ranges) and entries is not None)
        self.remove_btn.setEnabled(bool(ranges))
        self._preview(ranges, entries)

    def _preview(self, ranges, entries) -> None:
        """The editor plays the selected ranges as they would be (or without EQ, to compare)."""
        if not ranges:
            new = {}
        elif not self.listen.isChecked():
            new = {(g.a, g.b): {"off": True} for g in ranges}
        elif entries is None:
            new = {}
        else:
            new = {(g.a, g.b): e for g, e in zip(ranges, entries)}
        if new != getattr(self.ed, "eq_preview", {}):
            self.ed.eq_preview = new
            self.ed.rebuild.start()

    def _mode(self, mode: str) -> None:
        self.mode = mode
        self.refresh()

    # --- the buttons

    def learn(self) -> None:
        """Learn: the spectrum of the selected source clip (as it sounds, with the pitch correction chosen) or
        target audio range becomes the reference."""
        m, ed = self.ed.model, self.ed
        s = m.sel
        if not s or not (s.kind == "clip" or (s.kind == "gap" and s.track == "audio" and not s.blank)):
            ed._message(T("Select a source clip or a range with the target audio to learn from."))
            return
        opts = ed.analysis.get("options", {})
        speed = float(ed.analysis.get("audio_speed") or ed.analysis.get("speed") or 1.0)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            if s.kind == "clip":
                G = m.group(s.obj)
                a, b, A = G["frags"][0]["start"], G["frags"][-1]["end"], G["frags"][0]["A"]
                spec = eq.measure_range(ed.source, int(opts.get("source_track") or 0), (a - A) / speed, b - a, speed,
                                        ed.keep_pitch)  # fmt: skip
                what = f"{T('Clip')} {m.group_index(s.obj) + 1}"
            else:
                a, b = s.a, s.b
                spec = eq.measure_range(ed.target, int(opts.get("target_track") or 0), a, b - a)
                what = T("Target audio")
        finally:
            QApplication.restoreOverrideCursor()
        if spec is None:
            ed._message(T("This fragment is silent or cannot be read: nothing was learnt."))
            return
        ed.eq_learnt = spec
        self.learnt_what = f"{what} · {tc(a, m.fps)} – {tc(b, m.fps)}"
        self.modes.choose("learn")
        self.mode = "learn"
        self.refresh()

    def apply(self) -> None:
        ranges = self.ranges()
        entries = self.entries(ranges)
        if not ranges or entries is None:
            return
        self.ed.eq_preview = {}
        self.ed._done(self.ed.model.set_gap_eq(ranges, entries))
        self.ed._after()
        self.refresh()

    def remove(self) -> None:
        ranges = self.ranges()
        if not ranges:
            return
        self.ed.eq_preview = {}
        self.ed._done(self.ed.model.set_gap_eq(ranges, [{"off": True}] * len(ranges)))
        self.ed._after()
        self.refresh()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.refresh()

    def closeEvent(self, e) -> None:
        if getattr(self.ed, "eq_preview", None):  # (what is heard goes back to what is kept)
            self.ed.eq_preview = {}
            self.ed.rebuild.start()
        super().closeEvent(e)
