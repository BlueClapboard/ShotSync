"""The editor's timeline in Qt, drawn as the web editor draws it (editor.js: edDraw and what it calls): the
ruler, the Sync bar, V2 the source picture (its segments), V1 the target, A1 the source audio (its clips, the
target audio or silence where there is none, the fades and crossfades) and A2 the target audio, with their
waveforms, the track headers, the playhead and the zoom bar under it.

This first step only shows (zoom, scroll, the playhead); editing with the mouse comes next.
"""

from __future__ import annotations

import math
import threading
import time

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from . import theme
from .i18n import T

LABEL, RULER, GAP, STRIP = theme.LABEL_WIDTH, theme.RULER_HEIGHT, theme.TRACK_GAP, theme.CLIP_STRIP
SR = 48000  # the real samples of the waveform, close up
CHUNK = 1.0  # seconds of real samples per reading
HEAD = {"picture": {"id": "V2", "v": True}, "frames": {"id": "V1", "v": True, "fixed": True},
        "source": {"id": "A1", "v": False}, "target": {"id": "A2", "v": False, "fixed": True}}  # fmt: skip


def rgba(css: str) -> QColor:
    """A colour written as the page writes it: #rrggbb or rgba(r,g,b,a)."""
    if css.startswith("rgba"):
        r, g, b, a = (float(v) for v in css[css.index("(") + 1 : -1].split(","))
        c = QColor(int(r), int(g), int(b))
        c.setAlphaF(a)
        return c
    return QColor(css)


def tc(s: float, fps: float) -> str:
    """Timecode as the ruler counts it: h:mm:ss:ff, frames of the nominal rate (the page's tc())."""
    s = max(0.0, s or 0.0)
    nom = round(fps)
    n = math.floor(s * fps + 1e-6)
    sec, f = n // nom, n % nom
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}:{f:02d}"


class Wave:
    """The waveform of one video: 10 ms points (lowest, highest) for far away, and the real samples read
    from the original as they are needed close up (server.waveform and server.samples)."""

    def __init__(self, path: str, target: str, on_ready):
        self.path, self.target, self.on_ready = path, target, on_ready
        self.mm, self.n, self.rate, self.speed = None, 0, 100, 1.0
        self.fine: dict = {}  # chunk number -> (start, int16 samples) or None while it is read
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self) -> None:
        try:
            from ..launcher.server import PEAKS_RATE, waveform

            data, speed = waveform(self.path, self.target)
        except Exception:  # noqa: BLE001 (no waveform: the track says so)
            data, speed = b"", 0
        if data:
            import numpy as np

            self.mm = np.frombuffer(data, np.int8).reshape(-1, 2)
            self.n, self.rate, self.speed = len(self.mm), PEAKS_RATE, float(speed or 1.0)
        self.on_ready()

    def chunk(self, c: int):
        """The real samples of chunk c, or None (asked for; they arrive later)."""
        if c in self.fine:
            return self.fine[c]
        self.fine[c] = None
        if len(self.fine) > 80:
            self.fine.pop(next(iter(self.fine)))
        threading.Thread(target=self._read, args=(c,), daemon=True).start()
        return None

    def _read(self, c: int) -> None:
        try:
            import numpy as np

            from ..launcher.server import samples

            data, start = samples(self.path, self.target, c * CHUNK, CHUNK + 0.02)
            self.fine[c] = (float(start), np.frombuffer(data, np.int16))
        except Exception:  # noqa: BLE001
            self.fine.pop(c, None)
        self.on_ready()

    def fine_range(self, u0: float, u1: float):
        lo, hi = 1.0, -1.0
        for c in range(math.floor(u0 / CHUNK), math.floor(u1 / CHUNK) + 1):
            x = self.chunk(c)
            if not x:
                return None
            start, data = x
            i0 = max(0, math.floor((max(u0, c * CHUNK) - start) * SR))
            i1 = min(len(data), math.ceil((min(u1, (c + 1) * CHUNK) - start) * SR))
            seg = data[i0 : max(i1, i0 + 1)]
            if len(seg):
                lo, hi = min(lo, seg.min() / 32767), max(hi, seg.max() / 32767)
        return (0.0, 0.0) if hi < lo else (lo, hi)

    def fine_sample(self, n: int):
        u = n / SR
        x = self.chunk(math.floor(u / CHUNK))
        if not x:
            return None
        start, data = x
        i = round((u - start) * SR)
        return data[i] / 32767 if 0 <= i < len(data) else 0.0


class Timeline(QWidget):
    """The tracks of the editor for an EditModel (shotsync.ui.editmodel)."""

    seek = Signal(float)  # the playhead moved by the user (s)
    play_at = Signal(float)  # a double click on the tracks: play from there
    tracks_changed = Signal()  # an eye, M or S of the headers
    view_changed = Signal()
    _waves_ready = Signal()  # (from the threads that read the waveforms)

    def __init__(self, model, source: str, target: str, audio_speed: float = 1.0, parent=None):
        super().__init__(parent)
        self.m, self.source, self.target, self.audio_speed = model, source, target, audio_speed
        self.a, self.b = 0.0, model.duration  # the part of the film shown (s)
        self.trk = {"picture": {"lock": False, "eye": True, "tg": True}, "frames": {"lock": True, "eye": True},
                    "source": {"lock": False, "mute": False, "solo": False, "tg": True},
                    "target": {"lock": True, "mute": True, "solo": False}}  # fmt: skip
        self._waves_ready.connect(self.update, Qt.QueuedConnection)
        self.waves = {"source": Wave(source, target, self._waves_ready.emit), "target": Wave(target, target, self._waves_ready.emit)}
        self._scrub = False
        self._last_seek = 0.0
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(self.rows()["height"])
        self.font_small = QFont()
        self.font_small.setPixelSize(10)
        self.font_label = QFont()
        self.font_label.setPixelSize(11)

    # --- geometry ------------------------------------------------------------------------------------------

    def rows(self) -> dict:
        y, rows = RULER + 2, {}
        for k, label, h in theme.TRACKS:
            rows[k] = {"y": y, "h": h, "label": label}
            y += h + GAP
        rows["height"] = y
        return rows

    def track_width(self) -> float:
        return max(1.0, self.width() - LABEL - 8)

    def x(self, t: float) -> float:
        return LABEL + (t - self.a) / (self.b - self.a) * self.track_width()

    def t(self, x: float) -> float:
        return self.a + (x - LABEL) / self.track_width() * (self.b - self.a)

    def view_max(self) -> float:
        return self.m.duration * 2  # the view can go past the end of the film

    def view_a(self, a: float, span: float) -> float:
        return max(0.0, min(max(0.0, self.view_max() - span), a))

    def zoom(self, f: float, around: float | None = None) -> None:
        min_span = self.track_width() / 20 / SR  # down to ~20 px per audio sample
        t = around if around is not None else (self.a + self.b) / 2
        span = min(self.view_max(), max(min_span, (self.b - self.a) * f))
        a = self.view_a(t - (t - self.a) / (self.b - self.a) * span, span)
        self.a, self.b = a, a + span
        self.update()
        self.view_changed.emit()

    def pan(self, dt: float) -> None:
        span = self.b - self.a
        self.a = self.view_a(self.a + dt, span)
        self.b = self.a + span
        self.update()
        self.view_changed.emit()

    def fit(self) -> None:
        self.a, self.b = 0.0, self.m.duration
        self.update()
        self.view_changed.emit()

    def follow(self) -> None:
        """While playing: the view jumps on when the playhead leaves it."""
        span, pos = self.b - self.a, self.m.pos
        if pos > self.b or pos < self.a:
            self.a = self.view_a(pos - span * 0.1, span)
            self.b = self.a + span
            self.view_changed.emit()

    # --- events --------------------------------------------------------------------------------------------

    def wheelEvent(self, e) -> None:
        d = e.angleDelta()
        if e.modifiers() & Qt.ShiftModifier or abs(d.x()) > abs(d.y()):
            self.pan(-(d.x() or d.y()) / self.track_width() * (self.b - self.a))
        else:
            self.zoom(math.exp(max(-2000, min(2000, -d.y())) * 0.0019), self.t(e.position().x()))
        e.accept()

    def mousePressEvent(self, e) -> None:
        x, y = e.position().x(), e.position().y()
        if e.button() != Qt.LeftButton:
            return
        hd = self.header_at(x, y)
        if hd:
            self.header_click(*hd)
            return
        if x < LABEL:
            return
        if y < self.rows()["picture"]["y"]:  # the ruler and the Sync bar: the playhead follows the mouse
            self._scrub = True
            self._seek_to(x)

    def mouseMoveEvent(self, e) -> None:
        if self._scrub:
            self._seek_to(e.position().x(), throttle=True)

    def mouseReleaseEvent(self, e) -> None:
        if self._scrub:
            self._scrub = False
            self.seek.emit(self.m.pos)  # the exact picture where the mouse let go

    def mouseDoubleClickEvent(self, e) -> None:
        x = e.position().x()
        if x >= LABEL and e.position().y() >= self.rows()["picture"]["y"]:
            self.play_at.emit(self.frame(self.t(x)))

    def frame(self, t: float) -> float:
        fps = self.m.fps
        return max(0.0, min(self.m.duration - 1 / fps, math.floor(t * fps + 1e-6) / fps))

    def _seek_to(self, x: float, throttle: bool = False) -> None:
        now = time.monotonic()
        self.m.pos = self.frame(self.t(x))
        self.update()
        if not throttle or now - self._last_seek > 0.08:  # the player is asked for the picture at most every 80 ms
            self._last_seek = now
            self.seek.emit(self.m.pos)

    def keyPressEvent(self, e) -> None:
        k = e.key()
        if k in (Qt.Key_Plus, Qt.Key_Equal):
            self.zoom(0.5, self.m.pos)
        elif k == Qt.Key_Minus:
            self.zoom(2, self.m.pos)
        elif k == Qt.Key_Backslash or e.text() == "\\":  # (on a Spanish keyboard \\ is AltGr+º)
            self.fit()
        else:
            super().keyPressEvent(e)

    # --- headers -------------------------------------------------------------------------------------------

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
                return
            st["lock"] = not st["lock"]
        elif what == "tg":
            st["tg"] = st.get("tg") is False
        else:
            st[what] = not st[what]
            self.tracks_changed.emit()
        self.update()

    # --- drawing -------------------------------------------------------------------------------------------

    def paintEvent(self, _e) -> None:
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing, True)
        W, rows = self.width(), self.rows()
        g.fillRect(0, 0, W, self.height(), QColor(theme.EDITOR["background"]))
        for k, _label, h in theme.TRACKS:
            r = rows[k]
            g.fillRect(QRectF(LABEL, r["y"], W - LABEL - 8, r["h"]), QColor(theme.EDITOR["track_sync" if k == "sync" else "track"]))
            g.fillRect(QRectF(0, r["y"] + r["h"], W, GAP), QColor(theme.EDITOR["track_gap"]))
            self.draw_header(g, k, r)
        self.draw_ruler(g, W)
        g.save()
        g.setClipRect(QRectF(LABEL, 0, W - LABEL - 8, self.height()))
        self.draw_sync(g, rows["sync"])
        self.draw_clip(g, 0, self.m.duration, rows["frames"], theme.CLIP_COLORS["dst"], self.target.replace("\\", "/").split("/")[-1])
        self.draw_picture(g, rows["picture"])
        self.draw_source_audio(g, rows["source"])
        self.draw_target_audio(g, rows["target"])
        xe = self.x(self.m.duration)  # past the end of the film
        if xe < W - 8:
            y0 = rows["sync"]["y"]
            g.fillRect(QRectF(max(xe, LABEL), y0, W, rows["height"] - y0), rgba("rgba(0,0,0,.35)"))
            g.fillRect(QRectF(round(xe), y0, 1, rows["height"] - y0), rgba("rgba(255,255,255,.25)"))
        self.draw_markers(g, rows)
        g.restore()
        self.draw_playhead(g, rows)
        g.end()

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
        if px_s / fps >= 240:
            self.draw_ruler_samples(g, W, px_s)
            return
        steps = [1 / fps, 2 / fps, 5 / fps, 10 / fps, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600]
        step = next((s for s in steps if s * px_s >= 90), 3600)
        t = math.ceil(self.a / step) * step
        while t <= self.b + 1e-9:
            x = round(self.x(t)) + 0.5
            g.setPen(QPen(QColor("#4a4a4a"), 1))
            g.drawLine(QPointF(x, RULER - 6), QPointF(x, RULER))
            label = tc(t, fps)
            w = fm.horizontalAdvance(label)
            g.setPen(QColor("#9a9a9a"))
            g.drawText(QPointF(min(max(x - w / 2, LABEL), W - 8 - w), RULER / 2 + 2), label)
            t += step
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

    def draw_sync(self, g, r: dict) -> None:
        d, M = self.m.d, self.m.model
        lane1, lane2 = (r["y"] + 3, 8), (r["y"] + 13, 8)
        C = theme.SYNC_COLORS

        def fill(a, b, col, lane):
            if not self._on(a, b):
                return
            x0 = round(self.x(a))
            x1 = max(round(self.x(b)), x0 + 1)
            g.fillRect(QRectF(x0, lane[0], x1 - x0, lane[1]), QColor(col))

        for a, b, *_r in d["segments"]:
            fill(a, b, C["ok"], lane1)
        for a, b, *_r in d["differences"]:
            fill(a, max(b, a + 0.04), C["diff"], lane1)
        for g_ in M["audio"]:
            if g_.get("measured") == "unverified":
                fill(g_["start"], g_["end"], C["unverified"], lane1)
        for a, b, blank in d["a1gaps"]:
            if not blank and b - a > 0.02:
                fill(a, b, C["targetaudio"], lane2)
        for G in self.m.groups:
            for f in G["frags"]:
                fill(f["start"], f["end"], C["srcaudio"] if f.get("measured") == "unverified" else C["ok"], lane2)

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
            best, most = None, 0.0
            for ca, cb, _m, A in d["audio"]:
                o = min(b, cb) - max(a, ca)
                if o > most:
                    most, best = o, A
            dd = None if best is None else (best - off) * 1000
            if dd is None:
                label = f"{i + 1}"
            else:
                v = "0 ms" if abs(dd) < 0.05 else f"{'+' if dd > 0 else '−'}{abs(dd):.1f} ms"
                label = f"{i + 1} · {T('audio')} {v}"
            c = self.draw_clip(g, a, b, r, theme.CLIP_COLORS["src"], label)
            if d["segments_edited"][i]:
                g.fillRect(QRectF(c["x0"] + 1, r["y"] + 1.5, max(c["x1"] - c["x0"] - 2, 1), 2), QColor("#f2f2f2"))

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
            pts = []
            for n in range(min(n0, n1), max(n0, n1) + 1):
                v = wave.fine_sample(n)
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

    def draw_source_audio(self, g, r: dict) -> None:
        d, M = self.m.d, self.m.model
        w, wt = self.waves["source"], self.waves["target"]
        for p0, p1, blank in d["a1gaps"]:
            if not self._on(p0, p1):
                continue
            if not blank:
                if p1 - p0 > 0.02:
                    gg = sum(float(e["gain_db"]) for e in M["gap_gains"] if p0 <= e["t"] < p1)
                    c = self.draw_clip(g, p0, p1, r, theme.CLIP_COLORS["target"],
                                       T("Target audio") + (f" · {'+' if gg > 0 else ''}{gg:g} dB" if gg else ""))  # fmt: skip
                    self.draw_wave(g, c, wt, max(p0, self.a), min(p1, self.b), 0, 1, "rgba(205,224,245,.75)", gg)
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
            c = self.draw_clip(g, a, b, r, theme.CLIP_COLORS["audio"],
                               f"{T('Clip')} {i + 1}" + (f" · {'+' if gain > 0 else ''}{gain:g} dB" if gain else ""))  # fmt: skip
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
                self.draw_wave(g, c, w, max(a, self.a), min(b, self.b), A, k, "rgba(230,240,235,.72)", gain)
        self.draw_crossfades(g, r)
        if w.mm is None:
            g.setFont(self.font_label)
            g.setPen(QColor(theme.MUTED))
            g.drawText(QPointF(LABEL + 10, r["y"] + r["h"] - 10), T("No saved audio to draw the waveform (analyse again)."))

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
            g.fillRect(QRectF(x0, y0, x1 - x0, h), rgba("rgba(20,20,28,.5)" if user else "rgba(20,20,28,.35)"))
            g.setPen(QPen(rgba("rgba(255,255,255,.85)" if user else "rgba(255,255,255,.45)"), 1))
            g.setBrush(Qt.NoBrush)
            g.drawRect(QRectF(round(x0) + 0.5, y0 + 0.5, max(round(x1 - x0) - 1, 1), h - 1))
            if x1 - x0 < 8:
                continue
            for out in ((True, False) if kind == "x" else (kind == "out",)):
                g.setPen(QPen(rgba("rgba(255,190,120,.95)" if out else "rgba(140,220,255,.95)"), 1.3))
                pts = []
                for x in range(int(x0), int(x1) + 1):
                    kk = (x - x0) / (x1 - x0) * math.pi / 2
                    v = math.cos(kk) if out else math.sin(kk)
                    pts.append(QPointF(x, y0 + h - 2 - v * (h - 4)))
                g.drawPolyline(QPolygonF(pts))

    def draw_target_audio(self, g, r: dict) -> None:
        c = self.draw_clip(g, 0, self.m.duration, r, theme.CLIP_COLORS["target"], self.target.replace("\\", "/").split("/")[-1])
        w = self.waves["target"]
        if w.mm is None:
            g.setFont(self.font_label)
            g.setPen(QColor("#d6e2ef"))
            g.drawText(QPointF(LABEL + 10, c["y"] + c["h"] / 2), T("No saved audio to draw the waveform (analyse again)."))
            return
        self.draw_wave(g, c, w, self.a, self.b, 0, 1, "rgba(210,228,248,.8)")

    def draw_markers(self, g, rows: dict) -> None:
        for m in self.m.model["markers"]:
            t = m["t"]
            if not self._on(t, t):
                continue
            x = round(self.x(t)) + 0.5
            col = QColor(m.get("color") or theme.MARKER_COLORS[0])
            line = QColor(col)
            line.setAlphaF(0.55)
            g.setPen(QPen(line, 1))
            g.drawLine(QPointF(x, RULER), QPointF(x, rows["height"] - GAP))
            flag = QPolygonF([QPointF(x - 5, 2), QPointF(x + 5, 2), QPointF(x + 5, 10), QPointF(x, 15), QPointF(x - 5, 10)])
            g.setPen(Qt.NoPen)
            g.setBrush(col)
            g.drawPolygon(flag)

    def draw_playhead(self, g, rows: dict) -> None:
        t = self.m.pos
        if t is None or t < self.a or t > self.b:
            return
        x = round(self.x(t)) + 0.5
        col = QColor(theme.EDITOR["playhead"])
        g.setRenderHint(QPainter.Antialiasing, True)
        g.fillRect(QRectF(x - 0.75, RULER, 1.5, rows["height"] - RULER), col)
        head = QPolygonF([QPointF(x - 6, RULER - 11), QPointF(x + 6, RULER - 11), QPointF(x + 6, RULER - 5),
                          QPointF(x, RULER), QPointF(x - 6, RULER - 5)])  # fmt: skip
        g.setPen(Qt.NoPen)
        g.setBrush(col)
        g.drawPolygon(head)


class ZoomBar(QWidget):
    """Under the tracks: the part of the film shown; drag it to move, drag its ends to zoom, double click for
    the whole film."""

    def __init__(self, timeline: Timeline, parent=None):
        super().__init__(parent)
        self.tl, self.drag = timeline, None
        self.setFixedHeight(14)
        timeline.view_changed.connect(self.update)

    def _thumb(self):
        V, w = self.tl.view_max(), self.width() - LABEL - 8
        x0 = LABEL + self.tl.a / V * w
        return x0, max(6.0, (self.tl.b - self.tl.a) / V * w)

    def paintEvent(self, _e) -> None:
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing, True)
        g.fillRect(self.rect(), QColor(theme.EDITOR["background"]))
        x0, w = self._thumb()
        p = QPainterPath()
        p.addRoundedRect(QRectF(x0, 3, w, 8), 4, 4)
        g.fillPath(p, QColor("#4a4f58"))
        for hx in (x0 + 4, x0 + w - 4):
            g.setBrush(QColor("#c9ced6"))
            g.setPen(Qt.NoPen)
            g.drawEllipse(QPointF(hx, 7), 3, 3)
        g.end()

    def mousePressEvent(self, e) -> None:
        x = e.position().x()
        x0, w = self._thumb()
        side = "l" if abs(x - (x0 + 4)) <= 6 else "r" if abs(x - (x0 + w - 4)) <= 6 else "m" if x0 <= x <= x0 + w else None
        if side is None:  # a click outside: the view goes there
            V = self.tl.view_max()
            t = (x - LABEL) / (self.width() - LABEL - 8) * V
            span = self.tl.b - self.tl.a
            self.tl.a = self.tl.view_a(t - span / 2, span)
            self.tl.b = self.tl.a + span
            self.tl.update()
            self.update()
            return
        self.drag = (side, x, self.tl.a, self.tl.b)

    def mouseMoveEvent(self, e) -> None:
        if not self.drag:
            return
        side, x, a, b = self.drag
        V = self.tl.view_max()
        dt = (e.position().x() - x) / (self.width() - LABEL - 8) * V
        mn = max(self.tl.track_width() / 40 / self.tl.m.fps, 0.5)
        if side == "m":
            span = b - a
            self.tl.a = self.tl.view_a(a + dt, span)
            self.tl.b = self.tl.a + span
        elif side == "l":
            self.tl.a = max(0.0, min(b - mn, a + dt))
        else:
            self.tl.b = min(V, max(a + mn, b + dt))
        self.tl.update()
        self.update()

    def mouseReleaseEvent(self, _e) -> None:
        self.drag = None

    def mouseDoubleClickEvent(self, _e) -> None:
        self.tl.fit()
