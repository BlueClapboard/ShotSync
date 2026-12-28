"""The mouse on the timeline (a part of Timeline)."""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QToolTip

from ..editmodel import REFS, Item
from ..i18n import T
from .common import HEAD, LABEL, RULER, SR, tc

_RAZOR = None


def razor_cursor():
    """The razor of the Razor tool as the cursor (as in Premiere): the same picture as its button, its blade where
    the mouse is."""
    global _RAZOR
    if _RAZOR is None:
        from PySide6.QtGui import QCursor

        from ..icons import TOOLS
        from ..widgets import svg_pixmap

        svg = next(s for t, _tip, s in TOOLS if t == "cut")
        pm = svg_pixmap(svg, 24, "#ffffff")
        half = round(pm.width() / max(pm.devicePixelRatio(), 1) / 2)  # (in screen points, whatever the scale)
        _RAZOR = QCursor(pm, half, half)
    return _RAZOR


class TimelineMouse:
    """The mouse on the timeline: dragging edges, clips, fades and the playhead, the selection box, the headers, the menu."""

    def _picture_only_tip(self, x: float, y: float, on_audio: bool) -> None:
        """With the mouse on an audio clip of the source that goes on under cuts of the picture: a text that says
        so (how many; there only the picture changes)."""
        clip = None
        if on_audio:
            t = self.t(x)
            clip = next(((a, b) for a, b, *_r in self.m.d["audio"] if a <= t < b), None)
        n = len(self.m.picture_only_cuts(*clip)) if clip else 0
        if not n:
            if getattr(self, "_tip_clip", None) is not None:
                QToolTip.hideText()
                self._tip_clip = None
            return
        if clip != getattr(self, "_tip_clip", None):
            self._tip_clip = clip
            text = T("Continuous audio: the sound does not jump at the {0} cuts of the picture in this clip.", n) if n > 1 else \
                T("Continuous audio: the sound does not jump at the cut of the picture in this clip.")  # fmt: skip
            QToolTip.showText(self.mapToGlobal(QPoint(int(x), int(y))), text, self)

    def _hover(self, pos) -> None:
        """The cursor and what the tool would do where the mouse is."""
        self.edge = self.cut_at = self.track_sel = self.xf_hover = None
        self.hover_clip = -1
        if pos is None:
            self._picture_only_tip(0, 0, False)
            self.setCursor(Qt.ArrowCursor)
            if self.height_hover:
                self.height_hover = None
                self.update()
            return
        x, y = pos
        row = self.row_at(y)
        tracks = x >= LABEL and row is not None
        fh = self.fade_handle_at(x, y) if tracks and self.tool == "select" and row == "source" and not self.locked("source") else None
        self.bedge = None
        if tracks and self.tool in ("select", "ripple") and not fh:
            e = self._trim_edge(x, y)
            self.edge = e if e and not self.locked(e["row"]) else None
            if not self.edge and row == "source" and not self.locked("source"):
                self.bedge = self.blank_edge_at(x, y)
        if tracks and self.tool == "track" and not self.locked(row):
            self.track_sel = (row, self.m.items_from(row, self.t(x)))
        if tracks and self.tool == "cut":
            it = self.m.item_at(row, self.t(x))
            if it and it.kind in ("segment", "clip") and not self.locked(row):
                self.cut_at = (it, self.m.snap_time(self.t(x), it.obj, self.snap, self.px_per_s()))
        self._picture_only_tip(x, y, tracks and row == "source")
        if tracks and row == "source" and self.tool == "select":
            t = self.t(x)
            self.hover_clip = next((k for k, (a, b, *_r) in enumerate(self.m.d["audio"]) if a <= t < b), -1)
            if not self.edge and not fh:
                self.xf_hover = self.xfade_at(x, y)
        th = self.track_edge_at(x, y)
        if th != self.height_hover:  # (the edge of a track under the mouse: drawn a little lighter)
            self.height_hover = th
            self.update()
        hd = self.header_at(x, y)
        if th:
            cur = Qt.SizeVerCursor
        elif hd:
            cur = Qt.PointingHandCursor
        elif self.xf_hover and self._xfade_part(self.xf_hover, x) == "move":
            cur = Qt.SizeAllCursor  # (inside a crossfade: it moves)
        elif fh or self.edge or self.bedge or self.xf_hover:
            cur = Qt.SizeHorCursor
        elif self.tool == "hand":
            cur = Qt.OpenHandCursor
        elif self.tool == "cut" and tracks:
            cur = razor_cursor()
        elif self.tool == "slip" and tracks:
            cur = Qt.SizeHorCursor
        elif self.tool == "zoom" and tracks:
            cur = Qt.PointingHandCursor
        elif self.tool == "range" and self.audio_row_at(y):
            cur = Qt.IBeamCursor
        else:
            cur = Qt.ArrowCursor
        sc = self.subs_cursor(x, y)  # (over S1: its lines and their edges)
        self.setCursor(sc if sc is not None else cur)

    def wheelEvent(self, e) -> None:
        if e.position().x() < LABEL:  # (on the headers: the heights with Alt / Shift; else up and down the tracks)
            if self.wheel_heights(e):
                e.accept()
            else:
                e.ignore()
            return
        d = e.angleDelta()
        if e.modifiers() & Qt.ShiftModifier or abs(d.x()) > abs(d.y()):
            self.pan(-(d.x() or d.y()) / self.track_width() * (self.b - self.a))
        else:
            self.zoom(math.exp(max(-2000, min(2000, -d.y())) * 0.0019), self.t(e.position().x()))
        e.accept()

    def _start_drag(self, x: float, y: float):
        row = self.row_at(y)
        if not row:
            return None
        base, t = self.m.snapshot(), self.t(x)
        common = {"x": x, "a": self.a, "moved": False, "base": base, "row": row}
        if self.locked(row):
            if self.tool in ("select", "track", "ripple", "slip") and self.item_at(x, y):
                self.message.emit(T("The track is locked."))
            return None
        if self.tool == "track":
            idx = self.m.items_from(row, t)
            return {**common, "kind": "move", "idx": {row: idx}} if idx else None
        if self.tool == "select" and row == "source":
            fh = self.fade_handle_at(x, y)
            if fh:
                return {**common, "kind": "fade", "i": fh[0], "side": fh[1]}
        if self.tool in ("select", "ripple"):
            e = self._trim_edge(x, y)
            if e:
                return {**common, "kind": "edge", "i": e["i"], "side": e["side"], "t0": e["t"], "ripple": self.tool == "ripple"}
            be = self.blank_edge_at(x, y) if row == "source" else None
            if be:  # (between the reference audio and a silence: the reference audio grows into it, or the silence)
                return {**common, "kind": "bedge", **be}
        it = self.item_at(x, y)
        if it and it.kind == "xfade" and self.tool == "select":
            b = self.m.xfade_of(it)
            if not b:
                return None
            # its edges change its length (the other edge stays); inside it, it moves (always over its cut)
            part = self._xfade_part(b, x)
            return {**common, "kind": "xfade", "i": it.i, "key": it.key, "t0": b["t0"], "t1": b["t1"], "part": part,
                    "tx": t}  # fmt: skip
        if it and it.kind == "gap" and it.track == "audio" and not it.blank and self.tool in ("select", "slip"):
            # a reference audio clip: moved with its audio (Selection), or what plays in it (Slip)
            if self.tool == "select":
                self.m.msel = []
                return {**common, "kind": "refmove", "gap": it}
            return {**common, "kind": "refslip", "gap": it, "D0": self.m.gap_offset(it)}
        if not it or it.kind not in ("segment", "clip"):
            return None
        i = self.m.model["segments"].index(it.obj) if it.kind == "segment" else self.m.group_index(it.obj)
        if self.tool == "select":
            items = self.m.sel_list()
            if len(items) > 1 and any(q.same(it) for q in items):
                idx = self.m.sel_idx(items)
                if any(idx[r] and self.locked(r) for r in ("picture", "source")):
                    self.message.emit(T("The track is locked."))
                    return None
                return {**common, "kind": "move", "idx": idx, "multi": True}
            self.m.msel = []
            return {**common, "kind": "move", "idx": {row: [i]}}
        if self.tool == "slip":
            return {**common, "kind": "slip", "i": i}
        return None

    def _drag_to(self, d: dict, x: float, ctrl: bool, alt: bool = False) -> None:
        m = self.m
        sample = self.audio_units != alt  # (an edge of the audio: on a sample in audio units; Alt, the other one)
        m.sample_units = sample  # (and its moves and slips)

        def move():
            idx = d["idx"]
            rows = [r for r in ("picture", "source") if idx.get(r)]
            spans = [m.span(r, i) for r in rows for i in idx[r]]
            s0, s1 = min(s[0] for s in spans), max(s[1] for s in spans)

            def clamp(v):
                return max(-s0, min(m.duration - s1, v))

            pts = m.moving_marks(idx) if self.snap else []  # (its clip markers snap too)
            dt = clamp(m.snap_move(clamp(self.t(x) - d["tx"]), spans, idx, self.snap, self.px_per_s(), points=pts))
            m.move(idx, dt)
            moved = (m.span(rows[0], idx[rows[0]][0])[0] - spans[0][0]) if rows else 0
            d["label"] = self._delta_text("picture" if "picture" in rows else "source", moved)

        def edge():
            row, i, side = d["row"], d["i"], d["side"]
            obj = m._obj_at(row, i, side)
            t = m.snap_time(self.t(x), obj, self.snap, self.px_per_s(), sample=sample and row != "picture")
            m.edge_to(row, i, side, t, roll=ctrl, ripple=d["ripple"])
            now = m.span(row, i)[0 if side == "start" else 1]
            kind = T("Ripple") + " " if d["ripple"] else T("Roll") + " " if ctrl else ""
            d["label"] = kind + self._delta_text(row, now - d["t0"])

        def slip():
            moved = m.slip(d["row"], d["i"], self.t(x) - d["tx"])
            d["label"] = self._delta_text(d["row"], moved, "Slip")

        def refmove():
            g = d["gap"]
            dt = m.snap_move(self.t(x) - d["tx"], [(g.a, g.b)], {}, self.snap, self.px_per_s())
            r = m.ref_move(g, dt)
            d["label"] = T("Reference audio") + " " + self._delta_text("source", r.a - g.a)
            return r  # (where it lands plays, it is not left silent: EditModel.drag)

        def refslip():
            D = m.ref_slip(d["gap"], m.unit_round(self.t(x) - d["tx"]))  # (the keys: their own step)
            d["label"] = self._delta_text("source", D - d["D0"], "Slip") + f" · {T('offset')} {D * 1000:+.1f} ms"

        def fade():
            a, b = m.span("source", d["i"])
            edge_x = self.x(a if d["side"] == "in" else b)
            ms = m.fade_to(d["i"], d["side"], self.t(x), abs(x - edge_x) <= 4)
            name = T("Fade in" if d["side"] == "in" else "Fade out")
            d["label"] = f"{name} · {T('usual')}" if ms is None else f"{name} {ms} ms"

        def xfade():
            m.sel = Item("xfade", i=d["i"], key=d["key"])
            t0, t1, dt = d["t0"], d["t1"], self.t(x) - d["tx"]
            if d["part"] == "move":  # (inside it: it moves keeping its length)
                r = m.xfade_move(m.sel, t0, t1, dt)
            else:
                if d["part"] == "left":
                    t0 = min(t1, t0 + dt)
                else:
                    t1 = max(t0, t1 + dt)
                r = m.xfade_place(m.sel, t0, t1)
            if r:
                ms, shift = r
                where = T("centred") if not shift else T("{0} ms after the cut", f"{shift:+d}")
                d["label"] = f"{T('Crossfade')} {ms} ms · {where}"

        def bedge():  # (up to the end of the silence, or of the reference audio: one fills the other whole)
            t = max(d["lo"], min(d["hi"], m.snap_time(self.t(x), None, self.snap, self.px_per_s(), sample=sample)))
            m.blank_edge_to(d["t0"], d["right"], t)
            d["label"] = T("Reference audio") + " " + self._delta_text("source", (t - d["t0"]) * (1 if d["right"] else -1))

        m.drag(d["base"], {"move": move, "edge": edge, "slip": slip, "fade": fade, "xfade": xfade, "bedge": bedge,
                           "refmove": refmove, "refslip": refslip}[d["kind"]])  # fmt: skip
        self.update()
        self.drag_moved.emit()

    def _trim_edge(self, x: float, y: float):
        """The edge of the clips to trim under the mouse, or None: inside a crossfade wide enough to be moved, only
        right at its cut (as in Premiere; the crossfade goes with the cut, keeping its length)."""
        e = self.edge_at(x, y)
        if not e:
            return None
        wide = self._wide_xfade(x, y) if self.tool == "select" else None
        if wide and not (self._xfade_part(wide, x) == "move" and abs(self.x(e["t"]) - x) <= 4):
            return None
        return e

    def blank_edge_at(self, x: float, y: float):
        """Where a range with the reference audio meets a silence in A1, under the mouse: {t0, right (the silence
        after it), lo, hi (the two ranges)} or None."""
        if self.row_at(y) != "source" or x < LABEL:
            return None
        g = self.m.d["a1gaps"]
        for p, q in zip(g, g[1:]):
            if abs(p[1] - q[0]) < 1e-6 and p[2] != q[2] and abs(self.x(p[1]) - x) <= 5:
                return {"t0": p[1], "right": q[2], "lo": p[0], "hi": q[1]}
        return None

    def _wide_xfade(self, x: float, y: float):
        """A crossfade under the mouse wide enough on screen to be moved or resized (it goes before the edge of
        the clips at its cut, which lies inside it)."""
        b = self.xfade_at(x, y)
        return b if b and self.x(b["t1"]) - self.x(b["t0"]) >= 12 else None

    def _xfade_part(self, b: dict, x: float) -> str:
        """Which part of a crossfade is at x: its left or right edge (its length) or inside it (it moves)."""
        x0, x1 = self.x(b["t0"]), self.x(b["t1"])
        if x1 - x0 < 12:
            return "right"  # (too narrow to tell: dragged, it grows, as before)
        return "left" if x - x0 <= 4 else "right" if x1 - x <= 4 else "move"

    def _delta_text(self, row: str, dt: float, what: str = "") -> str:
        sign = "+" if dt > 0 else "−" if dt < 0 else "±"
        a = abs(dt)
        if row == "picture":
            n = round(a * self.m.fps)
            v = T("1 frame") if n == 1 else T("{0} frames", n)
        elif a < 1:
            v = f"{a * 1000:.2f} ms · {round(a * SR)} {T('smp')}"
        else:
            v = f"{a:.3f} s"
        return (T(what) + " " if what else "") + sign + v

    def mousePressEvent(self, e) -> None:
        self._press(e)
        if self.drag is not None and "tx" not in self.drag:  # (where it started, in time: the view may move)
            self.drag["tx"] = self.t(self.drag["x"])

    def _press(self, e) -> None:
        x, y = e.position().x(), e.position().y()
        if e.button() != Qt.LeftButton:
            return
        th = self.track_edge_at(x, y)
        if th:  # (the lower edge of a header: the height of that track)
            self.drag = {"x": x, "y": y, "a": self.a, "moved": False, "theight": th, "h0": self.track_h[th]}
            return
        hd = self.header_at(x, y)
        if hd:
            self.header_click(*hd)
            return
        if self.subs_press(x, y, e):  # (S1, the forced subtitles: subs)
            return
        self.m.forced_sel = None
        if x < LABEL:
            return
        cm = self.clip_marker_at(x, y) if self.tool == "select" else None
        if cm is not None and (not self.locked(cm[2]) or cm[2] in REFS):  # a marker of a clip: selected; dragging it
            # moves it in its clip (V1, A2: always locked, but their markers can move)
            t, mk, row, obj = cm
            self.m.sel, self.m.msel = Item("marker", mk, clip=(row, obj)), []
            self.drag = {"x": x, "a": self.a, "moved": False, "cmark": cm, "base": self.m.snapshot()}
            self.selection_changed.emit()
            self.update()
            return
        mk = self.marker_at(x, y)
        if mk is not None:  # a marker: selected; dragging its flag moves it
            self.m.sel, self.m.msel = Item("marker", mk), []
            self.drag = {"x": x, "a": self.a, "moved": False, "marker": mk, "base": self.m.snapshot()}
            self.selection_changed.emit()
            self.update()
            return
        if y < self.rows()["picture"]["y"]:  # the ruler and the Sync bar: the playhead follows the mouse
            self._scrub = True
            self._seek_to(x, snap=bool(e.modifiers() & Qt.ShiftModifier))
            return
        mods = e.modifiers()
        self.drag = None
        if self.tool == "range":  # (a fragment of A1 or A2: what EQ Match learns from)
            self.range_press(x, y)
            return
        if self.tool in ("hand", "zoom"):
            self.drag = {"x": x, "a": self.a, "moved": False, "tool": self.tool}
            if self.tool == "hand":
                self.setCursor(Qt.ClosedHandCursor)
            return
        if self.tool == "cut":
            self.drag = {"x": x, "a": self.a, "moved": False, "cut": True}
            return
        mod = bool(mods & (Qt.ShiftModifier | Qt.ControlModifier))
        under = self.item_at(x, y)
        if self.tool == "select" and mod and under and self._selectable(under):
            self.drag = {"x": x, "a": self.a, "moved": False, "toggle": True}
            return
        if under and under.kind == "ref":  # (selected when the mouse lets go; dragged, it says it cannot move)
            self.drag = {"x": x, "a": self.a, "moved": False, "ref": True}
            return
        d = self._start_drag(x, y)
        if d:
            self.drag = d
        elif self.tool == "select" and not (under and under.kind in ("xfade", "fade")):
            self.drag = {"x": x, "y": y, "a": self.a, "moved": False, "box": True, "add": mod, "start": self.m.sel_list()}
        else:
            self.drag = {"x": x, "a": self.a, "moved": False}

    # --- the view moves by itself while something is dragged to the left or right edge (as in Premiere): the
    # further the mouse goes past the edge, the faster; it stops when the mouse comes back or lets go

    EDGE = 16  # px from the edge of the tracks where it starts
    EDGE_TICK = 30  # ms between two steps

    def _edge_dragging(self) -> bool:
        """Something whose place follows the mouse is being dragged (the playhead, a clip or an edge, a fade, a
        marker, the selection box): not the hand or zoom tools, which move the view themselves."""
        if self._scrub:
            return True
        d = self.drag
        return bool(d and d.get("moved") and (d.get("kind") or d.get("box") or d.get("marker") is not None
                                              or d.get("cmark") is not None))  # fmt: skip

    def _edge_overshoot(self, x: float) -> float:
        """How far past the edge zone the mouse is: negative on the left, positive on the right, 0 inside."""
        left, right = LABEL + self.EDGE, LABEL + self.track_width() - self.EDGE
        return x - left if x < left else x - right if x > right else 0.0

    def _edge_check(self, x: float) -> None:
        timer = getattr(self, "_edge_timer", None)
        if self._edge_dragging() and self._edge_overshoot(x):
            if timer is None:
                timer = self._edge_timer = QTimer(self)
                timer.setInterval(self.EDGE_TICK)
                timer.timeout.connect(self._edge_step)
            if not timer.isActive():
                timer.start()
        elif timer is not None:
            timer.stop()

    def _edge_step(self) -> None:
        if not self._edge_dragging() or self.mouse is None:
            self._edge_timer.stop()
            return
        x, y = self.mouse
        over = self._edge_overshoot(x)
        if not over:
            self._edge_timer.stop()
            return
        px = math.copysign(min(40.0, 2.0 + abs(over) * 0.3), over)  # (pixels of the view per step)
        dt = px / self.track_width() * (self.b - self.a)
        # not past the start or the end of the film (there is nothing to drag to there)
        dt = min(dt, self.m.duration - self.b) if dt > 0 else max(dt, -self.a)
        if abs(dt) < 1e-9:
            return
        self.pan(dt)
        self._follow_mouse(x, y, self._edge_mods)

    def mouseMoveEvent(self, e) -> None:
        x, y = e.position().x(), e.position().y()
        self.mouse = (x, y)
        self._edge_mods = e.modifiers()
        self._follow_mouse(x, y, e.modifiers())
        self._edge_check(x)

    def _follow_mouse(self, x: float, y: float, mods) -> None:
        """What the mouse at (x, y) does: the playhead or what is dragged follows it, or the hover (the view may
        have moved under the mouse: _edge_step calls it again with the same place)."""
        if self._scrub:  # (the playhead stays on the visible tracks: the view moves at the edges; Shift: it snaps)
            self._seek_to(min(max(x, LABEL), LABEL + self.track_width()), throttle=True, snap=bool(mods & Qt.ShiftModifier))
            return
        d = self.drag
        if d and d.get("theight"):  # (the height of a track follows the mouse)
            d["moved"] = True
            self.set_heights({d["theight"]: d["h0"] + y - d["y"]})
            return
        if d and d.get("subs"):  # (an edge of a line of S1)
            self.subs_drag(d, x)
            return
        if d and d.get("ref"):
            if abs(x - d["x"]) > 3 and not d["moved"]:
                d["moved"] = True
                self.message.emit(T("This track belongs to the reference: it cannot be changed."))
            return
        if d:
            if abs(x - d["x"]) > 3:
                d["moved"] = True
            if d.get("cmark") is not None:
                if d["moved"]:
                    _t, mk, row, obj = d["cmark"]
                    self.m.move_clip_marker(row, obj, mk, self.m.snap_time(self.t(x), None, self.snap, self.px_per_s()))
                    d["label"] = tc(self.m.clip_marker_t(row, obj, mk), self.m.fps)
            elif d.get("marker") is not None:
                if d["moved"]:
                    t = self.m.snap_time(self.t(x), None, self.snap, self.px_per_s())
                    d["marker"]["t"] = max(0.0, min(self.m.duration, t))
                    d["label"] = tc(d["marker"]["t"], self.m.fps)
            elif d.get("range"):
                if d["moved"]:
                    self.range_drag(d, x)
            elif d.get("toggle") or d.get("tool") == "zoom" or d.get("cut"):
                pass
            elif d.get("box"):
                if d["moved"]:
                    d["x1"], d["y1"] = x, y
                    got = self._box_items(self.x(d["tx"]), d["y"], x, y)
                    items = list(d["start"]) if d["add"] else []
                    for it in got:
                        if not any(q.same(it) for q in items):
                            items.append(it)
                    self.m.set_multi(items)
                    self.selection_changed.emit()
            elif d.get("kind"):
                if d["moved"]:
                    self._drag_to(d, x, bool(mods & Qt.ControlModifier), bool(mods & Qt.AltModifier))
            elif d["moved"]:  # an empty place with the other tools: the view moves
                span = self.b - self.a
                self.a = self.view_a(d["a"] - (x - d["x"]) / self.track_width() * span, span)
                self.b = self.a + span
                self.view_changed.emit()
            self.update()
            return
        self._hover((x, y))
        self.update()

    def _box_items(self, x0, y0, x1, y1) -> list:
        rows, d = self.rows(), self.m.d
        t0, t1 = self.t(min(x0, x1)), self.t(max(x0, x1))
        ya, yb = min(y0, y1), max(y0, y1)
        out = []

        def hit(r):
            return yb >= r["y"] and ya <= r["y"] + r["h"]

        if hit(rows["picture"]) and not self.locked("picture"):
            out += [Item("segment", self.m.model["segments"][i]) for i, (a, b, *_r) in enumerate(d["segments"]) if b > t0 and a < t1]
        if hit(rows["source"]) and not self.locked("source"):
            out += [Item("clip", self.m.groups[i]["frags"][0]) for i, (a, b, *_r) in enumerate(d["audio"]) if b > t0 and a < t1]
            out += [Item("gap", track="audio", a=a, b=b) for a, b, k in d["a1gaps"] if not k and b > t0 and a < t1]
        return sorted(out, key=lambda it: 0 if it.kind == "segment" else 1)

    @staticmethod
    def _selectable(it) -> bool:
        """What goes into a selection of several: segments, clips and the ranges with the reference audio."""
        return it.kind in ("segment", "clip") or (it.kind == "gap" and it.track == "audio" and not it.blank)

    def mouseReleaseEvent(self, e) -> None:
        x, y = e.position().x(), e.position().y()
        if getattr(self, "_edge_timer", None) is not None:
            self._edge_timer.stop()
        self.m.sample_units = self.audio_units
        if self._scrub:
            self._scrub = False
            self.seek.emit(self.m.pos)  # the exact picture where the mouse let go
            return
        d, self.drag = self.drag, None
        if not d:
            return
        if d.get("theight"):
            self.save_heights()
            return
        if d.get("subs"):
            self.subs_release(d, x)
            return
        self._hover((x, y))
        if d.get("cmark") is not None:
            if d["moved"]:
                self.m.end_drag(d["base"])
                self._done(None)
            else:
                self.m.pos = self.frame(d["cmark"][0])
                self.seek.emit(self.m.pos)
            self.update()
            return
        if d.get("marker") is not None:
            if d["moved"]:
                self.m.model["markers"].sort(key=lambda mk: mk["t"])
                self.m.end_drag(d["base"])
                self._done(None)
            else:
                self.m.pos = self.frame(d["marker"]["t"])
                self.seek.emit(self.m.pos)
            self.update()
            return
        if d.get("range"):
            self.range_release(d)
            return
        if d.get("tool") == "zoom":
            if not d["moved"]:
                self.zoom(2 if e.modifiers() & Qt.AltModifier else 0.5, self.t(x))
            return
        if d.get("tool") == "hand":
            return
        if d.get("toggle"):
            it = self.item_at(x, y)
            if it and self._selectable(it):
                items = list(self.m.sel_list())
                k = next((n for n, q in enumerate(items) if q.same(it)), -1)
                if k >= 0:
                    del items[k]
                else:
                    items.append(it)
                self.m.set_multi(items)
                self.selection_changed.emit()
            self.update()
            return
        if d.get("cut"):
            if d["moved"] or not self.cut_at:
                return
            it, t = self.cut_at
            row = "picture" if it.kind == "segment" else "source"
            if self.locked(row):
                self.message.emit(T("The track is locked."))
                return

            def cut():
                self.m.sel = Item(it.kind, it.obj)
                return self.m.split_at(it.kind, it.obj, t)

            self._done(self.m.do(cut))
            return
        if d.get("box") and d["moved"]:
            self.update()
            return
        if d.get("kind") and d["moved"]:
            self.m.end_drag(d["base"])
            self._done(None)
            return
        if d.get("moved"):
            return
        if x < LABEL:
            return
        self.m.sel, self.m.msel = self.item_at(x, y), []
        self.selection_changed.emit()
        self.m.pos = self.frame(self.t(x))
        self.seek.emit(self.m.pos)
        self.update()

    def contextMenuEvent(self, e) -> None:
        x, y = e.pos().x(), e.pos().y()
        if x < LABEL or self.in_subs(y):
            return
        mk = self.marker_at(x, y)
        if mk is not None:
            self.m.sel, self.m.msel = Item("marker", mk), []
            self.context.emit(self.m.sel, self.frame(self.t(x)), e.globalPos())
            return
        if y <= RULER + 2:
            self.context.emit(None, self.frame(self.t(x)), e.globalPos())
            return
        it = self.item_at(x, y)
        if it is None:
            return
        if not any(q.same(it) for q in self.m.sel_list()) or len(self.m.sel_list()) <= 1:
            self.m.sel = it
            if len(self.m.sel_list()) <= 1:
                self.m.msel = []
        self.selection_changed.emit()
        self.update()
        self.context.emit(it, self.frame(self.t(x)), e.globalPos())

    def mouseDoubleClickEvent(self, e) -> None:
        x = e.position().x()
        if x < LABEL - 4 and self.header_at(x, e.position().y()) is None:  # (the empty part of a header)
            k = self.resizable_at(e.position().y())
            if k:
                self.toggle_height(k, bool(e.modifiers() & Qt.ShiftModifier))
            return
        mk = self.marker_at(x, e.position().y())
        if mk is not None:
            self.m.sel = Item("marker", mk)
            self.marker_edit.emit()
            return
        if self.tool != "cut" and x >= LABEL and e.position().y() >= self.rows()["picture"]["y"]:
            self.play_at.emit(self.frame(self.t(x)))

    def leaveEvent(self, _e) -> None:
        self.mouse = None
        self._hover(None)
        self.update()

    def playhead_snap(self, t: float, near_px: float = 10.0) -> float:
        """Where the playhead dragged with Shift lands (as in Premiere): on the nearest cut of V2 or A1 (also the
        reference audio clips and the ranges left silent), marker, in or out point, or the start or end of the film,
        if one is within near_px of the mouse; otherwise where the mouse is."""
        m = self.m
        cands = [0.0, m.duration] + [p for p in (self.in_p, self.out_p) if p is not None]
        cands += [a for a, b, *_r in m.d["segments"]] + [b for a, b, *_r in m.d["segments"]]
        cands += [a for a, b, *_r in m.d["audio"]] + [b for a, b, *_r in m.d["audio"]]
        cands += [a for a, b, *_r in m.d["a1gaps"]] + [b for a, b, *_r in m.d["a1gaps"]]
        cands += [mt for mt, *_r in m.clip_marks()] + [mk["t"] for mk in m.model["markers"]]
        px = self.px_per_s()
        best = min(cands, key=lambda c: abs(c - t), default=None)
        return best if best is not None and abs(best - t) * px <= near_px else t

    def _seek_to(self, x: float, throttle: bool = False, snap: bool = False) -> None:
        now = time.monotonic()
        t = self.t(x)
        self.m.pos = self.frame(self.playhead_snap(t) if snap else t)
        self.move_playhead()
        if not throttle:
            self.seek.emit(self.m.pos)
        elif now - self._last_seek > 0.08:  # dragging: a quick picture at most every 80 ms
            self._last_seek = now
            self.scrub.emit(self.m.pos)

    def header_zones(self, k: str) -> dict:
        h = HEAD.get(k)
        if not h:
            return {}
        z = {"lock": (4, 24)}
        if not h.get("fixed"):
            z["tg"] = (30, 56)
        if h["v"]:
            z["eye"] = (LABEL - 32, LABEL - 10)
        else:
            z["mute"], z["solo"] = (LABEL - 56, LABEL - 35), (LABEL - 32, LABEL - 10)
        return z

    def header_at(self, x: float, y: float):
        if x >= LABEL - 4:
            return None
        rows = self.rows()
        for k in HEAD:
            r = rows[k]
            if r["y"] <= y < r["y"] + r["h"]:
                for what, (x0, x1) in self.header_zones(k).items():
                    if x0 <= x <= x1:
                        return k, what
                return None
        return None

    def header_click(self, k: str, what: str) -> None:
        st = self.trk[k]
        if what == "lock":
            if HEAD[k].get("fixed"):
                self.message.emit(T("The reference cannot be changed: its track is always locked."))
                return
            st["lock"] = not st["lock"]
            if st["lock"] and self.sel_row() == k:
                self.m.sel, self.m.msel = None, []
                self.selection_changed.emit()
        elif what == "tg":
            st["tg"] = st.get("tg") is False
        else:
            st[what] = not st[what]
            self.tracks_changed.emit()
        self.update()
