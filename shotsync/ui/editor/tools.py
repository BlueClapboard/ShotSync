"""The controls of what is selected in the editor and its context menu (a part of EditorScreen)."""

from __future__ import annotations

import threading

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QWidget,
)

from .. import i18n, theme
from ..i18n import T
from ..timeline import tc


class EditorTools:
    """What can be done with the selection: the controls under the pictures, the context menu, the audio match and the gain window."""

    def _menu(self, it, t: float, gpos) -> None:
        m, tl = self.model, self.timeline
        menu = QMenu(self)

        def add(label, key, fn, ok=True):
            a = menu.addAction(T(label) + (f"\t{key}" if key else ""))
            a.setEnabled(bool(ok))
            a.triggered.connect(lambda _c=False: (fn(), self._after()))

        if it is None or it.kind == "marker":
            if it is not None:
                add("Delete marker", "Supr", lambda: self._op("remove"))
                menu.addSeparator()
            add("Add marker", "M", lambda: (setattr(m, "pos", t), m.add_marker(t)))
        else:
            row = tl.sel_row()
            locked = tl.locked(row)
            r = m.sel_range()
            fps = m.fps
            inside = bool(r) and r[0] + 0.5 / fps < m.pos < r[1] - 0.5 / fps
            items = m.sel_list()
            if len(items) > 1:
                lk = any(tl.locked("picture" if q.kind == "segment" else "source") for q in items)
                add("Audio gain…", "G", self.gain_dialog, any(q.kind in ("clip", "gap") for q in items) and not tl.locked("source"))
                ranges = [q for q in items if q.kind == "gap" and q.track == "audio" and not q.blank]
                if ranges:
                    self._eq_menu(menu, add, ranges, tl.locked("source"))
                menu.addSeparator()
                add("Delete (silence)", "Supr", lambda: self._op("remove"), not lk)
                add("Delete and close the gap", "Mayús+Supr", lambda: self._done(m.ripple_delete()), not lk)
            elif it.kind == "clip":
                G = m.group(it.obj)
                fi, fo = G["frags"][0].get("fade_in"), G["frags"][-1].get("fade_out")
                add("Split at the playhead", "Ctrl+K", lambda: self._op("split"), inside and not locked)
                menu.addSeparator()
                add("Remove fade in" if fi else "Fade in", "", lambda: self._op("fadetoggle", 0), not locked)
                add("Remove fade out" if fo else "Fade out", "", lambda: self._op("fadetoggle", 1), not locked)
                add("Remove fades", "", lambda: self._done(m.do(lambda: (m.set_fade("in", None), m.set_fade("out", None)))),
                    (fi is not None or fo is not None) and not locked)  # fmt: skip
                add("Audio gain…", "G", self.gain_dialog, not locked)
                add("Learn the equalization", "", lambda: self._eq_learn(it))
                mt = self.match  # (the waveform check of this clip, when it is done: its offset that fits best)
                res = (mt or {}).get("res") or {}
                dv = res.get("deviation") if mt and mt["obj"] is it.obj and not mt["pending"] and res.get("ok") else None
                if dv is not None and abs(dv * 1000) >= 0.5:
                    add(T("Fit to the waveform ({0} ms)", f"{dv * 1000:+.1f}"), "",
                        lambda g=mt["g"][2], v=dv: self._done(m.fit(g, v)), not locked)  # fmt: skip
                else:
                    add("Fit to the waveform", "", lambda: None, False)
                menu.addSeparator()
                add("Delete (silence)", "Supr", lambda: self._op("remove"), not locked)
                add("Use the target audio here", "", lambda: self._op("cliptarget"), not locked)
                add("Zoom to the clip", "F", tl.zoom_to_selection)
                menu.addSeparator()
                add("Delete and close the gap", "Mayús+Supr", lambda: self._done(m.ripple_delete()), not locked)
            elif it.kind == "segment":
                add("Split at the playhead", "Ctrl+K", lambda: self._op("split"), inside and not locked)
                menu.addSeparator()
                add("Source picture one frame earlier", "Alt+←", lambda: self._op("slip", -1), not locked)
                add("Source picture one frame later", "Alt+→", lambda: self._op("slip", 1), not locked)
                add("Zoom to the segment", "F", tl.zoom_to_selection)
                menu.addSeparator()
                add("Delete and close the gap", "Mayús+Supr", lambda: self._done(m.ripple_delete()), not locked)
                add("Delete", "Supr", lambda: self._op("remove"), not locked)
            elif it.kind == "xfade":
                b = m.xfade_of(it)
                self._curve_menu(menu, b, locked)
                menu.addSeparator()
                add("Hard cut (0 ms)", "Supr", lambda: self._op("xfset", 0), not locked and b and b["ms"] != 0)
                a = menu.addAction(f"{T('Automatic')} ({b['auto'] if b else ''} ms)")
                a.setEnabled(bool(not locked and b and b["user"]))
                a.triggered.connect(lambda _c=False: (self._op("xfauto"), self._after()))
            elif it.kind == "fade":
                self._curve_menu(menu, m.fade_of(it), locked)
                menu.addSeparator()
                add("Remove fade", "Supr", lambda: self._op("remove"), not locked)
            else:  # a range with nothing
                if it.track == "audio" and it.blank:
                    add("Use the target audio here", "", lambda: self._op("target"), not locked)
                    add("Put the source audio here", "", lambda: self._op("fill"), not locked)
                    menu.addSeparator()
                elif it.track == "audio":
                    add("Put the source audio here", "", lambda: self._op("fill"), not locked)
                    add("Leave in silence", "Supr", lambda: self._op("remove"), not locked)
                    add("Audio gain…", "G", self.gain_dialog, not locked)
                    menu.addSeparator()
                    add("Learn the equalization", "", lambda: self._eq_learn(it))
                    self._eq_menu(menu, add, [it], locked)
                    menu.addSeparator()
                add("Close the gap", "Mayús+Supr", lambda: self._done(m.ripple_delete()), not locked)
                add("Zoom to the gap", "F", tl.zoom_to_selection)
        menu.exec(gpos)

    # --- equalization (audio/eq: like iZotope RX's EQ Match) ----------------------------------------------

    def _eq_menu(self, menu, add, ranges: list, locked: bool) -> None:
        """The equalization of target audio ranges: the learnt one, the automatic one or none."""
        m = self.model
        now = [m.gap_eq(g) for g in ranges]
        learnt = self.eq_learnt is not None
        add("Apply the learnt equalization…", "", lambda: self._eq_apply(ranges), learnt and not locked)
        add("Automatic equalization", "", lambda: self._done(m.set_gap_eq(ranges, [None] * len(ranges))),
            any(e is not None for e in now) and not locked)  # fmt: skip
        add("No equalization", "", lambda: self._done(m.set_gap_eq(ranges, [{"off": True}] * len(ranges))),
            not all(e and e.get("off") for e in now) and not locked)  # fmt: skip

    def _eq_learn(self, it) -> None:
        """Learn the equalization: the spectrum of the selected clip (the source audio, as it sounds with the
        pitch correction chosen) or target audio range, to apply it to other ranges."""
        from PySide6.QtWidgets import QApplication

        from ...audio import eq

        m = self.model
        options = self.analysis.get("options", {})
        speed = float(self.analysis.get("audio_speed") or self.analysis.get("speed") or 1.0)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            if it.kind == "clip":
                G = m.group(it.obj)
                a, b, A = G["frags"][0]["start"], G["frags"][-1]["end"], G["frags"][0]["A"]
                spec = eq.measure_range(self.source, int(options.get("source_track") or 0), (a - A) / speed, b - a,
                                        speed, self.keep_pitch)  # fmt: skip
            else:
                spec = eq.measure_range(self.target, int(options.get("target_track") or 0), it.a, it.b - it.a)
        finally:
            QApplication.restoreOverrideCursor()
        if spec is None:
            self._message(T("This fragment is silent or cannot be read: nothing was learnt."))
            return
        self.eq_learnt = spec
        self._message(T("Equalization learnt: select one or more ranges with the target audio and choose «Apply the learnt equalization»."))

    def _eq_apply(self, ranges: list) -> None:
        """Apply the learnt equalization to target audio ranges, by an amount (0-100 %)."""
        from PySide6.QtWidgets import QApplication, QInputDialog

        from ...audio import eq

        if self.eq_learnt is None:
            return
        amount, ok = QInputDialog.getInt(self, T("Apply the learnt equalization"), T("Amount (%):"), 100, 0, 100, 5)
        if not ok:
            return
        options = self.analysis.get("options", {})
        entries = []
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for g in ranges:
                spec = eq.measure_range(self.target, int(options.get("target_track") or 0), g.a, g.b - g.a)
                c = eq.curve(self.eq_learnt, spec)
                entries.append({"curve": [float(v) for v in c], "amount": amount / 100} if c is not None else None)
        finally:
            QApplication.restoreOverrideCursor()
        if any(e is None for e in entries):
            self._message(T("Some ranges are silent or cannot be read: they keep their equalization."))
        keep = [(g, e) for g, e in zip(ranges, entries) if e is not None]
        if keep:
            self._done(self.model.set_gap_eq([g for g, _e in keep], [e for _g, e in keep]))
        self._after()

    def _eq_text(self, s) -> str:
        """The equalization of a target audio range, in the line under the pictures."""
        e = self.model.gap_eq(s)
        if e is None:
            return T("equalization: automatic") if self.eq_auto and self.analysis.get("eq") else T("equalization: none")
        if e.get("off"):
            return T("equalization: none")
        return T("equalization: learnt ({0} %)", f"{round(float(e.get('amount', 1)) * 100)}")

    def _shape_to_selection(self, kind: str) -> None:
        """A fade type double-clicked in the Effects panel: the selected fade or crossfade gets that shape."""
        s = self.model.sel
        if not s or s.kind not in ("fade", "xfade"):
            self._message(T("Select a fade or a crossfade first, or drag the type onto the timeline."))
            return
        self._op("curve", kind)
        self._after()

    def _curve_menu(self, menu, b, locked: bool) -> None:
        """The shapes of a fade or crossfade (audio/fadecurve), the one it has ticked."""
        from ...audio import fadecurve

        now = (b or {}).get("curve", fadecurve.DEFAULT)
        for kind in fadecurve.KINDS:
            a = menu.addAction(T(fadecurve.NAMES[kind]))
            a.setCheckable(True)
            a.setChecked(kind == now)
            a.setEnabled(bool(b) and not locked)
            a.triggered.connect(lambda _c=False, k=kind: (self._op("curve", k), self._after()))

    def _after(self) -> None:
        self._info()
        self.timeline.update()

    def _op(self, name: str, *args) -> None:
        if self.timeline.locked(self.timeline.sel_row()):
            self._message(T("The track is locked."))
            return
        self._done(self.model.op(name, *args))

    def _done(self, msg) -> None:
        self.timeline._done(msg)

    def _info(self) -> None:
        """What is selected, in a line (under the pictures)."""
        m, fps = self.model, self.model.fps
        s, items = m.sel, m.sel_list()
        if len(items) > 1:
            ns = sum(1 for q in items if q.kind == "segment")
            nc = sum(1 for q in items if q.kind == "clip")
            ng = len(items) - ns - nc
            def count(n, one, many):
                return T(one) if n == 1 else T(many, n)

            text = T("{0} items selected", len(items)) + (f" · {count(ns, '1 segment', '{0} segments')}" if ns else "") + \
                (f" · {count(nc, '1 audio clip', '{0} audio clips')}" if nc else "") + \
                (f" · {count(ng, '1 range with the target audio', '{0} ranges with the target audio')}" if ng else "")  # fmt: skip
        elif not s:
            text = ""
        elif s.kind == "segment":
            i = m.model["segments"].index(s.obj)
            a, b, off = m.d["segments"][i]
            seg = s.obj
            of, shots, conf, frames = seg["offset_frames"], seg.get("shots") or 0, seg.get("confidence") or 0, seg["a1"] - seg["a0"] + 1
            text = (f"{T('Segment')} {i + 1} · {tc(a, fps)} – {tc(b, fps)} · {T('offset')} {off:+.3f} s ({of:+g} {T('fr')}) · "
                    f"{T('{0} shots', shots)} · {T('{0} frames', frames)} · {T('confidence')} {float(conf):.2f}"
                    + (f" · {T('edited')}" if m.d["segments_edited"][i] else ""))  # fmt: skip
        elif s.kind == "clip":
            i = m.group_index(s.obj)
            a, b, kind, A = m.d["audio"][i]
            how = {"waveform": "validated by the waveform", "image": "picture only", "unverified": "unverified"}.get(kind, kind)
            G = m.groups[i]
            not_validated = sum(x["end"] - x["start"] for x in G["frags"] if x.get("measured") != "waveform") if len(G["frags"]) > 1 else 0
            info = self.data.get("audio_info") or []
            conf = info[i][0] if i < len(info) and info[i] else 0
            gain = m.d["audio_gain"][i]
            text = (f"{T('Audio clip')} · {tc(a, fps)} – {tc(b, fps)} · {T('offset')} {A * 1000:.2f} ms · {T(how)}"
                    + (f" ({T('{0} s not validated', f'{not_validated:.1f}')})" if not_validated else "")
                    + (f" · {T('reliability')} {float(conf):.1f}" if conf else "")
                    + (f" · {T('gain')} {gain:+g} dB" if gain else "")
                    + (f" · {T('edited')}" if m.d["audio_edited"][i] else ""))  # fmt: skip
        elif s.kind == "gap":
            what = ("Silence here" if s.blank else "Target audio here") if s.track == "audio" else "No synced picture here"
            gg = m.gap_gain(s) if s.track == "audio" and not s.blank else 0
            text = f"{T(what)} · {tc(s.a, fps)} – {tc(s.b, fps)} · {s.b - s.a:.2f} s"
            if s.track == "audio" and not s.blank and self.level_ref:
                text += " · " + self._level_text(s)
            elif gg:
                text += f" · {T('level over the automatic one')} {gg:+g} dB"
            if s.track == "audio" and not s.blank:
                text += " · " + self._eq_text(s)
        elif s.kind == "xfade":
            from ...audio import fadecurve

            b = m.xfade_of(s)
            text = (f"{T('Crossfade')} · {tc(b['t0'], fps)} · {b['ms']:g} ms"
                    + (f" · {T('automatic')}: {b['auto']} ms" if b.get("user") else f" ({T('automatic')})")
                    + f" · {T(fadecurve.NAMES[b.get('curve', fadecurve.DEFAULT)])}") if b else ""  # fmt: skip
        elif s.kind == "fade":
            from ...audio import fadecurve

            b = m.fade_of(s)
            text = (f"{T('Fade in' if s.key == 'in' else 'Fade out')} · {tc(b['t0'], fps)} · "
                    f"{round((b['t1'] - b['t0']) * 1000)} ms · {T(fadecurve.NAMES[b['curve']])}") if b else ""  # fmt: skip
        elif s.kind == "marker":
            text = f"{T('Clip marker' if s.clip else 'Marker')} · {tc(m.marker_t(s), fps)}" + (f" · {s.obj['text']}" if s.obj.get("text") else "")
        else:
            text = ""
        self.info.setText(text)
        self._buttons()
        self._measure_timer.start()
        self._tools()

    def _tools(self) -> None:
        """Above the timeline: only the text and colour of the selected marker (everything else is in the
        right-click menu and on the clips themselves). The waveform check of a clip goes next to the pitch."""
        lay = self.tools_lay
        while lay.count():
            w = lay.takeAt(0).widget()
            if w is not None:  # (hidden at once: deleteLater only removes it at the next pass of the event loop)
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self.inputs = {}
        m, s = self.model, self.model.sel
        items = m.sel_list()
        cur = [None]

        def group(tip=""):
            w = QWidget()
            if tip:
                w.setToolTip(T(tip))
            g = QHBoxLayout(w)
            g.setContentsMargins(0, 0, 0, 0)
            g.setSpacing(4)
            lay.addWidget(w)
            cur[0] = g
            return g

        def add(w):
            (cur[0] or group()).addWidget(w)

        def btn(text, fn, tip="", sel=False):
            b = QPushButton(text)
            b.setFocusPolicy(Qt.NoFocus)
            if tip:
                b.setToolTip(T(tip))
            if sel:
                b.setCheckable(True)
                b.setChecked(True)
            b.clicked.connect(lambda _c=False: (fn(), self._after()))
            add(b)
            return b

        def label(text):
            lab = QLabel(text)
            lab.setProperty("muted", True)
            lab.setContentsMargins(0, 0, 4, 0)
            add(lab)

        if s is not None and s.kind == "marker" and len(items) <= 1:
            group()
            label(f"{T('Clip marker' if s.clip else 'Marker')} {tc(m.marker_t(s), m.fps)}")
            box = QLineEdit(s.obj.get("text", ""))
            box.setPlaceholderText(T("Text of the marker"))
            box.setFixedWidth(220)

            def set_text():
                mk, text = s.obj, box.text()
                if text != mk.get("text", ""):
                    self._done(m.do(lambda: mk.__setitem__("text", text) if text else mk.pop("text", None)))
                self.timeline.setFocus()

            box.editingFinished.connect(set_text)
            self.inputs["marker"] = box
            add(box)
            for col in theme.MARKER_COLORS:
                sw = QPushButton()
                sw.setFixedSize(18, 18)
                sw.setFocusPolicy(Qt.NoFocus)
                chosen = (s.obj.get("color") or theme.MARKER_COLORS[0]) == col
                sw.setStyleSheet(f"QPushButton {{ background:{col}; border:2px solid {'#ffffff' if chosen else 'transparent'}; border-radius:9px; padding:0; min-height:14px; min-width:14px; }}")
                sw.setToolTip(T("Colour"))
                sw.clicked.connect(lambda _c=False, c=col: (self._done(m.do(lambda: s.obj.__setitem__("color", c))), self._tools()))
                add(sw)
            group()
            btn(T("Delete"), lambda: self._op("remove"), "Removes the marker (Delete)")
        self._match_controls()
        self.tools_box.updateGeometry()

    def _measure(self) -> None:
        """A moment after a clip is selected: how well its offset matches the waveform (in the background)."""
        m, s = self.model, self.model.sel
        if not s or s.kind != "clip" or len(m.sel_list()) > 1 or not m.group(s.obj):
            return
        G = m.group(s.obj)
        g = (G["frags"][0]["start"], G["frags"][-1]["end"], G["frags"][0]["A"])
        if self.match and self.match["obj"] is s.obj and self.match["g"] == g:
            return
        self.match = want = {"obj": s.obj, "g": g, "pending": True, "res": None}
        self._tools()

        def run():
            try:
                from ..editing import audio_match

                res = audio_match(self.analysis, self.source, self.target, g[0], g[1], g[2])
            except Exception:  # noqa: BLE001 (shown as not measured)
                res = {"ok": False}
            want["res"], want["pending"] = res, False
            self._match_ready.emit()

        threading.Thread(target=run, daemon=True).start()

    def _match_controls(self) -> None:
        """The waveform check of the selected clip, next to the pitch list (empty when there is none)."""
        mt, s, lab = self.match, self.model.sel, self.match_label
        if not mt or not s or mt["obj"] is not s.obj or len(self.model.sel_list()) > 1:
            lab.setText("")
            lab.hide()
            return
        res = mt["res"] or {}
        if mt["pending"]:
            text = T("Measuring the waveform…")
        elif not res.get("ok"):
            text = T("Too short to measure the waveform" if res.get("error") == "short" else "The waveform cannot be measured (analyse again to keep the audio)")
        elif res.get("deviation") is None:
            text = T("The waveform does not match clearly here")
        else:
            text = T("Waveform: deviation {0} ms · reliability {1}", f"{res['deviation'] * 1000:+.1f}", f"{res['reliability']:.1f}")
        lab.setText(text)
        lab.show()

    def _focus(self, key: str) -> None:
        box = self.inputs.get(key)
        if box:
            box.setFocus()
            box.selectAll()

    def _level_text(self, s) -> str:
        """The level of a target audio range: the automatic one, the one set here and the total."""
        lv = self.level_of(s.a, s.b)
        if lv is None:
            return T("level: calculating…")
        auto = lv["total"] - lv["user"]
        return T("automatic {0} dB · set here {1} dB · total {2} dB", f"{auto:+.1f}", f"{lv['user']:+.1f}", f"{lv['total']:+.1f}")

    def _gap_gain_dialog(self, gap) -> None:
        """The Audio gain window for a target audio range: its whole level (the automatic one and the one set
        here); what is changed goes to the one set here."""
        from ...playback.preview import GainDialog

        m = self.model
        if not self.level_ref:  # (an analysis from before the levels were measured)
            self._message(T("This analysis is from before the loudness was measured: analyse again to set the level of the target audio."))
            return
        lv = self.level_of(gap.a, gap.b)
        if lv is None:
            self._message(T("The level of this range is still being calculated: try again in a moment."))
            return
        auto = lv["total"] - lv["user"]
        text = {"title": T("Audio gain"), "set": T("Set gain to:"), "adjust": T("Adjust gain by:"),
                "max": T("Normalize max peak to:"), "all": T("Normalize all peaks to:"), "peak": T("Peak amplitude:"),
                "calc": T("Calculating…"), "ok": T("OK"), "cancel": T("Cancel"), "silence": T("silence"),
                "nopeak": T("could not be measured"), "comma": i18n.language() == "es"}  # fmt: skip
        a, b = gap.a, gap.b

        def done(r):
            if r.get("cancel") or not r.get("gains"):
                return
            s = m.sel
            if not s or s.kind != "gap" or abs(s.a - a) > 1e-6 or abs(s.b - b) > 1e-6:
                self._message(T("The clips changed meanwhile: nothing was done."))
                return
            self._done(m.op("gainset", float(r["gains"][0]) - auto))

        dlg = GainDialog(self, {"id": 1, "gains": [lv["total"]], "ranges": [[a, b]], "owner": [0], "source": self.target,
                                "target": self.target, "text": text}, done)  # fmt: skip
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.exec()
        self._after()

    def _gain_text(self) -> dict:
        return {"title": T("Audio gain"), "set": T("Set gain to:"), "adjust": T("Adjust gain by:"),
                "max": T("Normalize max peak to:"), "all": T("Normalize all peaks to:"), "peak": T("Peak amplitude:"),
                "calc": T("Calculating…"), "ok": T("OK"), "cancel": T("Cancel"), "silence": T("silence"),
                "nopeak": T("could not be measured"), "comma": i18n.language() == "es"}  # fmt: skip

    def _mixed_gain_dialog(self, clips: list, gaps: list) -> None:
        """The Audio gain window over source clips and ranges with the target audio at once: the clips by their
        gain, the ranges by their whole level (what changes goes to the level set here)."""
        from ...playback.preview import GainDialog

        m, tl = self.model, self.timeline
        if not self.level_ref:
            self._message(T("This analysis is from before the loudness was measured: analyse again to set the level of the target audio."))
            return
        levels = [self.level_of(g.a, g.b) for g in gaps]
        if any(lv is None for lv in levels):
            self._message(T("The level of this range is still being calculated: try again in a moment."))
            return
        firsts = [q.obj for q in clips]
        groups = [m.group(f) for f in firsts]
        gains = [float(G["frags"][0].get("gain_db") or 0) for G in groups] + [lv["total"] for lv in levels]
        autos = [lv["total"] - lv["user"] for lv in levels]
        w = tl.waves["source"]
        k = self.data.get("audio_speed", 1.0) / (w.speed or self.data.get("audio_speed", 1.0)) if w.mm is not None else 1.0
        ranges, owner, paths = [], [], []
        for i, G in enumerate(groups):
            for x in G["frags"]:
                ranges.append([(x["start"] - x["A"]) * k, (x["end"] - x["A"]) * k])
                owner.append(i)
                paths.append(self.source)
        for j, g in enumerate(gaps):
            ranges.append([g.a, g.b])
            owner.append(len(groups) + j)
            paths.append(self.target)

        def done(r):
            if r.get("cancel") or not r.get("gains"):
                return
            if not all(m.valid(q) for q in clips + gaps):
                self._message(T("The clips changed meanwhile: nothing was done."))
                return
            out = r["gains"]
            self._done(m.set_mixed_gains(firsts, out[: len(groups)], gaps, [v - a for v, a in zip(out[len(groups):], autos)]))
            if r.get("clamped"):
                self._message(T("Some clips needed more than ±20 dB: they were left at the limit."))

        dlg = GainDialog(self, {"id": 1, "gains": gains, "ranges": ranges, "owner": owner, "paths": paths,
                                "source": self.source, "target": self.target, "text": self._gain_text()}, done)  # fmt: skip
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.exec()
        self._after()

    def gain_dialog(self) -> None:
        """The Audio gain window (as in Premiere) for the selected source clips."""
        from ...playback.preview import GainDialog

        m, tl = self.model, self.timeline
        if tl.locked("source"):
            self._message(T("The track is locked."))
            return
        clips = [q for q in m.sel_list() if q.kind == "clip"]
        gaps = [q for q in m.sel_list() if q.kind == "gap"]
        if not clips:
            if gaps and len(gaps) > 1:
                self._mixed_gain_dialog([], gaps)
            elif m.sel and m.sel.kind == "gap" and m.sel.track == "audio" and not m.sel.blank:
                self._gap_gain_dialog(m.sel)
            return
        if gaps:
            self._mixed_gain_dialog(clips, gaps)
            return
        firsts = [q.obj for q in clips]
        groups = [m.group(f) for f in firsts]
        gains = [float(G["frags"][0].get("gain_db") or 0) for G in groups]
        w = tl.waves["source"]
        k = self.data.get("audio_speed", 1.0) / (w.speed or self.data.get("audio_speed", 1.0)) if w.mm is not None else 1.0
        ranges, owner = [], []
        for i, G in enumerate(groups):
            for x in G["frags"]:
                ranges.append([(x["start"] - x["A"]) * k, (x["end"] - x["A"]) * k])
                owner.append(i)
        text = {"title": T("Audio gain"), "set": T("Set gain to:"), "adjust": T("Adjust gain by:"),
                "max": T("Normalize max peak to:"), "all": T("Normalize all peaks to:"), "peak": T("Peak amplitude:"),
                "calc": T("Calculating…"), "ok": T("OK"), "cancel": T("Cancel"), "silence": T("silence"),
                "nopeak": T("could not be measured"), "comma": i18n.language() == "es"}  # fmt: skip

        def done(r):
            if r.get("cancel") or not r.get("gains"):
                return
            if not all(m.valid(q) for q in clips):
                self._message(T("The clips changed meanwhile: nothing was done."))
                return
            self._done(m.set_gains(firsts, r["gains"]))
            if r.get("clamped"):
                self._message(T("Some clips needed more than ±20 dB: they were left at the limit."))

        dlg = GainDialog(self, {"id": 1, "gains": gains, "ranges": ranges, "owner": owner, "source": self.source,
                                "target": self.target, "text": text}, done)  # fmt: skip
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.exec()
        self._after()
