"""The EQ Match window of the editor (as iZotope RX's EQ Match): the equalization of the reference audio ranges
selected on the timeline. Its profile is the automatic one (the source audio around each range, audio/eq) or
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

PROF, SEL, CURVE = "#e0b85a", "#3d8fd6", "#f2f2f2"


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
    """The profile (amber) and the selected ranges (blue), and the curve of the EQ (white, ±12 dB)."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(190)
        self.prof = self.sel = self.curve = self.applied = None

    def set_data(self, prof, sel, curve, applied=None) -> None:
        """applied: the curve the ranges have now (dashed); curve: the one the settings would give (solid)."""
        self.prof, self.sel, self.curve = _level(prof), _level(sel), None if curve is None else np.asarray(curve)
        self.applied = None if applied is None else np.asarray(applied)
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

        for arr, col, wdt, scale, style in ((self.prof, PROF, 1.4, fy, Qt.SolidLine), (self.sel, SEL, 1.4, fy, Qt.SolidLine),
                                            (self.applied, CURVE, 1.6, fy_db, Qt.DashLine),
                                            (self.curve, CURVE, 2.2, fy_db, Qt.SolidLine)):  # fmt: skip
            if arr is None:
                continue
            g.setPen(QPen(QColor(col), wdt, style))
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
        self.spectra = {}  # (a, b) of a reference range -> its spectrum (None while it is measured)
        self.clips = []  # the reference audio clips it works on (selected when it was opened)
        self.prev_tool = None  # the tool there was when it was opened
        self.learnt_what = ""
        self._measured.connect(self.refresh, Qt.QueuedConnection)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 14)
        lay.setSpacing(10)
        self.what = QLabel()
        self.what.setProperty("muted", True)
        lay.addWidget(self.what)
        self.status = QLabel()  # the EQ the selected ranges have now
        self.status.setStyleSheet("font-size:12px;")
        lay.addWidget(self.status)
        self.spectrum = Spectrum()
        lay.addWidget(self.spectrum, 1)
        leg = QHBoxLayout()
        for col, txt in ((PROF, T("Profile")), (SEL, T("Selected ranges")), (CURVE, T("EQ curve"))):
            d = QLabel(f"<span style='color:{col}'>●</span> {txt}")
            d.setStyleSheet("font-size:12px; color:#c9ced6;")
            leg.addWidget(d)
        leg.addStretch(1)
        lay.addLayout(leg)
        r1 = QHBoxLayout()
        r1.addWidget(QLabel(T("Profile:")))
        self.modes = Segmented([("auto", T("Automatic (the source audio around)")), ("learn", T("Learnt"))], self.mode)
        self.modes.chosen.connect(self._mode)
        r1.addWidget(self.modes)
        self.learn_btn = QPushButton(T("Learn from the selection"))
        self.learn_btn.setToolTip(T("The spectrum of the selected source clip or reference audio range becomes the profile"))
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

    @staticmethod
    def selected_clips(m) -> list:
        """The reference audio clips selected on the timeline."""
        items = m.sel_list() if len(m.sel_list()) > 1 else ([m.sel] if m.sel else [])
        return [q for q in items if q.kind == "gap" and q.track == "audio" and not q.blank and m.valid(q)]

    def start(self) -> None:
        """Opened: it keeps the reference audio clips selected now (to change them: close it, select others, open it
        again) and the Range tool is chosen, to mark the fragment to learn from; the tool there was comes back
        when it is closed."""
        tl = self.ed.timeline
        self.clips = self.selected_clips(self.ed.model)
        if self.prev_tool is None:
            self.prev_tool = tl.tool
        tl.set_tool("range")

    def ranges(self) -> list:
        """The reference audio clips the window works on (the ones selected when it was opened that still exist)."""
        m = self.ed.model
        return [q for q in self.clips if m.valid(q)]

    def _measure(self, ranges) -> None:
        """The spectra of the ranges not measured yet, in the background."""
        todo = [(g.a, g.b) for g in ranges if (g.a, g.b) not in self.spectra]
        if not todo:
            return
        for k in todo:
            self.spectra[k] = None
        track = int(self.ed.analysis.get("options", {}).get("reference_track") or 0)

        def run():
            for a, b in todo:
                try:
                    self.spectra[(a, b)] = eq.measure_range(self.ed.reference, track, a, b - a)
                except Exception:  # noqa: BLE001 (shown as not measured)
                    self.spectra[(a, b)] = None
                self._measured.emit()

        threading.Thread(target=run, daemon=True).start()

    def _width(self) -> int:
        return eq.SMOOTHINGS[self.smooth.value()][0]

    def _speed(self) -> float:
        a = self.ed.analysis
        return float(a.get("audio_speed") or a.get("speed") or 1.0)

    def _profiles(self):
        """The spectra of the two whole tracks kept by the analysis (in the reference's work folder), or None."""
        opts = self.ed.analysis.get("options", {})
        ps = eq.load_profile(self.ed.source, int(opts.get("source_track") or 0), self._speed(), self.ed.reference)
        pt = eq.load_profile(self.ed.reference, int(opts.get("reference_track") or 0), 1.0, self.ed.reference)
        return (ps, pt) if ps is not None and pt is not None else None

    def _sides(self, g):
        r = next((x for x in self.ed.model.reference_ranges() if abs(x[0] - g.a) < 1e-6 and abs(x[1] - g.b) < 1e-6), None)
        left, right, edge = (r[2], r[3], r[5]) if r else (None, None, False)
        return (left[:3] if left else None), (right[:3] if right else None), edge

    def _auto_curve(self, g, manual, auto=True):
        """The curve of a range as the export makes it: manual, what EQ Match set for it (None: the automatic one,
        if auto)."""
        left, right, edge = self._sides(g)
        return eq.range_curve(g.a, g.b, left, right, edge, self.ed.analysis.get("eq"), self._profiles(), self._speed(),
                              self.ed.keep_pitch, manual, auto)  # fmt: skip

    def _applied(self, g):
        """The curve the range has now (None: no equalization)."""
        return self._auto_curve(g, self.ed.model.gap_eq(g), self.ed.eq_auto)

    def _around(self, g):
        """The spectrum of the source audio around a range, as it sounds (what the automatic one compares with)."""
        prof = self._profiles()
        if prof is None:
            return None
        near = []
        for clip, side in zip(self._sides(g)[:2], ("left", "right")):
            if clip is None:
                continue
            s0, s1, A = clip
            c0, c1 = (max(s0, s1 - eq.CONTEXT), s1) if side == "left" else (s0, min(s1, s0 + eq.CONTEXT))
            if c1 - c0 >= 1.0:
                near.append((c0, c1, A))
        src, _ref = eq._shared(near, *prof)
        return None if src is None else eq.heard(src, self._speed(), self.ed.keep_pitch)

    def _describe(self, g) -> str:
        e = self.ed.model.gap_eq(g)
        if e is None:
            return T("automatic ({0} %)", "100") if self.ed.eq_auto and self.ed.analysis.get("eq") else T("no equalization")
        if e.get("off"):
            return T("no equalization")
        pct = f"{round(float(e.get('amount', 1)) * 100)}"
        return T("learnt ({0} %)", pct) if e.get("curve") is not None else T("automatic ({0} %)", pct)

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
        self.what.setText(T("Select on the timeline one or more ranges with the reference audio.") if not n else
                          T("1 range with the reference audio selected") if n == 1 else
                          T("{0} ranges with the reference audio selected", n))  # fmt: skip
        self.amount_lab.setText(f"{self.amount.value()} %")
        self.smooth_lab.setText(T(eq.SMOOTHINGS[self.smooth.value()][1]))
        self.smooth.setEnabled(self.mode == "learn")
        self.learnt.setText(self.learnt_what if self.mode == "learn" else
                            ("" if self.ed.analysis.get("eq") else T("analyse again for the automatic one")))  # fmt: skip
        sel = _mean([self.spectra.get((g.a, g.b)) for g in ranges])
        amount = self.amount.value() / 100
        prof = curve = None
        if self.mode == "learn" and self.ed.eq_learnt is not None:
            prof = self.ed.eq_learnt
            curve = eq.curve(prof, sel, amount, self._width()) if sel is not None else None
        elif self.mode == "auto" and ranges and self.ed.analysis.get("eq"):
            curves = [self._auto_curve(g, {"amount": amount}) for g in ranges]
            curves = [c for c in curves if c is not None]
            curve = np.mean(curves, axis=0) if curves else None
            prof = _mean([self._around(g) for g in ranges])
        applied = [self._applied(g) for g in ranges]
        has_eq = [c for c in applied if c is not None and np.abs(c).max() >= 0.05]
        self.spectrum.set_data(prof, sel, curve, np.mean(has_eq, axis=0) if has_eq else None)
        kinds = {self._describe(g) for g in ranges}
        if ranges:
            text = T("EQ of this range: {0}", next(iter(kinds))) if len(kinds) == 1 and n == 1 else \
                T("EQ of these ranges: {0}", next(iter(kinds))) if len(kinds) == 1 else T("EQ of these ranges: different ones")
            self.status.setText(text + ("   ·   " + T("dashed: the one it has; solid: with these settings") if has_eq else ""))
            self.status.setStyleSheet(f"font-size:12px; color:{PROF if has_eq else '#9aa1ad'};")
        else:
            self.status.setText("")
        self.remove_btn.setEnabled(bool(has_eq))
        if self.remove_btn.property("primary") != bool(has_eq):  # (blue while there is an EQ to remove)
            self.remove_btn.setProperty("primary", bool(has_eq))
            self.remove_btn.style().unpolish(self.remove_btn)
            self.remove_btn.style().polish(self.remove_btn)
        entries = self.entries(ranges) if ranges else None
        self.apply_btn.setText(T("Apply to 1 range") if n == 1 else T("Apply to {0} ranges", n) if n else T("Apply"))
        self.apply_btn.setEnabled(bool(ranges) and entries is not None)
        src = self._learn_source()
        self.learn_btn.setToolTip(T("Learn from: {0}", src[0]) if src else
                                  T("Select a fragment with the Range tool (R), a source clip or a range with the reference audio"))  # fmt: skip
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

    def _learn_source(self):
        """What Learn learns from: the fragment of the Range tool or, if there is none, the selected source clip or
        reference audio range. (text, [(kind, start, end, A)]) or None; kind "source" (plays at offset A) or
        "reference"."""
        m, tl = self.ed.model, self.ed.timeline
        fps = m.fps
        if tl.range_sel:
            row, a, b = tl.range_sel
            if row == "reference":
                return f"{T('Range')} A2 · {tc(a, fps)} – {tc(b, fps)}", [("reference", a, b, 0.0)]
            parts = []
            for c0, c1, _mm, A, *_r in m.d["audio"]:
                lo, hi = max(a, c0), min(b, c1)
                if hi - lo > 0.05:
                    parts.append(("source", lo, hi, A))
            for p0, p1, blank in m.d["a1gaps"]:
                lo, hi = max(a, p0), min(b, p1)
                if not blank and hi - lo > 0.05:
                    parts.append(("reference", lo, hi, 0.0))
            return (f"{T('Range')} A1 · {tc(a, fps)} – {tc(b, fps)}", parts) if parts else None
        s = m.sel
        if s and s.kind == "clip":
            G = m.group(s.obj)
            a, b, A = G["frags"][0]["start"], G["frags"][-1]["end"], G["frags"][0]["A"]
            return f"{T('Clip')} {m.group_index(s.obj) + 1} · {tc(a, fps)} – {tc(b, fps)}", [("source", a, b, A)]
        if s and s.kind == "gap" and s.track == "audio" and not s.blank:
            return f"{T('Reference audio')} · {tc(s.a, fps)} – {tc(s.b, fps)}", [("reference", s.a, s.b, 0.0)]
        return None

    def learn(self) -> None:
        """Learn: the spectrum of the fragment of the Range tool (A1 as it sounds, with the pitch correction
        chosen, or A2), or of the selected source clip or reference audio range, becomes the profile."""
        ed = self.ed
        src = self._learn_source()
        if src is None:
            ed._message(T("Select a fragment with the Range tool (R), a source clip or a range with the reference audio."))
            return
        what, parts = src
        opts = ed.analysis.get("options", {})
        speed = self._speed()
        spectra, weights = [], []
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for kind, a, b, A in parts:
                if kind == "source":
                    x = eq.measure_range(ed.source, int(opts.get("source_track") or 0), (a - A) / speed, b - a, speed,
                                         ed.keep_pitch)  # fmt: skip
                else:
                    x = eq.measure_range(ed.reference, int(opts.get("reference_track") or 0), a, b - a)
                if x is not None:
                    spectra.append(10 ** (np.asarray(x) / 10) * (b - a))
                    weights.append(b - a)
        finally:
            QApplication.restoreOverrideCursor()
        if not spectra:
            ed._message(T("This fragment is silent or cannot be read: nothing was learnt."))
            return
        ed.eq_learnt = 10 * np.log10(np.sum(spectra, axis=0) / sum(weights))
        self.learnt_what = what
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
        tl = self.ed.timeline
        tl.range_sel = None
        if tl.tool == "range" and self.prev_tool:  # (the tool there was, unless another one was chosen meanwhile)
            tl.set_tool(self.prev_tool)
        self.prev_tool = None
        tl.update()
        super().closeEvent(e)
        self.ed._eq_button()
