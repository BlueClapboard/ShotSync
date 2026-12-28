"""The timeline of the editor (Timeline): its rows, the part of the film shown, the selection and what is under the mouse; the drawing, the mouse and the keys are its other parts (draw, mouse, keys)."""

from __future__ import annotations

import math

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from .. import theme
from ..editmodel import REFS, Item
from ..i18n import T
from .common import GAP, LABEL, RULER, SR, STRIP
from .draw import TimelineDrawing
from .drops import TimelineDrops, TimelineRange
from .heights import TimelineHeights
from .keys import TimelineKeys
from .mouse import TimelineMouse
from .subs import TimelineSubs
from .wave import Wave


class Timeline(TimelineDrawing, TimelineMouse, TimelineKeys, TimelineDrops, TimelineRange, TimelineHeights, TimelineSubs,
               QWidget):  # fmt: skip
    """The tracks of the editor for an EditModel (shotsync.ui.editmodel)."""

    seek = Signal(float)  # the playhead moved by the user (s)
    scrub = Signal(float)  # the playhead being dragged (s): a quick picture is enough, the exact one comes on release
    play_at = Signal(float)  # a double click on the tracks: play from there
    tracks_changed = Signal()  # an eye, M or S of the headers
    edited = Signal()  # the model changed: the player plays the new version
    drag_moved = Signal()  # a step of a drag (the model changed, the mouse has not let go yet)
    selection_changed = Signal()
    tool_changed = Signal(str)
    message = Signal(str)  # a short note for the person (a toast)
    context = Signal(object, float, object)
    marker_edit = Signal()  # a double click on a marker: its text  # the right button: what is under it, the time, the global position
    view_changed = Signal()
    forced_menu = Signal(object)  # the menu of the S1 track (its ▾): the global position
    forced_changed = Signal()  # S1 changed (a line, its eye): the picture and the buttons, not the sound
    _waves_ready = Signal()  # (from the threads that read the waveforms)

    def __init__(self, model, source: str, reference: str, audio_speed: float = 1.0, parent=None):
        super().__init__(parent)
        self.m, self.source, self.reference, self.audio_speed = model, source, reference, audio_speed
        self.source_trim = 0.0  # the source audio that clips, lowered as a whole (dB): its waveform is drawn so
        # the reference audio where it fills a range, drawn at the level it plays at (as the player: playback/graphs):
        # the level of the reference audio for all of it (dB) and, from the editor, the level found for a range
        # [a, b) (dB, or None while it is not known)
        self.reference_gain_db = 0.0
        self.gap_level = None
        self.reference_track_gain_db = 0.0  # the whole reference audio: drawn at the level it plays at (dB, the editor's)
        self.a, self.b = 0.0, model.duration  # the part of the film shown (s)
        self.trk = {"picture": {"lock": False, "eye": True, "tg": True}, "frames": {"lock": True, "eye": True},
                    "source": {"lock": False, "mute": False, "solo": False, "tg": True},
                    "reference": {"lock": True, "mute": True, "solo": False}}  # fmt: skip
        self._waves_ready.connect(self.update, Qt.QueuedConnection)
        self.waves = {"source": Wave(source, reference, self._waves_ready.emit), "reference": Wave(reference, reference, self._waves_ready.emit)}
        self._scrub = False
        self._last_seek = 0.0
        self._scene = None  # everything but the playhead, drawn once (QPixmap): moving the playhead only draws it again
        self._scene_key = None
        self._ph_x = None  # where the playhead was drawn
        self.tool, self.snap = "select", True
        self.audio_units = False  # (the edges of the audio clips on samples instead of frames: Alt, the other one)
        self.drag = None
        self.mouse = None
        self.edge = self.cut_at = self.track_sel = self.xf_hover = None
        self.bedge = None  # (the edge between the reference audio and a silence under the mouse)
        self.hover_clip = -1
        self.in_p = self.out_p = None  # the in and out points (I / O)
        self.range_sel = None  # a fragment of audio selected with the Range tool: (row "source"/"reference", t0, t1)
        self.eq_auto_active = False  # the automatic equalization applies (the option on, an analysis that has it)
        self.load_heights()  # (the height of each track, as it was left: heights)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)  # (a fade type dragged from the Effects panel: drops)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFixedHeight(self.rows()["height"])  # (the canvas is as high as its tracks: the pictures get the rest)
        self.font_small = QFont()
        self.font_small.setPixelSize(10)
        self.font_label = QFont()
        self.font_label.setPixelSize(11)

    # --- geometry ------------------------------------------------------------------------------------------

    def rows(self) -> dict:
        y, rows = RULER + 2, {}
        if self.m.model.get("forced_subs"):  # (S1, the forced subtitles: above all, while there is one)
            rows["subs"] = {"y": y, "h": theme.SUBS_HEIGHT, "label": "Forced"}
            y += theme.SUBS_HEIGHT + GAP
        for k, label, h in theme.TRACKS:
            h = self.track_h.get(k, h) if hasattr(self, "track_h") else h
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

    # --- tools, selection and editing with the mouse and the keys -------------------------------------------

    TOOLS = {"select": Qt.Key_V, "cut": Qt.Key_C, "hand": Qt.Key_H, "track": Qt.Key_A, "ripple": Qt.Key_B,
             "slip": Qt.Key_Y, "zoom": Qt.Key_Z, "range": Qt.Key_R}  # fmt: skip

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
        if s.kind in ("clip", "xfade", "fade") or (s.kind == "gap" and s.track == "audio"):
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

    def fade_at(self, x: float, y: float):
        """The fade (in or out) of a clip under the mouse, as it is drawn, or None."""
        r = self.rows()["source"]
        if y < r["y"] + STRIP + 1 or y > r["y"] + r["h"] - 2:
            return None
        for b in self.m.d["xfades"]:
            if b["kind"] in ("in", "out") and self.x(b["t0"]) - 1 <= x <= self.x(b["t1"]) + 1:
                return b
        return None

    def item_at(self, x: float, y: float):
        row = self.row_at(y)
        if x >= LABEL and not row:  # (V1, A2: their one clip, selected for its markers; it cannot change)
            rows = self.rows()
            ref = next((k for k in REFS if rows[k]["y"] <= y < rows[k]["y"] + rows[k]["h"]), None)
            if ref and 0 <= self.t(x) < self.m.duration:
                return Item("ref", self.m.model["refs"][ref], track=ref)
        if not row or x < LABEL:
            return None
        if row == "source":
            xb = self.xfade_at(x, y)
            if xb:  # (a crossfade box before the clip under it)
                return Item("xfade", i=xb["i"], key=xb["key"])
            fb = self.fade_at(x, y)
            if fb:  # (the fade of a clip, over the clip)
                return Item("fade", i=fb["i"], key=fb["key"])
        return self.m.item_at(row, self.t(x))

    def _done(self, msg) -> None:
        """After an edit: its message, if it could not be done; else the player plays the new version."""
        if isinstance(msg, str):
            self.message.emit(T(msg))
        self.track_sel = None  # (what the tool A would move: found again when the mouse moves)
        if self.height() != self.rows()["height"]:  # (S1 came or went: undone, done again)
            self.subs_layout()
        self.edited.emit()
        self.selection_changed.emit()
        self.update()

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

    def frame(self, t: float) -> float:
        """Where the playhead goes: on a frame, or on a sample in the audio units."""
        fps = self.m.fps
        if self.audio_units:
            return max(0.0, min(self.m.duration - 1 / fps, round(t * SR) / SR))
        return max(0.0, min(self.m.duration - 1 / fps, math.floor(t * fps + 1e-6) / fps))



    # --- keys ----------------------------------------------------------------------------------------------






    # --- headers -------------------------------------------------------------------------------------------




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
        self.draw_drop_hint(g)
        self.draw_range(g)
        self.draw_playhead(g, self.rows())
        g.end()




















