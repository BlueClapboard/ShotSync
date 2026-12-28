"""The S1 track of the timeline (a part of Timeline): the forced subtitles (output/forced_subs), above all the other
tracks while there is one. Each line of the subtitles is a block: kept (light), left out (dark) or on the edge of a
range and left out (dashed); where the reference audio plays, the track is a little blue. A click on a line keeps
it or leaves it out; its edges are dragged to stretch or shorten it. The header: where the lines come from, a menu
(▾: other subtitles, the rule, remove the track) and the eye (the line over the picture)."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen, QPolygonF

from .. import theme
from ..i18n import T
from .common import LABEL, rgba, tc

EDGE_PX = 5  # px around the edge of a line that drag it


class TimelineSubs:
    """What the S1 track draws and what the mouse does on it."""

    subs_eye = True  # the line under the playhead shown over the picture
    forced_status = ""  # the note while the lines are read, or why they cannot be ("" when they are there)
    subs_hover = None  # (key, part) of the line under the mouse

    def has_subs(self) -> bool:
        return bool(self.m.model.get("forced_subs"))

    def subs_layout(self) -> None:
        """The S1 track came or went: the canvas as high as its tracks again."""
        self.setFixedHeight(self.rows()["height"])
        if self.on_heights:
            self.on_heights()
        self.view_changed.emit()
        self.update()

    def subs_origin_text(self) -> str:
        F = self.m.model.get("forced_subs") or {}
        o = F.get("origin") or {}
        lang = o.get("language") or "und"
        if o.get("kind") == "track":
            return f"{lang} · {T('Ref.')} #{o.get('n')}"
        name = str(o.get("path") or "").replace("\\", "/").split("/")[-1]
        return f"{lang} · {name}"

    # --- drawing ----------------------------------------------------------------------------------------------

    def subs_zones(self) -> dict:
        return {"menu": (LABEL - 52, LABEL - 36), "eye": (LABEL - 32, LABEL - 10)}

    def draw_subs_header(self, g, r: dict) -> None:
        g.fillRect(QRectF(0, r["y"], LABEL - 4, r["h"]), QColor("#232323"))
        cy = r["y"] + r["h"] / 2
        g.setFont(self.font_label)
        badge = self.round_rect(g, 30, cy - 9, 26, 18)
        g.fillPath(badge, QColor(theme.FORCED["badge"]))
        g.setPen(QColor("#ffffff"))
        g.drawText(QRectF(30, cy - 9, 26, 18), Qt.AlignCenter, "S1")
        z = self.subs_zones()
        room = int(z["menu"][0] - 66)
        g.setPen(QColor("#d6d6d6"))
        two = r["h"] >= 34
        g.drawText(QPointF(62, cy + (-2 if two else 4)), g.fontMetrics().elidedText(T("Forced subs"), Qt.ElideRight, room))
        if two:
            g.setFont(self.font_small)
            g.setPen(QColor("#8a8a8a"))
            g.drawText(QPointF(62, cy + 11), g.fontMetrics().elidedText(self.subs_origin_text(), Qt.ElideRight, room))
            g.setFont(self.font_label)
        x0, x1 = z["menu"]  # ▾
        g.setPen(QPen(QColor("#cfcfcf"), 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        m = (x0 + x1) / 2
        g.drawPolyline(QPolygonF([QPointF(m - 4, cy - 2), QPointF(m, cy + 2), QPointF(m + 4, cy - 2)]))
        x0 = z["eye"][0] + 3  # the eye, as the one of V2 and V1
        c = QColor("#cfcfcf" if self.subs_eye else "#6a6a6a")
        g.save()
        g.translate(x0, cy - 8)
        g.setPen(QPen(c, 1.3))
        eye = QPainterPath()
        eye.moveTo(1.5, 8)
        eye.quadTo(8, -0.6, 14.5, 8)
        eye.quadTo(8, 16.6, 1.5, 8)
        g.drawPath(eye)
        g.setBrush(c)
        g.drawEllipse(QPointF(8, 8), 2, 2)
        if not self.subs_eye:
            g.setPen(QPen(QColor("#cfcfcf"), 1.3))
            g.drawLine(QPointF(2.5, 13.5), QPointF(13.5, 2.5))
        g.restore()

    def subs_box(self, x: dict, r: dict) -> QRectF:
        h = min(26.0, r["h"] - 8.0)
        x0, x1 = self.x(x["start"]), self.x(x["end"])
        return QRectF(x0 + 1, r["y"] + (r["h"] - h) / 2, max(x1 - x0 - 2, 2.0), h)

    def draw_subs(self, g, r: dict) -> None:
        W = self.width()
        tint = rgba(theme.FORCED["range"])
        for a, b in self.m.forced_ranges():
            if b < self.a or a > self.b:
                continue
            g.fillRect(QRectF(self.x(a), r["y"], self.x(b) - self.x(a), r["h"]), tint)
        lines = self.m.d.get("forced") or []
        if not lines:
            g.setFont(self.font_label)
            g.setPen(QColor("#8a8a8a"))
            g.drawText(QRectF(LABEL + 10, r["y"], W - LABEL - 20, r["h"]), Qt.AlignVCenter | Qt.AlignLeft,
                       self.forced_status or T("There are no lines in these subtitles."))  # fmt: skip
            return
        g.setFont(self.font_label)
        sel = self.m.forced_sel
        for x in lines:
            if x["end"] < self.a or x["start"] > self.b:
                continue
            box = self.subs_box(x, r)
            path = self.round_rect(g, box.x(), box.y(), box.width(), box.height(), 3)
            if x["on"]:
                g.fillPath(path, QColor(theme.FORCED["on"]))
                ink = QColor(theme.FORCED["on_text"])
            elif x["place"] == "edge":
                pen = QPen(QColor(theme.FORCED["edge"]), 1, Qt.DashLine)
                pen.setDashPattern([3, 2])
                g.setPen(pen)
                g.setBrush(Qt.NoBrush)
                g.drawPath(path)
                ink = QColor(theme.FORCED["edge"])
            else:
                g.fillPath(path, QColor(theme.FORCED["off"]))
                ink = QColor(theme.FORCED["off_text"])
            if x["edited"]:  # (changed by hand: the white line of "Edited")
                g.fillRect(QRectF(box.x() + 2, box.y(), max(box.width() - 4, 1), 2), QColor("#ffffff"))
            if box.width() > 16:
                text = " ".join(x["text"].split())
                g.setPen(ink)
                g.drawText(box.adjusted(6, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft,
                           g.fontMetrics().elidedText(text, Qt.ElideRight, int(box.width() - 10)))  # fmt: skip
            if sel is not None and abs(x["a"] - sel[0]) < 1e-6 and abs(x["b"] - sel[1]) < 1e-6:
                g.setBrush(Qt.NoBrush)  # (a dark ring, then the white one: seen on a light line too)
                g.setPen(QPen(QColor("#111111"), 2))
                g.drawPath(self.round_rect(g, box.x() - 1, box.y() - 1, box.width() + 2, box.height() + 2, 4))
                g.setPen(QPen(QColor(theme.EDITOR["selection"]), 2))
                g.drawPath(self.round_rect(g, box.x() - 3, box.y() - 3, box.width() + 6, box.height() + 6, 5))
        hv = self.subs_hover
        d = self.drag
        if d and d.get("subs") and d.get("part") in ("start", "end"):
            hv = (d["subs"], d["part"])
        if hv and hv[1] in ("start", "end"):
            x = self.m.forced_line(hv[0])
            if x is not None:
                box = self.subs_box(x, r)
                ex = box.x() - 1 if hv[1] == "start" else box.right() + 1
                g.fillRect(QRectF(round(ex) - 1, r["y"] + 1, 3, r["h"] - 2), QColor("#ffffff"))

    # --- the mouse ----------------------------------------------------------------------------------------------

    def in_subs(self, y: float) -> bool:
        r = self.rows().get("subs")
        return bool(r and r["y"] <= y < r["y"] + r["h"])

    def subs_hit(self, x: float, y: float):
        """(key, part) of the line under (x, y): part 'start' / 'end' (its edges) or 'body'; None."""
        if not self.in_subs(y) or x < LABEL:
            return None
        r = self.rows()["subs"]
        best = None
        for ln in self.m.d.get("forced") or []:
            if ln["end"] < self.a or ln["start"] > self.b:
                continue
            box = self.subs_box(ln, r)
            if not box.adjusted(-EDGE_PX, 0, EDGE_PX, 0).contains(QPointF(x, y)):
                continue
            key = (ln["a"], ln["b"])
            if box.width() > 3 * EDGE_PX and abs(x - box.x()) <= EDGE_PX:
                return key, "start"
            if box.width() > 3 * EDGE_PX and abs(x - box.right()) <= EDGE_PX:
                return key, "end"
            if box.x() <= x <= box.right():
                best = (key, "body")
        return best

    def subs_header_at(self, x: float, y: float):
        if not self.in_subs(y) or x >= LABEL - 4:
            return None
        return next((k for k, (x0, x1) in self.subs_zones().items() if x0 <= x <= x1), None)

    def subs_cursor(self, x: float, y: float):
        """The cursor over S1, or None when the mouse is not on it."""
        if not self.in_subs(y):
            if self.subs_hover is not None:
                self.subs_hover = None
                self.update()
            return None
        hit = self.subs_hit(x, y)
        if hit != self.subs_hover:
            self.subs_hover = hit
            self.update()
        if self.subs_header_at(x, y):
            return Qt.PointingHandCursor
        if hit and hit[1] in ("start", "end"):
            return Qt.SizeHorCursor
        if hit:
            return Qt.PointingHandCursor
        return Qt.ArrowCursor

    def subs_press(self, x: float, y: float, e) -> bool:
        """A click on S1 (True when it was there)."""
        if not self.in_subs(y):
            return False
        hd = self.subs_header_at(x, y)
        if hd == "menu":
            self.forced_menu.emit(self.mapToGlobal(QPointF(x, y).toPoint()))
            return True
        if hd == "eye":
            self.subs_eye = not self.subs_eye
            self.forced_changed.emit()
            self.update()
            return True
        if x < LABEL:
            return True
        hit = self.subs_hit(x, y)
        if hit is None:  # (between the lines: the playhead goes there, nothing selected)
            self.m.forced_sel = None
            self._seek_to(x)
            self.forced_changed.emit()
            self.update()
            return True
        key, part = hit
        self.m.sel, self.m.msel = None, []
        self.m.forced_sel = key
        self.drag = {"x": x, "a": self.a, "moved": False, "subs": key, "part": part, "base": self.m.snapshot()}
        self.selection_changed.emit()
        self.update()
        return True

    def _subs_snap(self, t: float, key) -> float:
        """Where a dragged edge lands: near (8 px) the line's own times in the subtitles, the edges of the ranges
        with the reference audio, the playhead or the edges of the other lines kept; else where the mouse is."""
        if not self.snap:
            return t
        x = self.m.forced_line(key)
        cands = [key[0], key[1], self.m.pos] + [p for a, b in self.m.forced_ranges() for p in (a, b)]
        cands += [p for ln in self.m.d.get("forced") or [] if ln["on"] and ln is not x for p in (ln["start"], ln["end"])]
        best = min(cands, key=lambda c: abs(c - t))
        return best if abs(best - t) * self.px_per_s() <= 8 else t

    def subs_drag(self, d: dict, x: float) -> None:
        if abs(x - d["x"]) > 3:
            d["moved"] = True
        if not d["moved"] or d["part"] not in ("start", "end"):
            return
        m = self.m
        m.restore(d["base"])
        ln = m.forced_line(d["subs"])
        if ln is None:
            return
        frame = 1.0 / m.fps
        kept = sorted((o for o in m.d.get("forced") or [] if o["on"] and o is not ln), key=lambda o: o["start"])
        t = self._subs_snap(self.t(x), d["subs"])
        if d["part"] == "start":
            lo = max([0.0] + [o["end"] for o in kept if o["end"] <= ln["start"] + 1e-6])  # (not over the line before)
            start, end = max(lo, min(t, ln["end"] - frame)), ln["end"]
        else:
            hi = min([m.duration] + [o["start"] for o in kept if o["start"] >= ln["end"] - 1e-6])
            start, end = ln["start"], min(hi, max(t, ln["start"] + frame))
        m.forced_edges(d["subs"], start, end)
        m.derive()
        d["label"] = f"{tc(start, m.fps)} – {tc(end, m.fps)}"
        self.forced_changed.emit()
        self.update()

    def subs_release(self, d: dict, x: float) -> None:
        m = self.m
        if d["moved"] and d["part"] in ("start", "end"):
            m.end_drag(d["base"])
        elif not d["moved"]:  # a click: the line kept or left out
            ln = m.forced_line(d["subs"])
            if ln is not None:
                m.do(m.forced_toggle, d["subs"], not ln["on"])
        self.forced_changed.emit()
        self.selection_changed.emit()
        self.update()
