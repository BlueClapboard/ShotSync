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
                add("Audio gain…", "G", self.gain_dialog, any(q.kind == "clip" for q in items) and not tl.locked("source"))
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
                add("Length…", "", lambda: self._focus("xfade"), not locked)
                add("Hard cut (0 ms)", "Supr", lambda: self._op("xfset", 0), not locked and b and b["ms"] != 0)
                a = menu.addAction(f"{T('Automatic')} ({b['auto'] if b else ''} ms)")
                a.setEnabled(bool(not locked and b and b["user"]))
                a.triggered.connect(lambda _c=False: (self._op("xfauto"), self._after()))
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
                add("Close the gap", "Mayús+Supr", lambda: self._done(m.ripple_delete()), not locked)
                add("Zoom to the gap", "F", tl.zoom_to_selection)
        menu.exec(gpos)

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
            text = T("{0} items selected", len(items)) + (f" · {T('{0} segments', ns)}" if ns else "") + \
                (f" · {T('{0} audio clips', len(items) - ns)}" if len(items) - ns else "")  # fmt: skip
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
        elif s.kind == "xfade":
            b = m.xfade_of(s)
            text = (f"{T('Crossfade')} · {tc(b['t0'], fps)} · {b['ms']:g} ms"
                    + (f" · {T('automatic')}: {b['auto']} ms" if b.get("user") else f" ({T('automatic')})")) if b else ""  # fmt: skip
        elif s.kind == "marker":
            text = f"{T('Clip marker' if s.clip else 'Marker')} · {tc(m.marker_t(s), fps)}" + (f" · {s.obj['text']}" if s.obj.get("text") else "")
        else:
            text = ""
        self.info.setText(text)
        self._buttons()
        self._measure_timer.start()
        self._tools()

    def _tools(self) -> None:
        """The controls of what is selected: groups of a label and its buttons that wrap onto the next
        line when they do not fit, and a hint in grey."""
        lay = self.tools_lay
        while lay.count():
            w = lay.takeAt(0).widget()
            if w is not None:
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

        def hint(text):
            lab = QLabel(T(text))
            lab.setProperty("muted", True)
            lay.addWidget(lab)
            cur[0] = None

        def number(key, value, width, lo, hi, on_set, empty=False):
            box = QLineEdit("" if value is None or value == "" else f"{value:g}")
            box.setFixedWidth(width)
            if empty:
                box.setPlaceholderText("auto")

            def commit():
                text = box.text().strip().replace(",", ".")
                if text == "" and empty:
                    on_set(None)
                    return
                try:
                    v = float(text)
                except ValueError:
                    return
                on_set(max(lo, min(hi, v)))

            box.editingFinished.connect(lambda: (commit(), self.timeline.setFocus(), self._after()))
            self.inputs[key] = box
            add(box)
            return box

        def gain_controls(text, value):  #
            group()
            label(T(text))
            btn("−1 dB", lambda: self._op("gain", -1), "Ctrl+−")
            number("gain", value, 58, -20, 20, lambda v: self._op("gainset", v))
            label("dB")
            btn("+1 dB", lambda: self._op("gain", 1), "Ctrl++")
            btn("0 dB", lambda: self._op("gainset", 0), "Back to the original level")

        if len(items) > 1:
            clips = [q for q in items if q.kind == "clip"]
            if clips:
                gs = [float(m.group(q.obj)["frags"][0].get("gain_db") or 0) for q in clips]
                gain_controls("Gain of the selected clips", gs[0] if all(g == gs[0] for g in gs) else None)
            group()
            btn(T("Delete"), lambda: self._op("remove"), "Removes everything selected (Delete)")
            btn(T("Ripple delete"), lambda: self._done(m.ripple_delete()), "Removes everything selected and closes the gaps (Shift+Delete)")
            hint("Shift or Ctrl + click adds or takes out an item. Ctrl+Shift+A: select nothing.")
        elif s is not None and s.kind == "marker":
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
        elif s is None:
            hint("Click a segment, an audio clip or a gap to edit it; drag their edges to move them.")
        elif s.kind == "segment":
            group()
            label(T("Picture offset"))
            btn(f"−1 {T('fr')}", lambda: self._op("slip", -1), "The source picture one frame earlier (Alt+←)")
            btn(f"+1 {T('fr')}", lambda: self._op("slip", 1), "The source picture one frame later (Alt+→)")
            group()
            btn(T("Split"), lambda: self._op("split"), "Splits the segment at the playhead (Ctrl+K)")
            btn(T("Delete"), lambda: self._op("remove"), "Removes the segment: there, no source picture (Delete)")
        elif s.kind == "clip":
            i = m.group_index(s.obj)
            f = 1 / m.fps
            group()
            label(T("Audio offset"))
            for text, sec, tip in ((f"−1 {T('fr')}", -f, "Alt+←"), ("−10 ms", -0.01, ""), ("−1 ms", -0.001, ""),
                                   (f"−1 {T('smp')}", -1 / 48000, "One audio sample earlier (1/48000 s)"),
                                   (f"+1 {T('smp')}", 1 / 48000, "One audio sample later (1/48000 s)"), ("+1 ms", 0.001, ""),
                                   ("+10 ms", 0.01, ""), (f"+1 {T('fr')}", f, "Alt+→")):  # fmt: skip
                btn(text, lambda v=sec: self._op("shift", v), tip)
            gain_controls("Gain", m.d["audio_gain"][i])
            G = m.group(s.obj)
            fi, fo = G["frags"][0].get("fade_in"), G["frags"][-1].get("fade_out")
            group("Crossfade at the start and at the end of the clip, in ms; empty: the usual one")
            label(T("Fades"))
            label(T("in"))
            number("fade_in", fi, 62, 0, 5000, lambda v: self._done(m.op("fade", "in", v)), empty=True)
            label(T("out"))
            number("fade_out", fo, 62, 0, 5000, lambda v: self._done(m.op("fade", "out", v)), empty=True)
            label("ms")
            btn(T("Fade in"), lambda: self._op("fadetoggle", 0),
                "Removes the fade in" if fi else "A fade in of 500 ms (or drag the handle at the top left corner of the clip)", sel=bool(fi))  # fmt: skip
            btn(T("Fade out"), lambda: self._op("fadetoggle", 1),
                "Removes the fade out" if fo else "A fade out of 500 ms (or drag the handle at the top right corner of the clip)", sel=bool(fo))  # fmt: skip
            group()
            btn(T("Split"), lambda: self._op("split"), "Splits the clip at the playhead (Ctrl+K)")
            btn(T("Delete"), lambda: self._op("remove"), "Removes the clip: there, silence (Delete)")
            btn(T("Use the target audio"), lambda: self._op("cliptarget"), "Removes the clip: there, the target audio plays")
            group()
            cur[0].setSpacing(8)
            self._match_controls(add, btn)
        elif s.kind == "xfade":
            b = m.xfade_of(s)
            if b:
                group("Length of the crossfade at this cut, in ms (it starts at the cut)")
                label(T("Crossfade"))
                number("xfade", b["ms"], 62, 0, b["max"], lambda v: self._op("xfset", v))
                label("ms")
                group()
                btn(T("Hard cut"), lambda: self._op("xfset", 0), "No crossfade at this cut (Delete)")
                btn(f"{T('Automatic')} ({b['auto']} ms)", lambda: self._op("xfauto"), "Back to the usual crossfade")
                hint("Drag the box to change its length.")
        elif s.kind == "gap" and s.track == "audio" and s.blank:
            group()
            btn(T("Use the target audio"), lambda: self._op("target"), "The target audio plays in this range again")
            btn(T("Use the source audio"), lambda: self._op("fill"), "Fills this range with the source audio, at the offset of the nearest clip")
            hint("Silence: nothing plays here.")
        elif s.kind == "gap" and s.track == "audio":
            gain_controls("Level over the automatic one", m.gap_gain(s))
            if self.level_ref:
                label(self._level_text(s))
            group()
            btn(T("Use the source audio"), lambda: self._op("fill"), "Fills this range with the source audio, at the offset of the nearest clip")
            btn(T("Silence"), lambda: self._op("remove"), "Leaves this range silent: no target audio (Delete)")
        else:
            hint("No source picture in this range.")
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

    def _match_controls(self, add, btn) -> None:
        mt, s = self.match, self.model.sel
        if not mt or not s or mt["obj"] is not s.obj:
            return
        res = mt["res"] or {}
        if mt["pending"]:
            text = T("Measuring the waveform…")
        elif not res.get("ok"):
            text = T("Too short to measure the waveform" if res.get("error") == "short" else "The waveform cannot be measured (analyse again to keep the audio)")
        elif res.get("deviation") is None:
            text = T("The waveform does not match clearly here ({0} of {1} windows above the noise)", res.get("windows"), res.get("measured"))
        else:
            dv = res["deviation"] * 1000
            text = T("Waveform: deviation {0} ms · reliability {1} · {2} of {3} windows", f"{dv:+.1f}", f"{res['reliability']:.1f}",
                     res["windows"], res["measured"])  # fmt: skip
            if res["high"] - res["low"] > 0.02:
                text += " · " + T("varies from {0} to {1} ms inside the clip", f"{res['low'] * 1000:+.0f}", f"{res['high'] * 1000:+.0f}")
        add(QLabel(text))
        if res.get("ok") and res.get("deviation") is not None and abs(res["deviation"] * 1000) >= 0.5:
            dv = res["deviation"]
            btn(T("Adjust ({0} ms)", f"{dv * 1000:+.1f}"), lambda: self._done(self.model.fit(mt["g"][2], dv)),
                "Applies the offset that matches the waveform best over the whole clip")  # fmt: skip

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
        if not self.level_ref:  # (an analysis from before the levels were measured: only the level set here)
            self._focus("gain")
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

    def gain_dialog(self) -> None:
        """The Audio gain window (as in Premiere) for the selected source clips."""
        from ...playback.preview import GainDialog

        m, tl = self.model, self.timeline
        if tl.locked("source"):
            self._message(T("The track is locked."))
            return
        clips = [q for q in m.sel_list() if q.kind == "clip"]
        if not clips:
            if m.sel and m.sel.kind == "gap" and m.sel.track == "audio" and not m.sel.blank:
                self._gap_gain_dialog(m.sel)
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
