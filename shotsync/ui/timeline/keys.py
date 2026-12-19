"""The keys of the timeline (a part of Timeline)."""

from __future__ import annotations

from PySide6.QtCore import Qt

from ..editmodel import Item
from ..i18n import T


class TimelineKeys:
    """The keys of the timeline: moving, selecting, deleting, the tools."""

    def keyPressEvent(self, e) -> None:
        k, mods = e.key(), e.modifiers()
        ctrl, shift, alt = bool(mods & Qt.ControlModifier), bool(mods & Qt.ShiftModifier), bool(mods & Qt.AltModifier)
        m = self.m
        if ctrl and k == Qt.Key_Z and not shift:
            m.undo()
            self._done(None)
        elif ctrl and (k == Qt.Key_Y or (k == Qt.Key_Z and shift)):
            m.redo()
            self._done(None)
        elif ctrl and k == Qt.Key_K:
            pic, src = self.active("picture") and not self.locked("picture"), self.active("source") and not self.locked("source")
            if not (self.active("picture") or self.active("source")):
                self.message.emit(T("No track is active: click V2 or A1 to activate it."))
            else:
                self._done(m.split_active(pic, src))
        elif ctrl and k == Qt.Key_A:
            if shift:
                m.sel, m.msel = None, []
            else:
                items = ([Item("segment", s) for s in m.model["segments"]] if not self.locked("picture") else []) + \
                        ([Item("clip", G["frags"][0]) for G in m.groups] if not self.locked("source") else [])  # fmt: skip
                m.set_multi(items)
            self.selection_changed.emit()
            self.update()
        elif not ctrl and not alt and k in self.TOOLS.values():
            self.set_tool(next(t for t, key in self.TOOLS.items() if key == k))
        elif not ctrl and k == Qt.Key_S:
            self.snap = not self.snap
            self.message.emit(T("Snap on" if self.snap else "Snap off"))
        elif k in (Qt.Key_Delete, Qt.Key_Backspace):
            self._delete(shift)
        elif k in (Qt.Key_Up, Qt.Key_Down):
            f = 1 / m.fps
            cuts = m.cuts(self.active("picture"), self.active("source"))
            if k == Qt.Key_Up:
                c = [x for x in cuts if x < m.pos - f / 2]
                if c:
                    self._go(c[-1] + f / 4)
            else:
                c = [x for x in cuts if x > m.pos + f / 2]
                if c:
                    self._go(c[0] + f / 4)
        elif alt and k in (Qt.Key_Left, Qt.Key_Right) and m.sel:
            dd = -1 if k == Qt.Key_Left else 1
            step = 0.001 if shift else 1 / m.fps  # (Shift: 1 ms, for the audio)
            if self.locked(self.sel_row()):
                self.message.emit(T("The track is locked."))
                return
            items = m.sel_list()
            if len(items) > 1:
                if any(q.kind == "segment" for q in items):
                    m.op("slip", dd)
                if any(q.kind == "clip" for q in items):
                    m.op("shift", dd * step)
            elif m.sel.kind == "segment":
                self._done(m.op("slip", dd))
            elif m.sel.kind == "clip" or (m.sel.kind == "gap" and m.sel.track == "audio" and not m.sel.blank):
                self._done(m.op("shift", dd * step))
            self._done(None)
        elif not ctrl and k in (Qt.Key_Q, Qt.Key_W):
            row = self.sel_row()
            if not row:
                self.message.emit(T("Select a clip or a segment of the track first."))
            elif self.locked(row):
                self.message.emit(T("The track is locked."))
            else:
                self._done(m.ripple_trim("start" if k == Qt.Key_Q else "end", row))
                self.seek.emit(m.pos)
        elif k == Qt.Key_Tab or k == Qt.Key_Backtab:
            self._next_item(-1 if (shift or k == Qt.Key_Backtab) else 1)
        elif not ctrl and k == Qt.Key_F:
            self.zoom_to_selection()
        elif not ctrl and k == Qt.Key_M:
            m.mark(self.frame(m.pos))
            self._done(None)
            self.marker_edit.emit()
        elif not ctrl and k == Qt.Key_I:
            if shift:
                if self.in_p is not None:
                    self._go(self.in_p)
            else:
                self.set_in_out("in")
        elif not ctrl and k == Qt.Key_O:
            if shift:
                if self.out_p is not None:
                    self._go(self.out_p)
            else:
                self.set_in_out("out")
        elif ctrl and shift and k == Qt.Key_X:
            self.in_p = self.out_p = None
            self.update()
        elif not ctrl and e.text() == ",":
            self.go_marker(-1)
        elif not ctrl and e.text() == ".":
            self.go_marker(1)
        elif shift and not ctrl and not alt and k in (Qt.Key_Plus, Qt.Key_Equal, Qt.Key_Asterisk):
            self.all_heights("expanded")  # (as in Premiere; on a Spanish keyboard Shift++ is *)
        elif shift and not ctrl and not alt and k in (Qt.Key_Minus, Qt.Key_Underscore):
            self.all_heights("min")
        elif (ctrl and e.text() in ("+", "=") or (ctrl and k in (Qt.Key_Plus, Qt.Key_Equal))) and self.locked("source"):
            self.message.emit(T("The track is locked."))
        elif ctrl and e.text() in ("+", "=") or (ctrl and k in (Qt.Key_Plus, Qt.Key_Equal)):
            self._done(m.op("gain", 1))
        elif ctrl and (e.text() == "-" or k == Qt.Key_Minus) and self.locked("source"):
            self.message.emit(T("The track is locked."))
        elif ctrl and (e.text() == "-" or k == Qt.Key_Minus):
            self._done(m.op("gain", -1))
        elif k in (Qt.Key_Plus, Qt.Key_Equal):
            self.zoom(0.5, m.pos)
        elif k == Qt.Key_Minus:
            self.zoom(2, m.pos)
        elif k == Qt.Key_Backslash or e.text() == "\\":  # (on a Spanish keyboard \ is AltGr+º)
            self.fit()
        else:
            super().keyPressEvent(e)

    def focusNextPrevChild(self, _next: bool) -> bool:  # Tab is for the clips, not for moving the focus
        return False

    def _go(self, t: float) -> None:
        self.m.pos = self.frame(t)
        self.follow()
        self.seek.emit(self.m.pos)
        self.update()

    def _next_item(self, direction: int) -> None:
        m, s = self.m, self.m.sel
        row = "source" if s and (s.kind == "clip" or s.track == "audio") else "picture"
        items = m.d["segments"] if row == "picture" else m.d["audio"]
        if not items:
            return
        ref = (m.sel_range() or [m.pos, m.pos]) if s else [m.pos, m.pos]
        if direction > 0:
            i = next((k for k, x in enumerate(items) if x[0] > ref[0] + 1e-6), -1)
        else:
            i = max((k for k, x in enumerate(items) if x[0] < ref[0] - 1e-6), default=-1)
        if i < 0:
            return
        m.sel, m.msel = (Item("segment", m.model["segments"][i]) if row == "picture" else Item("clip", m.groups[i]["frags"][0])), []
        a = items[i][0]
        if a < self.a or a > self.b:
            span = self.b - self.a
            self.a = self.view_a(a - span * 0.1, span)
            self.b = self.a + span
            self.view_changed.emit()
        self.selection_changed.emit()
        self._go(a)

    def _delete(self, ripple: bool) -> None:
        m = self.m
        if not m.sel:
            return
        items = m.sel_list()
        rows = {("picture" if q.kind == "segment" else "source") for q in items} if len(items) > 1 else {self.sel_row()}
        if any(self.locked(r) for r in rows if r):
            self.message.emit(T("The track is locked."))
            return
        self._done(m.ripple_delete() if ripple else m.op("remove"))
