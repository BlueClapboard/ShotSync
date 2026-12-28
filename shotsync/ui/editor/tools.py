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

        if it is not None and it.kind == "ref":  # (V1, A2: only markers of their clip)
            add("Add marker", "M", lambda: (setattr(m, "pos", t), m.mark(t)))
        elif it is None or it.kind == "marker":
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
                clips = [q for q in items if q.kind == "clip" and m.group(q.obj)]
                if any(m.sync_of(x) is not None for q in clips for x in m.group(q.obj)["frags"]):
                    add("Original sync", "", lambda: self._set_sync("original", clips), not tl.locked("source"))
                    add("Waveform sync", "", lambda: self._set_sync("waveform", clips), not tl.locked("source"))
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
                mt = self.match  # (the waveform check of this clip, when it is done: its offset that fits best)
                res = (mt or {}).get("res") or {}
                dv = res.get("deviation") if mt and mt["obj"] is it.obj and not mt["pending"] and res.get("ok") else None
                if dv is not None and abs(dv * 1000) >= 0.5:
                    add(T("Fit to the waveform ({0} ms)", f"{dv * 1000:+.1f}"), "",
                        lambda g=mt["g"][2], v=dv: self._done(m.fit(g, v)), not locked)  # fmt: skip
                else:
                    add("Fit to the waveform", "", lambda: None, False)
                cur = {m.sync_of(x) for x in G["frags"]} - {None}
                if cur:  # (Original / Waveform for this clip, also if it was moved by hand)
                    add("Original sync", "", lambda: self._set_sync("original", [it]), cur != {"original"} and not locked)
                    add("Waveform sync", "", lambda: self._set_sync("waveform", [it]), cur != {"waveform"} and not locked)
                menu.addSeparator()
                add("Delete (silence)", "Supr", lambda: self._op("remove"), not locked)
                add("Use the reference audio here", "", lambda: self._op("clipreference"), not locked)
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
                    add("Use the reference audio here", "", lambda: self._op("reference"), not locked)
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

    # --- equalization (audio/eq: like iZotope RX's EQ Match) ----------------------------------------------

    def _open_eq_match(self) -> None:
        """The EQ Match window (Effects panel), for the reference audio clips selected: it keeps them while it is
        open (the Range tool marks the fragment to learn from)."""
        from .eqmatch import EQMatchDialog

        if getattr(self, "eq_dialog", None) is None:
            self.eq_dialog = EQMatchDialog(self)
        if not self.eq_dialog.isVisible():
            if not EQMatchDialog.selected_clips(self.model):
                self._message(T("Select one or more reference audio clips first."))
                return
            self.eq_dialog.start()
        self.eq_dialog.show()
        self.eq_dialog.raise_()
        self.eq_dialog.activateWindow()
        self.eq_dialog.refresh()

    def _eq_text(self, s) -> str:
        """The equalization of a reference audio range, in the line under the pictures."""
        e = self.model.gap_eq(s)
        if e is None:
            return T("equalization: automatic") if self.eq_auto and self.analysis.get("eq") else T("equalization: none")
        if e.get("off"):
            return T("equalization: none")
        if e.get("curve") is None:
            return T("equalization: automatic ({0} %)", f"{round(float(e.get('amount', 1)) * 100)}")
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

    def _eq_button(self) -> None:
        """EQ Match… only with one or more reference audio clips selected (or while its window is open)."""
        from .eqmatch import EQMatchDialog

        b = getattr(getattr(self, "effects", None), "eq_btn", None)
        if b is None:
            return
        on = bool(EQMatchDialog.selected_clips(self.model)) or bool(self.eq_dialog and self.eq_dialog.isVisible())
        b.setEnabled(on)
        b.setToolTip(T("The equalization of the selected reference audio ranges, as iZotope RX's EQ Match") if on else
                     T("Select one or more reference audio clips first."))  # fmt: skip

    def _trim_text(self) -> str:
        """The source audio that clips, lowered as a whole (the analysis measured it: audio/extraction.source_trim)."""
        peak = float((self.level_ref or {}).get("source_peak_db") or 0.0)
        return T("clips (peak {0} dBFS): lowered {1} dB", self._num(peak, "+.1f"), self._num(-self.source_trim, ".1f"))

    @staticmethod
    def _num(v: float, f: str) -> str:
        """A number as it is written in the language of the window (a decimal comma in Spanish)."""
        return format(v, f).replace(".", ",") if i18n.language() == "es" else format(v, f)

    def _sync_text(self, G) -> str:
        """How a source clip is synced (Original / Waveform: audio/sync.picture_offsets); "" if there is no choice."""
        x = next((x for x in G["frags"] if self.model.sync_of(x) is not None), None)
        if x is None:
            return ""
        s = self.model.sync_of(x)
        if s == "manual":
            return T("sync: set by hand")
        if s == "waveform":
            text = T("sync: waveform")
            if x.get("inherited"):
                ms = self._num((x["A_wave"] - x["A_picture"]) * 1000, "+.1f")
                which = {"previous": "inherited from the previous clip ({0} ms)", "next": "inherited from the next clip ({0} ms)",
                         "both": "inherited from the clips on both sides ({0} ms)"}  # fmt: skip
                text += " · " + T(which.get(x["inherited"], which["previous"]), ms)
            return text
        speed, audio_speed = float(self.analysis.get("speed") or 1.0), float(self.analysis.get("audio_speed") or 1.0)
        return T("sync: original") + (f" ({T('approximate: the audio speed was corrected for drift')})"
                                      if abs(audio_speed / speed - 1) > 1e-9 else "")  # fmt: skip

    def _sync_box(self) -> None:
        """The selector of the sync of the whole film, as it is now (after each change)."""
        box = getattr(self, "sync_box", None)
        if box is None:
            return
        state = self.model.sync_state()
        box.blockSignals(True)
        box.clear()
        box.addItem(T("Sync: waveform"), "waveform")
        box.addItem(T("Sync: original"), "original")
        if state == "mixed":
            box.addItem(T("Sync: mixed"), "mixed")
        box.setCurrentIndex({"original": 1, "mixed": 2}.get(state, 0))
        box.setEnabled(state is not None)
        box.setToolTip(T("Sync of the source audio: by the waveform (as the analysis found it) or original (the offset of "
                         "its picture: as the source audio was with the source picture). The clips moved by hand keep "
                         "theirs; for one clip, its right-click menu.") if state is not None else
                       T("This analysis has only one sync (made without waveform sync, or before both were kept): "
                         "analyse it again to choose."))  # fmt: skip
        box.blockSignals(False)

    def _set_sync(self, mode: str, items=None) -> None:
        """Original / Waveform: the whole film (the selector) or the selected clips (their menu)."""
        if mode not in ("original", "waveform"):
            self._sync_box()
            return
        if self.timeline.locked("source"):
            self._message(T("The track is locked."))
            self._sync_box()
            return
        self._done(self.model.set_sync(mode, items))
        self._after()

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
                (f" · {count(ng, '1 range with the reference audio', '{0} ranges with the reference audio')}" if ng else "")  # fmt: skip
        elif not s:
            text = self._forced_info() if m.forced_sel is not None else ""
        elif s.kind == "segment":
            i = m.model["segments"].index(s.obj)
            a, b, off = m.d["segments"][i]
            seg = s.obj
            of, shots, conf, frames = seg["offset_frames"], seg.get("shots") or 0, seg.get("confidence") or 0, seg["a1"] - seg["a0"] + 1
            text = (f"{T('Segment')} {i + 1} · {tc(a, fps)} – {tc(b, fps)} · {T('offset')} {self._num(off, '+.3f')} s ({self._num(of, '+g')} {T('frame' if abs(of) == 1 else 'frames')}) · "
                    f"{T('{0} shots', shots)} · {T('{0} frames', frames)} · {T('confidence')} {self._num(float(conf), '.2f')}"
                    + (f" · {T('edited')}" if m.d["segments_edited"][i] else ""))  # fmt: skip
        elif s.kind == "clip":
            i = m.group_index(s.obj)
            a, b, kind, A = m.d["audio"][i]
            how = {"waveform": "synced by the sound", "image": "synced by the picture", "unverified": "unchecked"}.get(kind, kind)
            G = m.groups[i]
            not_validated = sum(x["end"] - x["start"] for x in G["frags"] if x.get("measured") != "waveform") if len(G["frags"]) > 1 else 0
            total = sum(x["end"] - x["start"] for x in G["frags"])
            if not_validated and total > not_validated + 1e-6:  # (validated in part: how much of it)
                how_text = T("{0} % synced by the sound", min(99, max(1, round(100 * (1 - not_validated / total)))))
            else:
                how_text = T(how)
            sure = [x for x in G["frags"] if x.get("measured") == "waveform" and x.get("confidence")]
            span = sum(x["end"] - x["start"] for x in sure)  # (its own measured pieces, weighted by how long each is)
            conf = sum(float(x["confidence"]) * (x["end"] - x["start"]) for x in sure) / span if span > 0 else 0
            gain = m.d["audio_gain"][i]
            text = (f"{T('Audio clip')} · {tc(a, fps)} – {tc(b, fps)} · {how_text}"
                    + (f" · {T('reliability')} {self._num(float(conf), '.1f')}" if conf else "")
                    + (f" · {T('gain')} {self._num(gain, '+g')} dB" if gain else "")
                    + (f" · {self._trim_text()}" if self.source_trim else "")
                    + (f" · {st}" if (st := self._sync_text(G)) else "")
                    + (f" · {T('edited')}" if m.d["audio_edited"][i] else ""))  # fmt: skip
        elif s.kind == "gap":
            what = ("Silence here" if s.blank else "Reference audio here") if s.track == "audio" else "No synced picture here"
            gg = m.gap_gain(s) if s.track == "audio" and not s.blank else 0
            text = f"{T(what)} · {tc(s.a, fps)} – {tc(s.b, fps)} · {self._num(s.b - s.a, '.2f')} s"
            D = m.gap_offset(s) if s.track == "audio" and not s.blank else 0.0
            if abs(D) > 1e-9:  # (a reference audio clip moved, or what plays in it slipped: audio/refpieces)
                text += f" · {T('offset')} {self._num(D * 1000, '+.1f')} ms"
            if s.track == "audio" and not s.blank and self.level_ref:
                text += " · " + self._level_text(s)
            elif gg:
                text += f" · {T('level over the automatic one')} {self._num(gg, '+g')} dB"
            if s.track == "audio" and not s.blank:
                text += " · " + self._eq_text(s)
        elif s.kind == "xfade":
            from ...audio import fadecurve

            b = m.xfade_of(s)
            text = (f"{T('Crossfade')} · {tc(b['t0'], fps)} · {self._num(b['ms'], 'g')} ms"
                    + (f" · {T('automatic')}: {b['auto']} ms" if b.get("user") else f" ({T('automatic')})")
                    + f" · {T(fadecurve.NAMES[b.get('curve', fadecurve.DEFAULT)])}") if b else ""  # fmt: skip
        elif s.kind == "fade":
            from ...audio import fadecurve

            b = m.fade_of(s)
            text = (f"{T('Fade in' if s.key == 'in' else 'Fade out')} · {tc(b['t0'], fps)} · "
                    f"{round((b['t1'] - b['t0']) * 1000)} ms · {T(fadecurve.NAMES[b['curve']])}") if b else ""  # fmt: skip
        elif s.kind == "ref":
            name = self.reference.replace("\\", "/").split("/")[-1]
            text = (f"{T('Reference picture' if s.track == 'frames' else 'Reference audio')} · {name} · {tc(0, fps)} – "
                    f"{tc(m.duration, fps)} · {T('it cannot be changed (M: a marker of the clip)')}")
        elif s.kind == "marker":
            text = f"{T('Clip marker' if s.clip else 'Marker')} · {tc(m.marker_t(s), fps)}" + (f" · {s.obj['text']}" if s.obj.get("text") else "")
        else:
            text = ""
        self.info.setText(text)
        self._sync_box()
        self._buttons()
        self._measure_timer.start()
        self._tools()
        self._eq_button()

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

                res = audio_match(self.analysis, self.source, self.reference, g[0], g[1], g[2])
            except Exception:  # noqa: BLE001 (shown as not measured)
                res = {"ok": False}
            want["res"], want["pending"] = res, False
            self._match_ready.emit()

        threading.Thread(target=run, daemon=True).start()

    def _focus(self, key: str) -> None:
        box = self.inputs.get(key)
        if box:
            box.setFocus()
            box.selectAll()

    def _level_text(self, s) -> str:
        """The level of a reference audio range: the automatic one, the one set here and the total."""
        lv = self.level_of(s.a, s.b)
        if lv is None:
            return T("level: calculating…")
        auto = lv["total"] - lv["user"]
        return T("automatic {0} dB · set here {1} dB · total {2} dB", f"{auto:+.1f}", f"{lv['user']:+.1f}", f"{lv['total']:+.1f}")

    def _gap_gain_dialog(self, gap) -> None:
        """The Audio gain window for a reference audio range: its whole level (the automatic one and the one set
        here); what is changed goes to the one set here."""
        from ...playback.preview import GainDialog

        m = self.model
        if not self.level_ref:  # (an analysis from before the levels were measured)
            self._message(T("This analysis is from before the loudness was measured: analyse again to set the level of the reference audio."))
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

        dlg = GainDialog(self, {"id": 1, "gains": [lv["total"]], "ranges": [[a, b]], "owner": [0], "source": self.reference,
                                "reference": self.reference, "text": text}, done)  # fmt: skip
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.exec()
        self._after()

    def _gain_text(self) -> dict:
        return {"title": T("Audio gain"), "set": T("Set gain to:"), "adjust": T("Adjust gain by:"),
                "max": T("Normalize max peak to:"), "all": T("Normalize all peaks to:"), "peak": T("Peak amplitude:"),
                "calc": T("Calculating…"), "ok": T("OK"), "cancel": T("Cancel"), "silence": T("silence"),
                "nopeak": T("could not be measured"), "comma": i18n.language() == "es"}  # fmt: skip

    def _mixed_gain_dialog(self, clips: list, gaps: list) -> None:
        """The Audio gain window over source clips and ranges with the reference audio at once: the clips by their
        gain, the ranges by their whole level (what changes goes to the level set here)."""
        from ...playback.preview import GainDialog

        m, tl = self.model, self.timeline
        if not self.level_ref:
            self._message(T("This analysis is from before the loudness was measured: analyse again to set the level of the reference audio."))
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
        ranges, owner, paths, trims = [], [], [], []
        for i, G in enumerate(groups):
            for x in G["frags"]:
                ranges.append([(x["start"] - x["A"]) * k, (x["end"] - x["A"]) * k])
                owner.append(i)
                paths.append(self.source)
                trims.append(self.source_trim)  # (it clips: lowered as a whole)
        for j, g in enumerate(gaps):
            ranges.append([g.a, g.b])
            owner.append(len(groups) + j)
            paths.append(self.reference)
            trims.append(0.0)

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

        dlg = GainDialog(self, {"id": 1, "gains": gains, "ranges": ranges, "owner": owner, "paths": paths, "trims": trims,
                                "source": self.source, "reference": self.reference, "text": self._gain_text()}, done)  # fmt: skip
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
                                "trim": self.source_trim, "reference": self.reference, "text": text}, done)  # fmt: skip
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.exec()
        self._after()
