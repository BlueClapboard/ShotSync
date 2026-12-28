"""Drawing the timeline (a part of Timeline)."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen, QPolygonF, QTransform

from ...audio import fadecurve
from .. import theme
from ..i18n import T
from .common import GAP, HEAD, LABEL, RULER, SR, STRIP, rgba, tc, tc_samples
from .wave import Wave


class TimelineDrawing:
    """How the timeline draws itself: the tracks once into a picture (paint_scene), the playhead over it (draw_playhead)."""

    def paint_scene(self, g) -> None:
        """Everything but the playhead."""
        g.setRenderHint(QPainter.Antialiasing, True)
        W, rows = self.width(), self.rows()
        g.fillRect(0, 0, W, self.height(), QColor(theme.EDITOR["background"]))
        if "subs" in rows:  # S1: the forced subtitles (subs)
            r = rows["subs"]
            g.fillRect(QRectF(LABEL, r["y"], W - LABEL - 8, r["h"]), QColor(theme.EDITOR["track"]))
            g.fillRect(QRectF(0, r["y"] + r["h"], W, GAP), QColor(theme.EDITOR["track_gap"]))
            self.draw_subs_header(g, r)
        for k, _label, _h in theme.TRACKS:
            r = rows[k]
            g.fillRect(QRectF(LABEL, r["y"], W - LABEL - 8, r["h"]), QColor(theme.EDITOR["track_sync" if k == "sync" else "track"]))
            gap = QColor(theme.EDITOR["track_gap"])
            if k == self.height_hover:  # (its lower edge under the mouse: it can be dragged)
                gap = gap.lighter(220)
            g.fillRect(QRectF(0, r["y"] + r["h"], W, GAP), gap)
            self.draw_header(g, k, r)
        self.draw_ruler(g, W)
        g.save()
        g.setClipRect(QRectF(LABEL, 0, W - LABEL - 8, self.height()))
        if "subs" in rows:
            self.draw_subs(g, rows["subs"])
        self.draw_sync(g, rows["sync"])
        self.draw_clip(g, 0, self.m.duration, rows["frames"], theme.CLIP_COLORS["ref"], self.reference.replace("\\", "/").split("/")[-1])
        self.draw_picture(g, rows["picture"])
        self.draw_source_audio(g, rows["source"])
        self.draw_reference_audio(g, rows["reference"])
        self.draw_locked(g, rows)
        xe = self.x(self.m.duration)  # past the end of the film
        if xe < W - 8:
            y0 = rows.get("subs", rows["sync"])["y"]
            g.fillRect(QRectF(max(xe, LABEL), y0, W, rows["height"] - y0), rgba("rgba(0,0,0,.35)"))
            g.fillRect(QRectF(round(xe), y0, 1, rows["height"] - y0), rgba("rgba(255,255,255,.25)"))
        self.draw_clip_marks(g, rows)
        self.draw_selection(g, rows)
        self.draw_markers(g, rows)
        r_io = self.in_out()
        if r_io:  # the range between the in and out points: lighter over the tracks
            g.fillRect(QRectF(self.x(r_io[0]), RULER, self.x(r_io[1]) - self.x(r_io[0]), rows["height"] - RULER), rgba("rgba(255,255,255,.035)"))
        g.restore()
        self.draw_in_out(g)
        self.draw_lines(g, rows)
        self.draw_drag_label(g)

    def draw_locked(self, g, rows: dict) -> None:
        """Diagonal lines over the whole of a track locked by the user (clips and gaps), as Premiere marks it; not
        over the reference tracks, which are always locked."""
        brush = QBrush(rgba("rgba(255,255,255,.22)"), Qt.BDiagPattern)
        brush.setTransform(QTransform().scale(1.6, 1.6))
        for k in ("picture", "source"):
            if self.locked(k) and not HEAD[k].get("fixed"):
                r = rows[k]
                g.fillRect(QRectF(LABEL, r["y"], self.track_width(), r["h"]), brush)

    def draw_selection(self, g, rows: dict) -> None:
        m = self.m
        if self.track_sel:  # the tool A: what it would move
            row, idx = self.track_sel
            r = rows[row]
            items = m.d["segments"] if row == "picture" else m.d["audio"]
            for i in idx:
                if not 0 <= i < len(items):  # (an edit changed the clips meanwhile)
                    continue
                a, b = items[i][0], items[i][1]
                g.fillPath(self.round_rect(g, self.x(a) + 1, r["y"] + 2, max(self.x(b) - self.x(a) - 2, 2), r["h"] - 4), rgba("rgba(255,255,255,.14)"))
        many = m.sel_list()
        pen = QPen(QColor("#ffffff"), 2)
        if len(many) > 1:
            dash = QPen(QColor("#ffffff"), 2, Qt.DashLine)
            dash.setDashPattern([2.5, 2])
            for it in many:
                row = "picture" if it.kind == "segment" else "source"
                if it.kind == "gap":
                    a, b = it.a, it.b
                else:
                    i = m.model["segments"].index(it.obj) if row == "picture" else m.group_index(it.obj)
                    a, b = m.span(row, i)
                r = rows[row]
                p = self.round_rect(g, self.x(a) + 1, r["y"] + 1, max(self.x(b) - self.x(a) - 2, 2), r["h"] - 2, 4)
                g.fillPath(p, rgba("rgba(255,255,255,.10)"))
                g.setPen(dash if it.kind == "gap" else pen)
                g.setBrush(Qt.NoBrush)
                g.drawPath(p)
            return
        if m.sel and m.sel.kind == "ref":  # (the clip of V1 or A2: the whole film)
            r = rows[m.sel.track]
            x0, x1 = max(self.x(0), LABEL - 2), min(self.x(m.duration), self.width() + 2)
            g.setPen(pen)
            g.setBrush(Qt.NoBrush)
            g.drawPath(self.round_rect(g, x0 + 1, r["y"] + 1, max(x1 - x0 - 2, 2), r["h"] - 2, 4))
        rng = m.sel_range()
        if rng and m.sel:
            r = rows["picture" if self.sel_row() == "picture" else "source"]
            x0, x1 = self.x(rng[0]), self.x(rng[1])
            if m.sel.kind == "gap":
                pen = QPen(QColor("#ffffff"), 2, Qt.DashLine)
                pen.setDashPattern([2.5, 2])
            g.setPen(pen)
            g.setBrush(Qt.NoBrush)
            g.drawPath(self.round_rect(g, x0 + 1, r["y"] + 1, max(x1 - x0 - 2, 2), r["h"] - 2, 4))
        # the fade handles of the clip under the mouse or selected
        show = set()
        if self.hover_clip >= 0:
            show.add(self.hover_clip)
        if m.sel and m.sel.kind == "clip" and len(many) <= 1:
            show.add(m.group_index(m.sel.obj))
        if self.drag and self.drag.get("kind") == "fade":
            show.add(self.drag["i"])
        r = rows["source"]
        for i in show:
            if 0 <= i < len(m.d["audio"]):
                for hx, _side in self.fade_handles(i):
                    g.fillRect(QRectF(hx - 4, r["y"] + 1.5 + STRIP + 2, 8, 8), QColor("#d9d9d9"))
                    g.setPen(QPen(QColor("#111111"), 1))
                    g.drawRect(QRectF(hx - 3.5, r["y"] + 1.5 + STRIP + 2.5, 7, 7))

    def draw_in_out(self, g) -> None:
        r = self.in_out()
        if not r:
            return
        x0, x1 = max(LABEL, self.x(r[0])), min(LABEL + self.track_width(), self.x(r[1]))
        if x1 > x0:
            g.fillRect(QRectF(x0, RULER - 9, x1 - x0, 9), rgba("rgba(255,255,255,.16)"))
        g.setPen(QPen(QColor("#e8e8e8"), 1.5))

        def bracket(t, direction):
            if t < self.a or t > self.b:
                return
            x = round(self.x(t)) + 0.5
            g.drawPolyline(QPolygonF([QPointF(x + direction * 5, RULER - 10), QPointF(x, RULER - 10), QPointF(x, RULER), QPointF(x + direction * 5, RULER)]))

        if self.in_p is not None:
            bracket(self.in_p, 1)
        if self.out_p is not None:
            bracket(self.out_p, -1)

    def draw_clip_marks(self, g, rows: dict) -> None:
        sel = self.m.sel
        for t, mk, row, _obj in self.m.clip_marks():
            if t < self.a or t > self.b:
                continue
            r = rows[row]
            x = round(self.x(t)) + 0.5
            col = QColor(mk.get("color") or theme.MARKER_COLORS[0])
            chosen = sel is not None and sel.kind == "marker" and sel.obj is mk
            line = QColor(col)
            line.setAlphaF(0.9 if chosen else 0.5)
            g.setPen(QPen(line, 1))
            g.drawLine(QPointF(x, r["y"] + STRIP + 2), QPointF(x, r["y"] + r["h"] - 2))
            y = r["y"] + 2.5
            g.setPen(QPen(QColor("#ffffff"), 1.5) if chosen else Qt.NoPen)
            g.setBrush(col)
            g.drawPolygon(QPolygonF([QPointF(x - 5, y), QPointF(x + 5, y), QPointF(x + 5, y + 7), QPointF(x, y + 11), QPointF(x - 5, y + 7)]))
            if mk.get("text"):
                g.setFont(self.font_small)
                w = g.fontMetrics().horizontalAdvance(mk["text"])
                if self.x(t) + 10 + w < self.width() - 10:
                    g.fillRect(QRectF(x + 7, y, w + 8, 12), rgba("rgba(20,22,26,.85)"))
                    g.setPen(col)
                    g.drawText(QPointF(x + 11, y + 10), mk["text"])

    def draw_lines(self, g, rows: dict) -> None:
        """The edge ready to be dragged (or being dragged), where the cut tool would cut, the box being dragged."""
        d = self.drag
        e = None
        if d and d.get("kind") == "edge":
            e = (d["row"], self.m.span(d["row"], d["i"])[0 if d["side"] == "start" else 1])
        elif not d and self.edge:
            e = (self.edge["row"], self.edge["t"])
        if e:
            r = rows[e[0]]
            x = round(self.x(e[1])) + 0.5
            g.fillRect(QRectF(x - 1.5, r["y"] - 3, 3, r["h"] + 6), QColor("#ffffff"))
        if self.cut_at:
            it, t = self.cut_at
            r = rows["picture" if it.kind == "segment" else "source"]
            x = round(self.x(t)) + 0.5
            pen = QPen(rgba("rgba(255,255,255,.8)"), 1, Qt.DashLine)
            pen.setDashPattern([4, 3])
            g.setPen(pen)
            g.drawLine(QPointF(x, RULER), QPointF(x, rows["height"] - GAP))
            g.fillRect(QRectF(x - 1, r["y"] - 3, 2, r["h"] + 6), QColor("#ffffff"))
        if d and d.get("box") and d.get("moved") and d.get("x1") is not None:
            xs = self.x(d["tx"]) if "tx" in d else d["x"]  # (where it started: the view may have moved)
            x0, y0 = max(LABEL, min(xs, d["x1"])), min(d["y"], d["y1"])
            w, h = abs(d["x1"] - xs), abs(d["y1"] - d["y"])
            g.fillRect(QRectF(x0, y0, w, h), rgba("rgba(45,140,235,.15)"))
            g.setPen(QPen(rgba("rgba(120,180,255,.9)"), 1))
            g.setBrush(Qt.NoBrush)
            g.drawRect(QRectF(x0 + 0.5, y0 + 0.5, w, h))

    def draw_drag_label(self, g) -> None:
        d = self.drag
        if not d or not d.get("moved") or not d.get("label") or not self.mouse:
            return
        g.setFont(self.font_label)
        w = g.fontMetrics().horizontalAdvance(d["label"]) + 12
        x = min(self.mouse[0] + 14, self.width() - w - 10)
        y = max(2, self.mouse[1] - 30)
        p = self.round_rect(g, x, y, w, 20, 4)
        g.fillPath(p, rgba("rgba(12,12,12,.9)"))
        g.setPen(QPen(QColor("#2d8ceb"), 1))
        g.drawPath(p)
        g.setPen(QColor("#ffffff"))
        g.drawText(QRectF(x, y, w, 20), Qt.AlignCenter, d["label"])

    def round_rect(self, g, x, y, w, h, r=3.0) -> QPainterPath:
        p = QPainterPath()
        p.addRoundedRect(QRectF(x, y, w, h), r, r)
        return p

    def draw_header(self, g, k: str, r: dict) -> None:
        g.fillRect(QRectF(0, r["y"], LABEL - 4, r["h"]), QColor("#232323"))
        cy = r["y"] + r["h"] / 2
        g.setFont(self.font_label)
        if k == "sync":
            g.setPen(QColor("#8a8a8a"))
            g.drawText(QPointF(32, cy + 4), T("Sync"))
            return
        h, st = HEAD[k], self.trk[k]
        col = QColor("#7a7a7a" if h.get("fixed") else "#cfcfcf")
        # the lock
        g.save()
        g.translate(6, cy - 8)
        g.setPen(QPen(col, 1.3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        body = QPainterPath()
        body.addRoundedRect(QRectF(3.5, 7, 9, 6.6), 1.3, 1.3)
        shackle = QPainterPath()
        shackle.moveTo(5.5, 7)
        if st["lock"]:
            shackle.lineTo(5.5, 5.2)
            shackle.arcTo(QRectF(5.5, 2.7, 5, 5), 180, -180)
            shackle.lineTo(10.5, 7)
            g.fillPath(body, col)
        else:
            shackle.lineTo(5.5, 4.4)
            shackle.arcTo(QRectF(5.5, 1.9, 5, 5), 180, -180)
        g.setBrush(Qt.NoBrush)
        g.drawPath(body)
        g.drawPath(shackle)
        g.restore()
        # the badge: the track is active (blue) or not for ↑/↓ and Ctrl+K
        on = h.get("fixed") or st.get("tg") is not False
        badge = self.round_rect(g, 30, cy - 9, 26, 18)
        if on:
            g.fillPath(badge, QColor(theme.EDITOR["badge_fixed"] if h.get("fixed") else theme.EDITOR["badge_on"]))
        else:
            g.setPen(QPen(QColor(theme.EDITOR["badge_off"]), 1))
            g.drawPath(badge)
        g.setPen(QColor("#ffffff" if on else "#8a8a8a"))
        g.drawText(QRectF(30, cy - 9, 26, 18), Qt.AlignCenter, h["id"])
        z = self.header_zones(k)
        room = (z["eye"][0] if h["v"] else z["mute"][0]) - 66
        name = g.fontMetrics().elidedText(T(next(x[1] for x in theme.TRACKS if x[0] == k)), Qt.ElideRight, int(room))
        g.setPen(QColor("#d6d6d6"))
        g.drawText(QPointF(62, cy + 4), name)
        if h["v"]:
            x0 = z["eye"][0] + 3
            c = QColor("#cfcfcf" if st["eye"] else "#6a6a6a")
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
            if not st["eye"]:
                g.setPen(QPen(QColor("#cfcfcf"), 1.3))
                g.drawLine(QPointF(2.5, 13.5), QPointF(13.5, 2.5))
            g.restore()
        else:
            for key, letter, oncol in (("mute", "M", "#2fb06a"), ("solo", "S", "#e8c93a")):
                x0, x1 = z[key]
                p = self.round_rect(g, x0, cy - 8, x1 - x0, 16)
                if st[key]:
                    g.fillPath(p, QColor(oncol))
                else:
                    g.setPen(QPen(QColor("#5a5a5a"), 1))
                    g.setBrush(Qt.NoBrush)
                    g.drawPath(p)
                g.setPen(QColor("#111111" if st[key] else "#cfcfcf"))
                g.drawText(QRectF(x0, cy - 8, x1 - x0, 16), Qt.AlignCenter, letter)

    def draw_ruler(self, g, W: int) -> None:
        span, fps = self.b - self.a, self.m.fps
        px_s = self.track_width() / span
        g.fillRect(QRectF(LABEL, 0, W - LABEL - 8, RULER), QColor("#1d1d1d"))
        g.setFont(self.font_label)
        fm = g.fontMetrics()
        if px_s / fps >= (90 if self.audio_units else 240):  # (in the audio units, as soon as a frame is wide)
            self.draw_ruler_samples(g, W, px_s)
            return
        # the marks on round timecodes (frames of the nominal rate, as tc writes them: 0:02:00:00, not the frame of
        # 120 s of clock, 0:01:59:21 at 23.976)
        nom = round(fps)
        steps = [1, 2, 5, 10, nom // 2] + [nom * s for s in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600)]
        step = next((s for s in steps if s / fps * px_s >= 90), steps[-1])
        n = math.ceil(self.a * fps / step - 1e-9) * step
        while n / fps <= self.b + 1e-9:
            t = n / fps
            x = round(self.x(t)) + 0.5
            g.setPen(QPen(QColor("#4a4a4a"), 1))
            g.drawLine(QPointF(x, RULER - 6), QPointF(x, RULER))
            label = (tc_samples if self.audio_units else tc)(t, fps)
            w = fm.horizontalAdvance(label)
            g.setPen(QColor("#9a9a9a"))
            g.drawText(QPointF(min(max(x - w / 2, LABEL), W - 8 - w), RULER / 2 + 2), label)
            n += step
        if px_s / fps >= 6:  # single frames when they are wider than 6 px
            g.setPen(QPen(QColor("#2c313a"), 1))
            n = math.ceil(self.a * fps)
            while n / fps <= self.b:
                x = round(self.x(n / fps)) + 0.5
                g.drawLine(QPointF(x, RULER - 3), QPointF(x, RULER))
                n += 1

    def draw_ruler_samples(self, g, W: int, px_s: float) -> None:
        """Very close: hh:mm:ss:sample of that second (48 kHz), as Premiere."""
        pxS, fps = px_s / SR, self.m.fps
        steps = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 24000]
        step = next((s for s in steps if s * pxS >= 110), 48000)
        nom = round(fps)
        sec_len = nom / fps
        fm = g.fontMetrics()
        sec = math.floor(math.floor(self.a * fps + 1e-6) / nom)
        while sec * sec_len <= self.b:
            base = sec * sec_len
            m = max(0, math.ceil((self.a - base) * SR / step))
            while base + m * step / SR <= min(self.b, base + sec_len) + 1e-9:
                t, r = base + m * step / SR, m * step
                m += 1
                if r > 0 and base + sec_len - t < step / SR / 2:
                    continue
                x = round(self.x(t)) + 0.5
                g.setPen(QPen(QColor("#4a4a4a"), 1))
                g.drawLine(QPointF(x, RULER - 6), QPointF(x, RULER))
                label = f"{sec // 3600:02d}:{sec // 60 % 60:02d}:{sec % 60:02d}:{r:05d}"
                w = fm.horizontalAdvance(label)
                g.setPen(QColor("#9a9a9a"))
                g.drawText(QPointF(min(max(x - w / 2, LABEL), W - 8 - w), RULER / 2 + 2), label)
            sec += 1
        g.setPen(QPen(QColor("#8a8f98"), 1))  # the frame edges stay visible, brighter
        k = math.ceil(self.a * fps)
        while k / fps <= self.b:
            x = round(self.x(k / fps)) + 0.5
            g.drawLine(QPointF(x, RULER - 10), QPointF(x, RULER))
            k += 1

    def _on(self, a: float, b: float) -> bool:
        return not (b < self.a or a > self.b)

    MARK_PX = 2  # device pixels: the least width of a mark of the Sync bar (a difference, the reference audio)

    @staticmethod
    def sync_span(x0: float, x1: float, dpr: float, mark: bool = False) -> tuple:
        """Where a range of the Sync bar goes, in whole device pixels (x0, x1: its logical x): ranges that touch
        share their edge pixel, so nothing of the background shows between them at any screen scale (100 %,
        125 %, 150 %...). A mark at least MARK_PX wide, centred on its time: marks of the same time take the same
        pixels whatever their kind."""
        p0, p1 = round(x0 * dpr), round(x1 * dpr)
        if mark and p1 - p0 < TimelineDrawing.MARK_PX:
            p0 = round((x0 + x1) / 2 * dpr - TimelineDrawing.MARK_PX / 2)
            p1 = p0 + TimelineDrawing.MARK_PX
        return p0, max(p1, p0 + 1)

    def draw_sync(self, g, r: dict) -> None:
        """The Sync bar: the picture above, the sound below. Drawn in whole device pixels and without smoothing
        (sync_span), whatever the scale of the screen."""
        from PySide6.QtCore import QRect

        d = self.m.d
        dev = g.device()
        dpr = float(dev.devicePixelRatioF()) if dev is not None else 1.0
        lh = max(4.0, (r["h"] - 8) / 2)  # (the two lanes grow with the bar)
        lanes = []
        for top in (r["y"] + 3, r["y"] + 5 + lh):
            y0, y1 = round(top * dpr), round((top + lh) * dpr)
            lanes.append((y0, max(1, y1 - y0)))
        lane1, lane2 = lanes
        C = theme.SYNC_COLORS
        g.save()
        g.setRenderHint(QPainter.Antialiasing, False)
        g.scale(1 / dpr, 1 / dpr)

        def fill(a, b, col, lane, mark=False):
            if not self._on(a, b):
                return
            p0, p1 = self.sync_span(self.x(a), self.x(b), dpr, mark)
            g.fillRect(QRect(p0, lane[0], p1 - p0, lane[1]), QColor(col))

        for a, b, *_r in d["segments"]:
            fill(a, b, C["ok"], lane1)
        for a, b, *_r in d["differences"]:
            fill(a, b, C["diff"], lane1, True)
        for a, b in self.m.unverified_picture_ranges():  # (the picture's: they do not move with the audio)
            fill(a, b, C["unverified"], lane1)
        for G in self.m.groups:
            for f in G["frags"]:
                fill(f["start"], f["end"], C["srcaudio"] if f.get("measured") == "unverified" else C["ok"], lane2)
        for a, b, blank in d["a1gaps"]:  # (over the clips: seen in the whole film)
            if not blank and b - a > 0.02:
                fill(a, b, C["referenceaudio"], lane2, True)
        g.restore()

    def draw_clip(self, g, a: float, b: float, r: dict, colors, label: str = "") -> dict:
        """A clip as Premiere draws it: a box with a darker strip on top with its name; returns where its
        content goes."""
        x0, x1 = self.x(a), self.x(b)
        w, y, h = max(x1 - x0, 1), r["y"] + 1.5, r["h"] - 3
        box = self.round_rect(g, x0 + 0.5, y, w - 1, h)
        g.save()
        g.fillPath(box, QColor(colors[0]))
        g.setClipPath(box, Qt.IntersectClip)
        g.fillRect(QRectF(x0, y, w, STRIP), QColor(colors[1]))
        if label and w > 24:
            g.setFont(self.font_small)
            g.setPen(QColor("#ffffff"))
            g.drawText(QPointF(max(x0, LABEL) + 5, y + STRIP / 2 + 4), label)
        g.restore()
        g.setPen(QPen(rgba("rgba(0,0,0,.6)"), 1))
        g.setBrush(Qt.NoBrush)
        g.drawPath(box)
        return {"y": y + STRIP, "h": h - STRIP, "x0": x0, "x1": x1}

    def draw_picture(self, g, r: dict) -> None:
        d = self.m.d
        for i, (a, b, off) in enumerate(d["segments"]):
            if not self._on(a, b):
                continue
            c = self.draw_clip(g, a, b, r, theme.CLIP_COLORS["src"], self.source_name())
            if d["segments_edited"][i]:
                g.fillRect(QRectF(c["x0"] + 1, r["y"] + 1.5, max(c["x1"] - c["x0"] - 2, 1), 2), QColor("#f2f2f2"))

    def reference_drawn_gain(self, p0: float, p1: float, gg: float, D: float, wave: Wave) -> float:
        """The gain (dB) the reference audio of the range [p0, p1) is drawn with: the one it plays with in the editor
        (playback/graphs): the level found for the range, as the export's, or, while it is not known, the level of
        the reference audio for all of it and the one set here; raised above the original, not above -1 dBFS."""
        from ...playback.graphs import CLIP_CEILING

        lv = self.gap_level(p0, p1) if self.gap_level else None
        db = float(lv) if lv is not None else self.reference_gain_db + gg
        if db > 0:
            peak = wave.peak(p0 - D, p1 - D)
            if peak and peak * 10 ** (db / 20) > CLIP_CEILING:
                db = max(20 * math.log10(CLIP_CEILING / peak), 0.0)
        return db

    @staticmethod
    def no_wave_text(w: Wave) -> str:
        """What a track without its waveform says: that it is being prepared (the first time the editor reads the
        whole audio, minutes), or that there is no saved audio to draw it."""
        return T("Preparing the waveform…") if w.loading else T("No saved audio to draw the waveform (analyse again).")

    def draw_wave(self, g, r: dict, wave: Wave, t0: float, t1: float, A: float, k: float, color: str, gain_db=0.0) -> None:
        if wave is None or wave.mm is None:
            return
        gain = 10 ** ((gain_db or 0) / 20)
        x0 = max(LABEL, math.floor(self.x(t0)))
        x1 = min(LABEL + self.track_width(), math.ceil(self.x(t1)))
        if x1 <= x0:
            return
        mid, half = r["y"] + r["h"] / 2, r["h"] / 2 - 3

        def y(v):
            return mid - max(-1.0, min(1.0, v * gain)) * half

        def U(t):
            return (t - A) * k

        sec_px = abs(U(self.t(x0 + 1)) - U(self.t(x0)))
        col = rgba(color)
        g.save()
        g.setClipRect(QRectF(x0, r["y"], x1 - x0, r["h"]), Qt.IntersectClip)
        if sec_px < 1 / wave.rate:
            mc = QColor(col)
            mc.setAlphaF(col.alphaF() * 0.35)
            g.fillRect(QRectF(x0, round(mid), x1 - x0, 1), mc)
        if sec_px * SR < 1:  # closer than one sample per pixel: the wave through its samples
            n0 = math.floor(U(self.t(x0)) * SR) - 1
            n1 = math.ceil(U(self.t(x1)) * SR) + 1
            # (of the channel with the most signal in the part shown: a real wave at its real level)
            ch = wave.loudest(min(n0, n1) / SR, max(n0, n1) / SR)
            pts = [] if ch is not None else None
            for n in range(min(n0, n1), max(n0, n1) + 1) if ch is not None else ():
                v = wave.fine_sample(n, ch)
                if v is None:
                    pts = None
                    break
                pts.append(QPointF(self.x(n / SR / k + A), y(v)))
            if pts:
                g.setPen(QPen(col, 1.2))
                g.drawPolyline(QPolygonF(pts))
                if 1 / (sec_px * SR) >= 6:
                    for p in pts:
                        g.fillRect(QRectF(p.x() - 1.5, p.y() - 1.5, 3, 3), col)
                g.restore()
                return
        g.setRenderHint(QPainter.Antialiasing, False)
        mm, rate, n = wave.mm, wave.rate, wave.n
        for x in range(int(x0), int(x1)):
            ua, ub = U(self.t(x)), U(self.t(x + 1))
            u0, u1 = min(ua, ub), max(ua, ub)
            pair = wave.fine_range(u0, u1) if sec_px < 1 / rate else None
            if pair is None:
                i0, i1 = math.floor(u0 * rate), math.ceil(u1 * rate)
                if i1 <= 0 or i0 >= n:
                    continue
                i0, i1 = max(0, i0), min(n, max(i1, i0 + 1))
                part = mm[i0:i1]
                pair = (part[:, 0].min() / 127, part[:, 1].max() / 127)
            ya, yb = y(pair[1]), y(pair[0])
            g.fillRect(QRectF(x, ya, 1, max(1.0, yb - ya)), col)
        g.restore()

    def source_name(self) -> str:
        """The name of the source file: the name of its clips (as Premiere)."""
        return (self.source or "").replace("\\", "/").split("/")[-1]

    def audio_vs_picture(self, a: float, b: float, A: float):
        """How far (ms) the audio of a clip is from the picture of the segment that overlaps it most; None
        without picture over it."""
        best, most = None, 0.0
        for sa, sb, off in self.m.d["segments"]:
            o = min(b, sb) - max(a, sa)
            if o > most:
                most, best = o, off
        return None if best is None else (A - best) * 1000

    def draw_source_audio(self, g, r: dict) -> None:
        d, M = self.m.d, self.m.model
        w, wt = self.waves["source"], self.waves["reference"]
        for p0, p1, blank in d["a1gaps"]:
            if not self._on(p0, p1):
                continue
            if not blank:
                if p1 - p0 > 0.02:
                    gg = sum(float(e["gain_db"]) for e in M["gap_gains"] if p0 <= e["t"] < p1)
                    D = self.m.gap_offset_at(p0, p1)  # (a reference audio clip moved: audio/refpieces)
                    c = self.draw_clip(g, p0, p1, r, theme.CLIP_COLORS["reference"],
                                       T("Reference audio") + (f" · {D * 1000:+.1f} ms" if abs(D) > 1e-9 else "")
                                       + (f" · {'+' if gg > 0 else ''}{gg:g} dB" if gg else ""))  # fmt: skip
                    self.draw_wave(g, c, wt, max(p0, self.a), min(p1, self.b), D, 1, "rgba(205,224,245,.75)",
                                   self.reference_drawn_gain(p0, p1, gg, D, wt))  # fmt: skip
                    self.draw_eq_mark(g, p0, p1, r)
                continue
            x0, x1 = max(self.x(p0), LABEL), min(self.x(p1), LABEL + self.track_width())
            pen = QPen(rgba("rgba(255,255,255,.18)"), 1, Qt.DashLine)
            pen.setDashPattern([3, 3])
            g.setPen(pen)
            g.setBrush(Qt.NoBrush)
            g.drawRect(QRectF(round(x0) + 0.5, r["y"] + 2.5, max(round(x1 - x0) - 1, 1), r["h"] - 5))
            if x1 - x0 > 60:
                g.setFont(self.font_small)
                g.setPen(QColor("#7d7d7d"))
                g.drawText(QPointF(x0 + 6, r["y"] + STRIP / 2 + 5), T("Silence"))
        for i, (a, b, _m, A) in enumerate(d["audio"]):
            if not self._on(a, b):
                continue
            gain = d["audio_gain"][i]
            dd = self.audio_vs_picture(a, b, A)
            v = "" if dd is None else " · " + ("0 ms" if abs(dd) < 0.05 else f"{'+' if dd > 0 else '−'}{abs(dd):.1f} ms")
            c = self.draw_clip(g, a, b, r, theme.CLIP_COLORS["audio"],
                               f"{self.source_name()}{v}" + (f" · {'+' if gain > 0 else ''}{gain:g} dB" if gain else ""))  # fmt: skip
            for f in self.m.groups[i]["frags"]:
                if f.get("measured") != "unverified":
                    continue
                q0, q1 = self.x(f["start"]), self.x(f["end"])
                g.fillRect(QRectF(q0, c["y"], max(q1 - q0, 1), c["h"] - 1), QColor(theme.SOURCE_AUDIO))
                g.fillRect(QRectF(q0, c["y"], max(q1 - q0, 1), 3), rgba("rgba(239,90,82,.7)"))
            if d["audio_edited"][i]:
                g.fillRect(QRectF(c["x0"] + 1, r["y"] + 1.5, max(c["x1"] - c["x0"] - 2, 1), 2), QColor("#f2f2f2"))
            if w.mm is not None:
                k = self.audio_speed / (w.speed or self.audio_speed)
                self.draw_wave(g, c, w, max(a, self.a), min(b, self.b), A, k, "rgba(230,240,235,.72)", gain + self.source_trim)
        self.draw_crossfades(g, r)
        if w.mm is None:
            g.setFont(self.font_label)
            g.setPen(QColor(theme.MUTED))
            g.drawText(QPointF(LABEL + 10, r["y"] + r["h"] - 10), self.no_wave_text(w))

    def draw_eq_mark(self, g, p0: float, p1: float, r: dict) -> None:
        """«EQ» on a reference audio range that has an equalization (EQ Match, or the automatic one)."""
        e = next((x for x in self.m.model.get("gap_eq", []) if p0 <= x["t"] < p1), None)
        if not ((e is not None and not e.get("off")) or (e is None and self.eq_auto_active)):
            return
        x0 = max(self.x(p0), LABEL) + 4
        if min(self.x(p1), LABEL + self.track_width()) - x0 < 26:
            return
        g.setFont(self.font_small)
        rect = QRectF(x0, r["y"] + STRIP + 4, 20, 12)
        g.setPen(Qt.NoPen)
        g.setBrush(QColor("#e0b85a"))
        g.drawRoundedRect(rect, 3, 3)
        g.setPen(QColor("#1b1d22"))
        g.drawText(rect, Qt.AlignCenter, "EQ")

    def draw_crossfades(self, g, r: dict) -> None:
        y0, h = r["y"] + STRIP + 1, r["h"] - STRIP - 3
        for bx in self.m.d["xfades"]:
            t0, t1, kind = bx["t0"], bx["t1"], bx["kind"]
            if not self._on(t0, t1):
                continue
            x0, x1 = self.x(t0), self.x(t1)
            if x1 - x0 < 3:
                mx = (x0 + x1) / 2
                x0, x1 = mx - 1.5, mx + 1.5
            user = kind != "x" or bx.get("user")
            s = self.m.sel
            sel = s is not None and s.kind == ("xfade" if kind == "x" else "fade") and s.i == bx.get("i") and s.key == bx.get("key")
            hov = kind == "x" and self.xf_hover is not None and self.xf_hover["i"] == bx["i"] and self.xf_hover["key"] == bx["key"]
            if sel or hov:
                g.fillRect(QRectF(x0 - 1, y0 - 1, x1 - x0 + 2, h + 2), rgba("rgba(45,140,235,.45)" if sel else "rgba(255,255,255,.12)"))
            g.fillRect(QRectF(x0, y0, x1 - x0, h), rgba("rgba(20,20,28,.5)" if user else "rgba(20,20,28,.35)"))
            g.setPen(QPen(QColor("#ffffff") if sel else rgba("rgba(255,255,255,.85)" if user else "rgba(255,255,255,.45)"), 2 if sel else 1))
            g.setBrush(Qt.NoBrush)
            g.drawRect(QRectF(round(x0) + 0.5, y0 + 0.5, max(round(x1 - x0) - 1, 1), h - 1))
            if x1 - x0 < 8:
                continue
            shape = bx.get("curve", fadecurve.DEFAULT)  # (drawn with its own shape: audio/fadecurve)
            for out in ((True, False) if kind == "x" else (kind == "out",)):
                g.setPen(QPen(rgba("rgba(255,190,120,.95)" if out else "rgba(140,220,255,.95)"), 1.3))
                xs = list(range(int(x0), int(x1) + 1))
                us = [(x - x0) / (x1 - x0) for x in xs]
                vs = fadecurve.gain(shape, [1 - u for u in us] if out else us)
                g.drawPolyline(QPolygonF([QPointF(x, y0 + h - 2 - float(v) * (h - 4)) for x, v in zip(xs, vs)]))

    def draw_reference_audio(self, g, r: dict) -> None:
        c = self.draw_clip(g, 0, self.m.duration, r, theme.CLIP_COLORS["reference"], self.reference.replace("\\", "/").split("/")[-1])
        w = self.waves["reference"]
        if w.mm is None:
            g.setFont(self.font_label)
            g.setPen(QColor("#d6e2ef"))
            g.drawText(QPointF(LABEL + 10, c["y"] + c["h"] / 2), self.no_wave_text(w))
            return
        self.draw_wave(g, c, w, self.a, self.b, 0, 1, "rgba(210,228,248,.8)", self.reference_track_gain_db)

    def draw_markers(self, g, rows: dict) -> None:
        for m in self.m.model["markers"]:
            t = m["t"]
            if not self._on(t, t):
                continue
            x = round(self.x(t)) + 0.5
            col = QColor(m.get("color") or theme.MARKER_COLORS[0])
            chosen = self.m.sel is not None and self.m.sel.kind == "marker" and self.m.sel.obj is m
            line = QColor(col)
            line.setAlphaF(0.55)
            g.setPen(QPen(line, 1))
            g.drawLine(QPointF(x, RULER), QPointF(x, rows["height"] - GAP))
            flag = QPolygonF([QPointF(x - 5, 2), QPointF(x + 5, 2), QPointF(x + 5, 10), QPointF(x, 15), QPointF(x - 5, 10)])
            g.setPen(QPen(QColor("#ffffff"), 1.5) if chosen else Qt.NoPen)
            g.setBrush(col)
            g.drawPolygon(flag)

    def draw_playhead(self, g, rows: dict) -> None:
        t = self.m.pos
        if t is None or t < self.a or t > self.b:
            self._ph_x = None
            return
        self._ph_x = round(self.x(t))
        x = self._ph_x + 0.5
        col = QColor(theme.EDITOR["playhead"])
        g.setRenderHint(QPainter.Antialiasing, True)
        g.fillRect(QRectF(x - 0.75, RULER, 1.5, rows["height"] - RULER), col)
        head = QPolygonF([QPointF(x - 6, RULER - 11), QPointF(x + 6, RULER - 11), QPointF(x + 6, RULER - 5),
                          QPointF(x, RULER), QPointF(x - 6, RULER - 5)])  # fmt: skip
        g.setPen(Qt.NoPen)
        g.setBrush(col)
        g.drawPolygon(head)
