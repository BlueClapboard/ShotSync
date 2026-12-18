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

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QWidget

from . import theme
from .editmodel import Item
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
    from the original as they are needed close up (backend.waveform and backend.samples)."""

    def __init__(self, path: str, target: str, on_ready):
        self.path, self.target, self.on_ready = path, target, on_ready
        self.mm, self.n, self.rate, self.speed = None, 0, 100, 1.0
        self.fine: dict = {}  # chunk number -> (start, int16 samples) or None while it is read
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self) -> None:
        try:
            from ..launcher.backend import PEAKS_RATE, waveform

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

            from ..launcher.backend import samples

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
    scrub = Signal(float)  # the playhead being dragged (s): a quick picture is enough, the exact one comes on release
    play_at = Signal(float)  # a double click on the tracks: play from there
    tracks_changed = Signal()  # an eye, M or S of the headers
    edited = Signal()  # the model changed: the player plays the new version
    selection_changed = Signal()
    tool_changed = Signal(str)
    message = Signal(str)  # a short note for the person (a toast in the web editor)
    context = Signal(object, float, object)
    marker_edit = Signal()  # a double click on a marker: its text  # the right button: what is under it, the time, the global position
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
        self._scene = None  # everything but the playhead, drawn once (QPixmap): moving the playhead only draws it again
        self._scene_key = None
        self._ph_x = None  # where the playhead was drawn
        self.tool, self.snap = "select", True
        self.drag = None
        self.mouse = None
        self.edge = self.cut_at = self.track_sel = self.xf_hover = None
        self.hover_clip = -1
        self.in_p = self.out_p = None  # the in and out points (I / O)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFixedHeight(self.rows()["height"])  # (the canvas is as high as its tracks: the pictures get the rest)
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
            self.update()

    # --- drawing: the tracks are drawn once into a picture; only the playhead is drawn on it again when it moves

    def update(self, *args) -> None:
        if not args:  # (something changed: the tracks are drawn again)
            self._scene = None
        super().update(*args)

    def move_playhead(self) -> None:
        """The playhead moved and nothing else changed (playing, dragging it): only its old and new place."""
        if self._scene is None or self._ph_x is None:
            super().update()
            return
        t = self.m.pos
        x = round(self.x(t)) if t is not None and self.a <= t <= self.b else None
        if x == self._ph_x:
            return
        h = self.height()
        for px in (self._ph_x, x):
            if px is not None:
                super().update(QRect(int(px) - 8, 0, 17, h))

    # --- tools, selection and editing with the mouse and the keys (editor.js: edDragStart, edDragTo...) ----

    TOOLS = {"select": Qt.Key_V, "cut": Qt.Key_C, "hand": Qt.Key_H, "track": Qt.Key_A, "ripple": Qt.Key_B,
             "slip": Qt.Key_Y, "zoom": Qt.Key_Z}  # fmt: skip

    def set_tool(self, tool: str) -> None:
        self.tool = tool
        self.cut_at = self.edge = None
        self._hover(self.mouse)
        self.tool_changed.emit(tool)
        self.update()

    def locked(self, row) -> bool:
        return bool(row and self.trk.get(row, {}).get("lock"))

    def active(self, row: str) -> bool:
        return self.trk[row].get("tg") is not False

    def row_at(self, y: float):
        rows = self.rows()
        for k in ("picture", "source"):
            r = rows[k]
            if r["y"] <= y < r["y"] + r["h"]:
                return k
        return None

    def sel_row(self):
        s = self.m.sel
        if not s:
            return None
        if s.kind == "segment" or (s.kind == "gap" and s.track == "picture"):
            return "picture"
        if s.kind in ("clip", "xfade") or (s.kind == "gap" and s.track == "audio"):
            return "source"
        return None

    def px_per_s(self) -> float:
        return self.track_width() / (self.b - self.a)

    def fade_handles(self, i: int) -> list:
        a, b = self.m.d["audio"][i][0], self.m.d["audio"][i][1]
        fi, fo = self.m.d["audio_fades"][i]
        x0, x1 = self.x(a), self.x(b)
        w = x1 - x0
        if w < 24:
            return []
        return [(min(x0 + max(6, self.x(a + fi / 1000) - x0 if fi else 0), x0 + w / 2), "in"),
                (max(x1 - max(6, x1 - self.x(b - fo / 1000) if fo else 0), x0 + w / 2), "out")]  # fmt: skip

    def fade_handle_at(self, x: float, y: float):
        r = self.rows()["source"]
        if y < r["y"] + STRIP or y > r["y"] + STRIP + 14:
            return None
        t = self.t(x)
        i = next((k for k, (a, b, *_r) in enumerate(self.m.d["audio"]) if a <= t < b), -1)
        if i < 0:
            return None
        return next(((i, side) for hx, side in self.fade_handles(i) if abs(hx - x) <= 6), None)

    def edge_at(self, x: float, y: float):
        row = self.row_at(y)
        if not row or x < LABEL:
            return None
        items = self.m.d["segments"] if row == "picture" else self.m.d["audio"]
        best = None
        for i, (a, b, *_r) in enumerate(items):
            for t, side in ((a, "start"), (b, "end")):
                d = abs(self.x(t) - x)
                if d > 5:
                    continue
                pref = -0.1 if (side == "end" and x < self.x(t)) or (side == "start" and x > self.x(t)) else 0
                if best is None or d + pref < best["d"]:
                    best = {"d": d + pref, "row": row, "i": i, "side": side, "t": t}
        return best

    def xfade_at(self, x: float, y: float):
        r = self.rows()["source"]
        if y < r["y"] + STRIP + 1 or y > r["y"] + r["h"] - 2:
            return None
        best = None
        for b in self.m.d["xfades"]:
            if b["kind"] != "x":
                continue
            x0, x1 = self.x(b["t0"]), self.x(b["t1"])
            if x1 - x0 < 3:
                mx = (x0 + x1) / 2
                x0, x1 = mx - 1.5, mx + 1.5
            if x0 - 1 <= x <= x1 + 1 and (best is None or x1 - x0 < best[1]):
                best = (b, x1 - x0)
        return best[0] if best else None

    def item_at(self, x: float, y: float):
        row = self.row_at(y)
        if not row or x < LABEL:
            return None
        if row == "source":
            xb = self.xfade_at(x, y)
            if xb:  # (a crossfade box before the clip under it, as the web editor)
                return Item("xfade", i=xb["i"], key=xb["key"])
        return self.m.item_at(row, self.t(x))

    def _hover(self, pos) -> None:
        """The cursor and what the tool would do where the mouse is."""
        self.edge = self.cut_at = self.track_sel = self.xf_hover = None
        self.hover_clip = -1
        if pos is None:
            self.setCursor(Qt.ArrowCursor)
            return
        x, y = pos
        row = self.row_at(y)
        tracks = x >= LABEL and row is not None
        fh = self.fade_handle_at(x, y) if tracks and self.tool == "select" and row == "source" and not self.locked("source") else None
        if tracks and self.tool in ("select", "ripple") and not fh:
            e = self.edge_at(x, y)
            self.edge = e if e and not self.locked(e["row"]) else None
        if tracks and self.tool == "track" and not self.locked(row):
            self.track_sel = (row, self.m.items_from(row, self.t(x)))
        if tracks and self.tool == "cut":
            it = self.m.item_at(row, self.t(x))
            if it and it.kind in ("segment", "clip") and not self.locked(row):
                self.cut_at = (it, self.m.snap_time(self.t(x), it.obj, self.snap, self.px_per_s()))
        if tracks and row == "source" and self.tool == "select":
            t = self.t(x)
            self.hover_clip = next((k for k, (a, b, *_r) in enumerate(self.m.d["audio"]) if a <= t < b), -1)
            if not self.edge and not fh:
                self.xf_hover = self.xfade_at(x, y)
        hd = self.header_at(x, y)
        if hd:
            cur = Qt.PointingHandCursor
        elif fh or self.edge or self.xf_hover:
            cur = Qt.SizeHorCursor
        elif self.tool == "hand":
            cur = Qt.OpenHandCursor
        elif self.tool == "cut" and tracks:
            cur = Qt.CrossCursor
        elif self.tool == "slip" and tracks:
            cur = Qt.SizeHorCursor
        elif self.tool == "zoom" and tracks:
            cur = Qt.PointingHandCursor
        else:
            cur = Qt.ArrowCursor
        self.setCursor(cur)

    def wheelEvent(self, e) -> None:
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
            e = self.edge_at(x, y)
            if e:
                return {**common, "kind": "edge", "i": e["i"], "side": e["side"], "t0": e["t"], "ripple": self.tool == "ripple"}
        it = self.item_at(x, y)
        if it and it.kind == "xfade" and self.tool == "select":
            b = self.m.xfade_of(it)
            return {**common, "kind": "xfade", "i": it.i, "key": it.key, "t0": b["t0"], "max": b["max"]} if b else None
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

    def _drag_to(self, d: dict, x: float, ctrl: bool) -> None:
        m = self.m

        def move():
            idx = d["idx"]
            rows = [r for r in ("picture", "source") if idx.get(r)]
            spans = [m.span(r, i) for r in rows for i in idx[r]]
            s0, s1 = min(s[0] for s in spans), max(s[1] for s in spans)

            def clamp(v):
                return max(-s0, min(m.duration - s1, v))

            dt = clamp(m.snap_move(clamp(self.t(x) - self.t(d["x"])), spans, idx, self.snap, self.px_per_s()))
            m.move(idx, dt)
            moved = (m.span(rows[0], idx[rows[0]][0])[0] - spans[0][0]) if rows else 0
            d["label"] = self._delta_text("picture" if "picture" in rows else "source", moved)

        def edge():
            row, i, side = d["row"], d["i"], d["side"]
            obj = m._obj_at(row, i, side)
            t = m.snap_time(self.t(x), obj, self.snap, self.px_per_s())
            m.edge_to(row, i, side, t, roll=ctrl, ripple=d["ripple"])
            now = m.span(row, i)[0 if side == "start" else 1]
            kind = T("Ripple") + " " if d["ripple"] else T("Roll") + " " if ctrl else ""
            d["label"] = kind + self._delta_text(row, now - d["t0"])

        def slip():
            moved = m.slip(d["row"], d["i"], self.t(x) - self.t(d["x"]))
            d["label"] = self._delta_text(d["row"], moved, "Slip")

        def fade():
            a, b = m.span("source", d["i"])
            edge_x = self.x(a if d["side"] == "in" else b)
            ms = m.fade_to(d["i"], d["side"], self.t(x), abs(x - edge_x) <= 4)
            name = T("Fade in" if d["side"] == "in" else "Fade out")
            d["label"] = f"{name} · {T('usual')}" if ms is None else f"{name} {ms} ms"

        def xfade():
            fr = m.xfade_frag(d["i"], d["key"])
            ms = max(0, min(d["max"], round((self.t(x) - d["t0"]) * 1000)))
            if fr is not None:
                fr[d["key"]] = ms
            m.sel = Item("xfade", i=d["i"], key=d["key"])
            d["label"] = f"{T('Crossfade')} {ms} ms"

        m.drag(d["base"], {"move": move, "edge": edge, "slip": slip, "fade": fade, "xfade": xfade}[d["kind"]])
        self.update()

    def _delta_text(self, row: str, dt: float, what: str = "") -> str:
        sign = "+" if dt > 0 else "−" if dt < 0 else "±"
        a = abs(dt)
        if row == "picture":
            v = T("{0} fr.", round(a * self.m.fps))
        elif a < 1:
            v = f"{a * 1000:.2f} ms · {round(a * SR)} {T('smp')}"
        else:
            v = f"{a:.3f} s"
        return (T(what) + " " if what else "") + sign + v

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
        cm = self.clip_marker_at(x, y) if self.tool == "select" else None
        if cm is not None and not self.locked(cm[2]):  # a marker of a clip: selected; dragging it moves it in its clip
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
            self._seek_to(x)
            return
        mods = e.modifiers()
        self.drag = None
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
        if self.tool == "select" and mod and under and under.kind in ("segment", "clip"):
            self.drag = {"x": x, "a": self.a, "moved": False, "toggle": True}
            return
        d = self._start_drag(x, y)
        if d:
            self.drag = d
        elif self.tool == "select" and not (under and under.kind == "xfade"):
            self.drag = {"x": x, "y": y, "a": self.a, "moved": False, "box": True, "add": mod, "start": self.m.sel_list()}
        else:
            self.drag = {"x": x, "a": self.a, "moved": False}

    def mouseMoveEvent(self, e) -> None:
        x, y = e.position().x(), e.position().y()
        self.mouse = (x, y)
        if self._scrub:
            self._seek_to(x, throttle=True)
            return
        d = self.drag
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
            elif d.get("toggle") or d.get("tool") == "zoom" or d.get("cut"):
                pass
            elif d.get("box"):
                if d["moved"]:
                    d["x1"], d["y1"] = x, y
                    got = self._box_items(d["x"], d["y"], x, y)
                    items = list(d["start"]) if d["add"] else []
                    for it in got:
                        if not any(q.same(it) for q in items):
                            items.append(it)
                    self.m.set_multi(items)
                    self.selection_changed.emit()
            elif d.get("kind"):
                if d["moved"]:
                    self._drag_to(d, x, bool(e.modifiers() & Qt.ControlModifier))
            elif d["moved"]:  # an empty place with the other tools: the view moves
                span = self.b - self.a
                self.a = self.view_a(d["a"] - (x - d["x"]) / self.track_width() * span, span)
                self.b = self.a + span
                self.view_changed.emit()
            self.update()
            return
        self._hover((x, y))
        self.setToolTip(self.hover_text(x, y))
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
        return out

    def mouseReleaseEvent(self, e) -> None:
        x, y = e.position().x(), e.position().y()
        if self._scrub:
            self._scrub = False
            self.seek.emit(self.m.pos)  # the exact picture where the mouse let go
            return
        d, self.drag = self.drag, None
        if not d:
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
        if d.get("tool") == "zoom":
            if not d["moved"]:
                self.zoom(2 if e.modifiers() & Qt.AltModifier else 0.5, self.t(x))
            return
        if d.get("tool") == "hand":
            return
        if d.get("toggle"):
            it = self.item_at(x, y)
            if it and it.kind in ("segment", "clip"):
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

    def _done(self, msg) -> None:
        """After an edit: its message, if it could not be done; else the player plays the new version."""
        if isinstance(msg, str):
            self.message.emit(T(msg))
        self.edited.emit()
        self.selection_changed.emit()
        self.update()

    def contextMenuEvent(self, e) -> None:
        x, y = e.pos().x(), e.pos().y()
        if x < LABEL:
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

    def clip_marker_at(self, x: float, y: float):
        rows, best = self.rows(), None
        for c in self.m.clip_marks():
            r = rows[c[2]]
            if y < r["y"] or y > r["y"] + STRIP + 4:
                continue
            dd = abs(self.x(c[0]) - x)
            if dd <= 6 and (best is None or dd < best[0]):
                best = (dd, c)
        return best[1] if best else None

    def in_out(self):
        if self.in_p is None and self.out_p is None:
            return None
        return [self.in_p if self.in_p is not None else 0.0, self.out_p if self.out_p is not None else self.m.duration]

    def set_in_out(self, side: str) -> None:
        t = self.frame(self.m.pos)
        if side == "in":
            self.in_p = t
            if self.out_p is not None and self.out_p <= t:
                self.out_p = None
        else:
            self.out_p = t + 1 / self.m.fps
            if self.in_p is not None and self.in_p >= self.out_p:
                self.in_p = None
        self.update()

    def go_marker(self, direction: int) -> None:
        f = 0.5 / self.m.fps
        lst = self.m.all_markers()
        if direction > 0:
            e = next((e for e in lst if e[0] > self.m.pos + f), None)
        else:
            e = next((e for e in reversed(lst) if e[0] < self.m.pos - f), None)
        if e:
            self.m.sel, self.m.msel = e[1], []
            self.selection_changed.emit()
            self._go(e[0])

    def marker_at(self, x: float, y: float):
        if y > RULER:
            return None
        best = None
        for mk in self.m.model["markers"]:
            dd = abs(self.x(mk["t"]) - x)
            if dd <= 6 and (best is None or dd < best[0]):
                best = (dd, mk)
        return best[1] if best else None

    def zoom_to_selection(self) -> None:
        s = self.m.sel
        r = [self.m.marker_t(s) - 2, self.m.marker_t(s) + 2] if s and s.kind == "marker" else self.m.sel_range()
        if not r:
            return
        pad = max((r[1] - r[0]) * 0.05, 0.5)
        span = min(self.m.duration, max(r[1] - r[0] + 2 * pad, self.track_width() / 40 / self.m.fps))
        self.a = self.view_a((r[0] + r[1]) / 2 - span / 2, span)
        self.b = self.a + span
        self.view_changed.emit()
        self.update()

    def mouseDoubleClickEvent(self, e) -> None:
        x = e.position().x()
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

    def frame(self, t: float) -> float:
        fps = self.m.fps
        return max(0.0, min(self.m.duration - 1 / fps, math.floor(t * fps + 1e-6) / fps))

    def _seek_to(self, x: float, throttle: bool = False) -> None:
        now = time.monotonic()
        self.m.pos = self.frame(self.t(x))
        self.move_playhead()
        if not throttle:
            self.seek.emit(self.m.pos)
        elif now - self._last_seek > 0.08:  # dragging: a quick picture at most every 80 ms
            self._last_seek = now
            self.scrub.emit(self.m.pos)

    def hover_text(self, x: float, y: float) -> str:
        if x < LABEL:
            return ""
        d, t, row = self.m.d, self.t(x), self.row_at(y)
        fps = self.m.fps
        if row == "picture":
            for g_ in self.m.model["audio"]:
                if g_.get("measured") == "unverified" and g_["start"] <= t < g_["end"]:
                    return f"{tc(g_['start'], fps)} – {tc(g_['end'], fps)} · {T('Range not confirmed')}"
            i = next((k for k, (a, b, *_r) in enumerate(d["segments"]) if a <= t < b), -1)
            if i >= 0:
                a, b, off = d["segments"][i]
                return f"{T('Segment')} {i + 1} · {tc(a, fps)} – {tc(b, fps)} · {T('offset')} {off:.3f} s"
            return T("No segment")
        if row == "source":
            i = next((k for k, (a, b, *_r) in enumerate(d["audio"]) if a <= t < b), -1)
            if i < 0:
                xb = self.xfade_at(x, y)
                if xb:
                    return f"{T('Crossfade')} {xb['ms']:g} ms" + ("" if xb["user"] else f" ({T('automatic')})")
                p = next((g_ for g_ in d["a1gaps"] if g_[0] <= t < g_[1]), None)
                return T("Silence" if p and p[2] else "Target audio")
            a, b, _m, A = d["audio"][i]
            return f"{tc(a, fps)} – {tc(b, fps)} · {T('offset')} {A:.3f} s"
        return ""

    # --- keys ----------------------------------------------------------------------------------------------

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
            if self.locked(self.sel_row()):
                self.message.emit(T("The track is locked."))
                return
            items = m.sel_list()
            if len(items) > 1:
                if any(q.kind == "segment" for q in items):
                    m.op("slip", dd)
                if any(q.kind == "clip" for q in items):
                    m.op("shift", dd / m.fps)
            elif m.sel.kind == "segment":
                self._done(m.op("slip", dd))
            elif m.sel.kind == "clip":
                self._done(m.op("shift", dd / m.fps))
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
        elif ctrl and e.text() in ("+", "=") or (ctrl and k in (Qt.Key_Plus, Qt.Key_Equal)):
            self._done(m.op("gain", 1))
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
                self.message.emit(T("The target cannot be changed: its track is always locked."))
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

    # --- drawing -------------------------------------------------------------------------------------------

    def paintEvent(self, _e) -> None:
        dpr = self.devicePixelRatioF()
        key = (self.width(), self.height(), dpr)
        if self._scene is None or self._scene_key != key:
            pm = QPixmap(max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr)))
            pm.setDevicePixelRatio(dpr)
            pm.fill(QColor(theme.EDITOR["background"]))
            g = QPainter(pm)
            self.paint_scene(g)
            g.end()
            self._scene, self._scene_key = pm, key
        g = QPainter(self)
        g.drawPixmap(0, 0, self._scene)
        self.draw_playhead(g, self.rows())
        g.end()

    def paint_scene(self, g) -> None:
        """Everything but the playhead."""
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

    def draw_selection(self, g, rows: dict) -> None:
        m = self.m
        if self.track_sel:  # the tool A: what it would move
            row, idx = self.track_sel
            r = rows[row]
            items = m.d["segments"] if row == "picture" else m.d["audio"]
            for i in idx:
                a, b = items[i][0], items[i][1]
                g.fillPath(self.round_rect(g, self.x(a) + 1, r["y"] + 2, max(self.x(b) - self.x(a) - 2, 2), r["h"] - 4), rgba("rgba(255,255,255,.14)"))
        many = m.sel_list()
        pen = QPen(QColor("#ffffff"), 2)
        if len(many) > 1:
            for it in many:
                row = "picture" if it.kind == "segment" else "source"
                i = m.model["segments"].index(it.obj) if row == "picture" else m.group_index(it.obj)
                a, b = m.span(row, i)
                r = rows[row]
                p = self.round_rect(g, self.x(a) + 1, r["y"] + 1, max(self.x(b) - self.x(a) - 2, 2), r["h"] - 2, 4)
                g.fillPath(p, rgba("rgba(255,255,255,.10)"))
                g.setPen(pen)
                g.setBrush(Qt.NoBrush)
                g.drawPath(p)
            return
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
            x0, y0 = max(LABEL, min(d["x"], d["x1"])), min(d["y"], d["y1"])
            w, h = abs(d["x1"] - d["x"]), abs(d["y1"] - d["y"])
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
            sel = kind == "x" and self.m.sel is not None and self.m.sel.kind == "xfade" and self.m.sel.i == bx["i"] and self.m.sel.key == bx["key"]
            hov = kind == "x" and self.xf_hover is not None and self.xf_hover["i"] == bx["i"] and self.xf_hover["key"] == bx["key"]
            if sel or hov:
                g.fillRect(QRectF(x0 - 1, y0 - 1, x1 - x0 + 2, h + 2), rgba("rgba(45,140,235,.45)" if sel else "rgba(255,255,255,.12)"))
            g.fillRect(QRectF(x0, y0, x1 - x0, h), rgba("rgba(20,20,28,.5)" if user else "rgba(20,20,28,.35)"))
            g.setPen(QPen(QColor("#ffffff") if sel else rgba("rgba(255,255,255,.85)" if user else "rgba(255,255,255,.45)"), 2 if sel else 1))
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


class ZoomBar(QWidget):
    """Under the tracks: the part of the film shown; drag it to move, drag its ends to zoom, double click for
    the whole film."""

    def __init__(self, timeline: Timeline, parent=None):
        super().__init__(parent)
        self.tl, self.drag = timeline, None
        self.setFixedHeight(19)  # (.ed-zoombar: 12 px high, margin 5px 8px 2px 168px)
        self.setToolTip(T("The part of the film shown: drag it to move, drag its ends to zoom; double click: the whole film (\\)"))
        timeline.view_changed.connect(self.update)

    def _thumb(self):
        V, w = self.tl.view_max(), self.width() - LABEL - 8
        x0 = LABEL + self.tl.a / V * w
        return x0, max(16.0, (self.tl.b - self.tl.a) / V * w)

    def paintEvent(self, _e) -> None:
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing, True)
        g.setPen(Qt.NoPen)
        track = QPainterPath()
        track.addRoundedRect(QRectF(LABEL, 5, self.width() - LABEL - 8, 12), 6, 6)
        g.fillPath(track, QColor("#262626"))
        x0, w = self._thumb()
        p = QPainterPath()
        p.addRoundedRect(QRectF(x0, 5, w, 12), 6, 6)
        g.fillPath(p, QColor("#4f4f4f"))
        for hx in (x0, x0 + w - 8):  # (.zh: the two ends, to zoom)
            h = QPainterPath()
            h.addRoundedRect(QRectF(hx, 5, 8, 12), 6, 6)
            g.fillPath(h, QColor("#8a8a8a"))
        g.end()

    def mousePressEvent(self, e) -> None:
        x = e.position().x()
        x0, w = self._thumb()
        side = "l" if x0 <= x <= x0 + 8 else "r" if x0 + w - 8 <= x <= x0 + w else "m" if x0 <= x <= x0 + w else None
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
