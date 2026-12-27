"""The preview window: plays the synced film from the ORIGINAL files, in the program's own window.

Nothing is exported or written (only the small text file with the audio graph, in the system temporary
folder, while it plays):
- picture: the open decoder of the reference (video/stills, PyAV, on the graphics card when it can) gives the
  frames from the chosen time, each at its own time; an ffmpeg process through a pipe if PyAV cannot read it;
- sound: ffmpeg plays the audio graph of graphs.build_graph (the source audio of each range at its offset,
  with the speed and pitch correction, and the reference audio or silence where the source audio does not
  cover the film) and sends the samples through another pipe;
- the sound is the clock: each frame is shown when the sound reaches its time.

Under the picture, the two lanes of the Sync panel of the analysis view (picture and audio), with the playhead:
clicking or dragging on them moves the playback. The preview does not do the fine work of the export
(loudness of the reference audio in each gap, joins moved to the quietest point, crossfades): it is for
checking the sync.
"""

from __future__ import annotations

import json
import math
import os
import queue
import subprocess
import tempfile
import threading
from collections import deque
from pathlib import Path

import numpy as np
from PySide6.QtCore import QByteArray, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from ..ui.theme import EDITOR
from ..video import stills
from ..video.hwdec import hw, native
from ..video.origin import frame_seek, video_start
from . import graphs

SR = 48000
BYTES_PER_SECOND = SR * 2 * 2  # 16-bit stereo
CHUNK = BYTES_PER_SECOND // 25
METER_BLOCK = SR // 50  # the level meters: the loudest point of every 20 ms of each channel
HIDDEN = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW: no console window for ffmpeg on Windows

# the colours of the program (ui/theme.py)
COLORS = {"ok": "#3b7a57", "image": "#8a5cc4", "unverified": "#ef5a52", "referenceaudio": "#2c5d8f",
          "srcaudio": "#2a4a3a", "diff": "#f0c93a"}  # fmt: skip
STYLE = """
#player { background:#15171b; color:#e6e8ec; }
#panel { background:#1c1f25; border:1px solid #2c313a; border-radius:10px; }
QPushButton { color:#e6e8ec; background:#232831; border:1px solid #363c47; border-radius:8px; padding:5px 12px; }
QPushButton:hover { border-color:#566070; }
QPushButton#primary { background:#2f6fd0; border-color:#2f6fd0; color:#fff; font-weight:600; }
QLabel#time { color:#e6e8ec; font-family:Consolas, Menlo, "DejaVu Sans Mono", monospace; font-size:14px; }
QLabel#info { color:#9aa1ad; font-size:12px; }
QToolTip { color:#e6e8ec; background:#232831; border:1px solid #363c47; }
"""
TEXTS_ES = {
    "Picture": "Imagen",
    "Audio": "Audio",
    "offset": "desfase",
    "Missing from the source": "Falta en la fuente",
    "Extra in the source": "Sobra en la fuente",
    "Repeated frames in the source": "Fotogramas repetidos en la fuente",
    "Replaced": "Sustituido",
    "Unchecked (neither picture nor sound)": "Sin comprobar (ni imagen ni sonido)",
    "Source audio, synced by the sound": "Audio de la fuente, sincronizado por el sonido",
    "Source audio, synced by the picture": "Audio de la fuente, sincronizado por la imagen",
    "Source audio, synced": "Audio de la fuente, sincronizado",
    "Source audio, unchecked": "Audio de la fuente, sin comprobar",
    "Reference audio": "Audio de la referencia",
    "Back 10 s (←)": "Atrás 10 s (←)",
    "Previous frame (,)": "Fotograma anterior (,)",
    "Play / pause (space)": "Reproducir / pausa (espacio)",
    "With pitch correction": "Con corrección de pitch",
    "Zoom out": "Alejar",
    "Zoom in": "Acercar",
    "Show all": "Ver todo",
    "Show all of it in the bar": "Ver todo en la barra",
    "wheel over the bar: zoom; drag: move": "rueda sobre la barra: zoom; arrastrar: mover",
    "Without pitch correction": "Sin corrección de pitch",
    "Listen to the source audio with or without pitch correction. It only changes here: the editor and the export use the option of the main window": "Escuchar el audio de la fuente con o sin corrección de tono. Solo cambia aquí: el editor y la exportación usan la opción de la ventana principal",
    "Without correction: {0} cents": "Sin corrección: {0} cents",
    "Same speed: same pitch": "Misma velocidad: mismo tono",
    "How much the pitch changes without correction in this video (a semitone is 100 cents; under about 5 cents it cannot be heard)": "Cuánto cambia el tono sin corrección en este vídeo (un semitono son 100 cents; por debajo de unos 5 cents no se oye)",
    "Next frame (.)": "Fotograma siguiente (.)",
    "Forward 10 s (→)": "Adelante 10 s (→)",
    "Forward 1 min (↑)": "Adelante 1 min (↑)",
}
DIFF_KINDS = {"missing_from_source": "Missing from the source", "extra_in_source": "Extra in the source",
              "repeated_in_source": "Repeated frames in the source", "replaced": "Replaced"}  # fmt: skip


def tc(t: float) -> str:
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:06.3f}"


def sync_lanes(d: dict, T) -> tuple:
    """The analysis as the Sync panel of the analysis view draws it (the same rules as ui/syncmodel.py):
    (duration, picture bars, audio bars), each bar (start, end, colour class, text)."""
    fps = float(d["reference"]["fps"])
    D = d["reference"]["frames"] / fps
    segs = [(t["reference_start"], t["reference_end"], t["offset_seconds"]) for t in d["segments"]]
    diffs = [(x["n0"] / fps, (x["n0"] + max(x["frames_ref"], 0)) / fps, x["kind"]) for x in d["differences"]]
    audio = sorted((g["start"], g["end"], g["measured"], g["A"]) for g in d.get("audio", []))
    pic = [(a, b, "ok", f"{tc(a)} – {tc(b)} · {T('offset')} {off:.3f} s") for a, b, off in segs]
    for a, b, k in diffs:
        b = max(b, a + 0.04)
        pic.append((a, b, "diff", f"{tc(a)} – {tc(b)} · {T(DIFF_KINDS.get(k, k))}"))
    pic += [(a, b, "unverified", f"{tc(a)} – {tc(b)} · {T('Unchecked (neither picture nor sound)')}") for a, b, m, _ in audio if m == "unverified"]

    label = {"ok": "Source audio, synced", "srcaudio": "Source audio, unchecked",
             "referenceaudio": "Reference audio"}  # fmt: skip
    aud, pos = [], 0.0
    for a, b, m, A in audio:
        if a - pos > 0.02:
            aud.append((pos, a, "referenceaudio", T(label["referenceaudio"])))
        cls = "srcaudio" if m == "unverified" else "ok"  # validated by the waveform or the picture, or not
        aud.append((a, b, cls, f"{tc(a)} – {tc(b)} · {T(label[cls])} · {T('offset')} {A:.3f} s"))
        pos = max(pos, b)
    if D - pos > 0.02:
        aud.append((pos, D, "referenceaudio", T(label["referenceaudio"])))
    return D, pic, aud


class SyncBar(QWidget):
    """The two lanes of the Sync panel (picture and audio) with the playhead. Click: play from there; wheel:
    zoom at the mouse; drag (zoomed in): move the part shown. While playing, the part shown follows the
    playhead."""

    LANE, GAP, LABEL = 28, 6, 64
    MIN_SPAN = 2.0  # seconds shown at most zoom

    def __init__(self, d: dict, T, on_seek):
        super().__init__()
        self.T = T
        self.D, self.pic, self.aud = sync_lanes(d, T)
        self.on_seek, self.pos, self.dragging = on_seek, 0.0, False
        self.view = None  # (a, b) in seconds, None: all of it
        self.press = None  # (x, view) where a click or a drag started
        self.setFixedHeight(2 * self.LANE + self.GAP)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)

    def span(self):
        return self.view if self.view else (0.0, self.D)

    def _x(self, t: float) -> float:
        x0, (a, b) = self.LABEL + 10, self.span()
        return x0 + (self.width() - x0) * (t - a) / max(1e-9, b - a)

    def _t(self, x: float) -> float:
        x0, (a, b) = self.LABEL + 10, self.span()
        return max(0.0, min(self.D, a + (x - x0) / max(1, self.width() - x0) * (b - a)))

    def zoom_at(self, t: float, factor: float) -> None:
        a, b = self.span()
        span = min(self.D, max(self.MIN_SPAN, (b - a) * factor))
        a = max(0.0, min(self.D - span, t - (t - a) * (span / (b - a))))
        self.view = None if span >= self.D - 1e-6 else (a, a + span)
        self.update()

    def show_all(self) -> None:
        self.view = None
        self.update()

    def set_pos(self, t: float, follow: bool = False) -> None:
        self.pos = t
        if follow and self.view and not (self.view[0] <= t <= self.view[1]):  # (playing: the view jumps on)
            span = self.view[1] - self.view[0]
            a = max(0.0, min(self.D - span, t - span * 0.1))
            self.view = (a, a + span)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        f = p.font()
        f.setPointSizeF(8.5)
        p.setFont(f)
        x0 = self.LABEL + 10
        lo, hi = self.span()
        for row, (name, bars) in enumerate(((self.T("Picture"), self.pic), (self.T("Audio"), self.aud))):
            y = row * (self.LANE + self.GAP)
            p.setPen(QColor("#9aa1ad"))
            p.drawText(0, y, self.LABEL, self.LANE, Qt.AlignVCenter | Qt.AlignLeft, name)
            path = QPainterPath()
            path.addRoundedRect(x0, y, self.width() - x0, self.LANE, 6, 6)
            p.save()
            p.setClipPath(path)
            p.fillPath(path, QColor("#262b33"))
            for a, b, cls, _ in bars:
                if b < lo or a > hi:
                    continue
                xa, xb = self._x(a), self._x(b)
                p.fillRect(QRectF(xa, y, max(xb - xa, 1.0), self.LANE), QColor(COLORS[cls]))
            p.restore()
        if lo <= self.pos <= hi:
            p.fillRect(QRectF(self._x(self.pos) - 1, 0, 2, self.height()), QColor(EDITOR["playhead"]))  # same blue as the editor

    def wheelEvent(self, e):
        if e.position().x() > self.LABEL:
            self.zoom_at(self._t(e.position().x()), 0.8 if e.angleDelta().y() > 0 else 1.25)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and e.position().x() > self.LABEL:
            self.press = (e.position().x(), self.view)

    def mouseMoveEvent(self, e):
        x, y = e.position().x(), e.position().y()
        if self.press is not None and self.press[1] and abs(x - self.press[0]) > 4:  # zoomed in: move the view
            self.dragging = True
            self.setCursor(Qt.ClosedHandCursor)
            (a, b), x_from = self.press[1], self.press[0]
            span = b - a
            na = max(0.0, min(self.D - span, a - (x - x_from) / max(1, self.width() - self.LABEL - 10) * span))
            self.view = (na, na + span)
            self.update()
            return
        t = self._t(x)
        bars = self.pic if y < self.LANE + self.GAP / 2 else self.aud
        tip = next((text for a, b, _, text in reversed(bars) if a <= t <= b), "") if x > self.LABEL else ""
        QToolTip.showText(e.globalPosition().toPoint(), tip, self)

    def mouseReleaseEvent(self, e):
        moved = self.dragging
        self.dragging = False
        self.setCursor(Qt.PointingHandCursor)
        if self.press is not None and not moved:  # a click: play from there
            self.set_pos(self._t(e.position().x()))
            self.on_seek(self.pos)
        self.press = None


class Picture(QWidget):
    def __init__(self):
        super().__init__()
        self.image = None
        self.setMinimumSize(320, 180)

    def show_frame(self, image: QImage) -> None:
        self.image = image
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0d0f12"))
        if self.image is not None:
            img = self.image.scaled(self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            p.drawImage((self.width() - img.width()) // 2, (self.height() - img.height()) // 2, img)


def pitch_note(d: dict, T, language: str = "en") -> str:
    """How much the source audio's pitch changes without correction in this film, in cents (100 = a
    semitone): it is played at the reference's speed, so slowed down (e.g. PAL 25 -> 23.976) it sounds lower."""
    speed = float(d.get("audio_speed") or d.get("speed") or 1.0)
    if speed <= 0 or abs(speed - 1) < 1e-6:
        return T("Same speed: same pitch")
    cents = -1200 * math.log2(speed)
    text = f"{cents:+.1f}".replace("-", "−")
    if language == "es":  # (decimal comma)
        text = text.replace(".", ",")
    return T("Without correction: {0} cents").format(text)


class Player(QWidget):
    """Picture, Sync lanes and controls. Its position (pos) and whether it is open (running) are read by
    the analysis view for the playhead of the sync bar."""

    _peaks_ready = Signal()  # (from the thread that reads the peaks)

    def __init__(self, d: dict, source: str, reference: str, keep_pitch: bool, silent_gaps: bool, language: str):
        super().__init__()
        self.T = (lambda s: TEXTS_ES.get(s, s)) if language == "es" else (lambda s: s)
        self._engine_init(d, source, reference, keep_pitch, silent_gaps)
        self.setObjectName("player")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet(STYLE)
        self.picture = Picture()
        self.time = QLabel()
        self.time.setObjectName("time")
        self.bar = SyncBar(d, self.T, self.seek)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        for text, tip, fn, primary in (
            ("−10 s", "Back 10 s (←)", lambda: self.seek(self.now() - 10), False),
            ("◀ 1", "Previous frame (,)", lambda: self.step(-1), False),
            ("▶", "Play / pause (space)", self.toggle, True),
            ("1 ▶", "Next frame (.)", lambda: self.step(1), False),
            ("+10 s", "Forward 10 s (→)", lambda: self.seek(self.now() + 10), False),
            ("+1 min", "Forward 1 min (↑)", lambda: self.seek(self.now() + 60), False),
        ):
            b = QPushButton(text)
            b.setToolTip(self.T(tip))
            b.clicked.connect(fn)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            if primary:
                b.setObjectName("primary")
                b.setFixedWidth(56)
                self.play_button = b
            buttons.addWidget(b)
        buttons.addSpacing(10)
        buttons.addWidget(self.time)
        buttons.addSpacing(10)
        for text, tip, fn in (("−", "Zoom out", lambda: self.bar.zoom_at(self.bar.pos, 2)),
                              ("+", "Zoom in", lambda: self.bar.zoom_at(self.bar.pos, 0.5)),
                              (self.T("Show all"), "Show all of it in the bar", self.bar.show_all)):  # fmt: skip
            b = QPushButton(text)
            b.setToolTip(self.T(tip) + " · " + self.T("wheel over the bar: zoom; drag: move"))
            b.clicked.connect(fn)
            b.setFocusPolicy(Qt.NoFocus)
            buttons.addWidget(b)
        buttons.addStretch(1)
        # the same choice as the window's "Pitch of the source audio", but only for this player: to compare by ear
        self.pitch_box = QComboBox()
        self.pitch_box.addItem(self.T("With pitch correction"), True)
        self.pitch_box.addItem(self.T("Without pitch correction"), False)
        self.pitch_box.setCurrentIndex(0 if keep_pitch else 1)
        self.pitch_box.setFocusPolicy(Qt.NoFocus)
        self.pitch_box.setToolTip(self.T("Listen to the source audio with or without pitch correction. It only changes here: the editor and the export use the option of the main window"))
        self.pitch_box.activated.connect(lambda _i: self.set_keep_pitch(self.pitch_box.currentData()))
        self.pitch_info = QLabel(pitch_note(d, self.T, language))
        self.pitch_info.setObjectName("info")
        self.pitch_info.setToolTip(self.T("How much the pitch changes without correction in this video (a semitone is 100 cents; under about 5 cents it cannot be heard)"))
        buttons.addWidget(self.pitch_info)
        buttons.addWidget(self.pitch_box)
        panel = QFrame()
        panel.setObjectName("panel")
        inner = QVBoxLayout(panel)
        inner.setContentsMargins(12, 12, 12, 12)
        inner.setSpacing(10)
        inner.addWidget(self.picture, 1)
        inner.addWidget(self.bar)
        inner.addLayout(buttons)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.addWidget(panel)
        self.setFocusPolicy(Qt.StrongFocus)

    def set_keep_pitch(self, keep: bool) -> None:
        """With or without pitch correction, heard at once (playing: again from where it is)."""
        keep = bool(keep)
        if hasattr(self, "pitch_box") and self.pitch_box.currentData() != keep:
            self.pitch_box.blockSignals(True)
            self.pitch_box.setCurrentIndex(0 if keep else 1)
            self.pitch_box.blockSignals(False)
        if keep != self.keep_pitch:
            self.keep_pitch = keep
            if not self.paused:
                self.start(self.now())
            else:
                self._prep_timer.start()  # (the prepared sound, again with it)

    def _engine_init(self, d: dict, source: str, reference: str, keep_pitch: bool, silent_gaps: bool) -> None:
        """What plays: the two ffmpeg processes, the queues and the clock (shared with the editor's viewer)."""
        self.d, self.source, self.reference = d, source, reference
        self.keep_pitch, self.silent_gaps = keep_pitch, silent_gaps
        self.fps = float(d["reference"]["fps"])
        self.total = d["reference"]["frames"] / self.fps
        fmt = QAudioFormat()
        fmt.setSampleRate(SR)
        fmt.setChannelCount(2)
        fmt.setSampleFormat(QAudioFormat.Int16)
        self.fmt = fmt
        self.procs, self.sink, self.dev, self.size = [], None, None, None
        self.frames = queue.Queue(maxsize=48)
        self.audio = queue.Queue(maxsize=200)
        self.gen, self.paused, self.t0, self.paused_at, self.graph_end = 0, False, 0.0, 0.0, None
        self.shown = self.dropped = 0
        self.pos = 0.0
        self.src_frames = None  # the editor's viewer also shows the source (its own queue)
        # the film plays in the layout of the source audio (all its channels, for the level meters) and is
        # mixed down to the two of the sound card here
        try:
            self.layout, self.channels = graphs.source_layout(d, source)
        except (OSError, ValueError, KeyError, IndexError):
            self.layout, self.channels = "stereo", ["L", "R"]
        self.mix = graphs.stereo_matrix(self.channels)
        self.meter, self.written = deque(), 0
        self.mute = (False, True)  # A1 (the synced audio) and A2 (the whole reference audio) muted: the editor's M and S
        # the loudest sample of the ranges that play raised over their original level (so that they are
        # lowered just enough not to clip, like the export): read in the background, ready in a moment
        self.peaks, self.peaks_gen, self.peaks_ready = {}, 0, False
        self._peaks_ready.connect(self._on_peaks, Qt.QueuedConnection)
        self._read_peaks(d)
        # the sound of the paused position, prepared in advance (_prepare): the ffmpeg audio graph takes a
        # moment to give its first samples, and with it ready the sound starts as soon as play is pressed
        self.sound = None  # what reads the sound playing now: {"alive", "gen", "q"}
        self.prep = None
        self._prep_timer = QTimer(self)
        self._prep_timer.setSingleShot(True)
        self._prep_timer.setInterval(250)  # (after the playhead stops moving)
        self._prep_timer.timeout.connect(self._prepare)

    def _read_peaks(self, d: dict) -> None:
        """The peaks of the raised ranges of d, in the background (the last version asked wins)."""
        self.peaks_gen += 1
        self.peaks_ready = False
        gen = self.peaks_gen

        def read():
            try:
                peaks = graphs.raised_peaks(d, self.source, self.reference)
            except (OSError, ValueError, KeyError, IndexError):
                peaks = None
            if gen == self.peaks_gen:
                if peaks is not None:
                    self.peaks = peaks
                self.peaks_ready = True
                try:
                    self._peaks_ready.emit()
                except RuntimeError:  # (the player is gone)
                    pass

        threading.Thread(target=read, daemon=True).start()

    def _on_peaks(self) -> None:
        """The peaks are known: the sound prepared before them would play a little differently (the raised
        ranges lowered so as not to clip): prepared again."""
        if self.paused:
            self._prep_timer.start()

    def update_data(self, d: dict, t: float) -> None:
        """The editor's changes: the same player plays the new version from t (paused: the frames at t again,
        the source frame may have changed). The picture stays on screen; only the sound starts again."""
        self.d = d
        self._read_peaks(d)
        self.start(t)

    # --- the two ffmpeg processes

    def shutdown(self) -> None:
        """The player goes away: everything stops, also the sound prepared for the paused position."""
        self._prep_timer.stop()
        self._cancel_prep()
        self.stop()

    def stop(self) -> None:
        self.gen += 1
        if self.sound is not None:
            self.sound["alive"] = False
            self.sound = None
        for p in self.procs:
            try:
                p.kill()
            except OSError:
                pass
        self.procs = []
        if self.sink is not None:
            self.sink.stop()
            self.sink = None
        self.meter.clear()
        self.written = 0
        for q in (self.frames, self.audio, self.src_frames):
            if q is None:
                continue
            while not q.empty():
                q.get_nowait()

    def _frame_size(self) -> tuple:
        if self.size is None:
            r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                "stream=width,height,sample_aspect_ratio", "-of", "json", self.reference],
                               capture_output=True, text=True, creationflags=HIDDEN, check=False)  # fmt: skip
            s = json.loads(r.stdout or "{}").get("streams", [{}])[0]
            sar = s.get("sample_aspect_ratio", "1:1")
            num, den = (int(x) for x in sar.split(":")) if ":" in sar and not sar.startswith("0") else (1, 1)
            w = 1280
            h = int(round(w * s.get("height", 720) / (s.get("width", 1280) * num / den) / 2) * 2)
            self.size = (w, h)
        return self.size

    def start(self, t: float) -> None:
        """Plays (or, paused, shows the frame) from reference time t."""
        self.stop()
        t = max(0.0, min(t, self.total - 0.5))
        self.t0 = self.paused_at = self.pos = t
        if self.paused:
            self.show_still(t)
            self._prep_timer.start()
            return
        gen = self.gen
        prep, self.prep = self.prep, None
        if prep is not None and prep["key"] == self._sound_key(t) and prep["proc"].poll() is None:
            # the sound of this point was prepared while paused: it is taken over, tagged as this playback
            holder, q = prep["holder"], prep["holder"]["q"]
            with q.mutex:  # (the reading thread puts its samples under the same lock: none is lost)
                holder["gen"] = gen
                q.queue = deque((gen, data, peaks) for _g, data, peaks in q.queue)
            sound, self.graph_end, self.audio = prep["proc"], prep["graph_end"], q
        else:
            if prep is not None:
                self._kill_prep(prep)
            sound, gpath, self.graph_end = self._sound_process(t)
            holder = {"alive": True, "gen": gen, "q": self.audio}
            threading.Thread(target=self._read_audio, args=(sound, holder, gpath), daemon=True).start()
        self.sound = holder
        self.procs = [sound]
        w, h = self._frame_size()
        if stills.reader(self.reference) is not None:  # the open decoder of the paused pictures goes on playing
            threading.Thread(target=self._decode_video, args=(t, w, h, gen), daemon=True).start()
        else:
            self._video_process(t, w, h, gen)
        self._start_extra(t, gen)
        self.sink = QAudioSink(QMediaDevices.defaultAudioOutput(), self.fmt)
        self.sink.setBufferSize(BYTES_PER_SECOND // 5)
        self.dev = self.sink.start()

    def _start_extra(self, t: float, gen: int) -> None:
        """More to play from t (the editor's viewer: the source picture)."""

    # --- the sound: the ffmpeg audio graph from a point, started when playing or prepared while paused

    def _sound_key(self, t: float) -> tuple:
        """What the sound from t depends on: a prepared sound is used only if all of it is the same."""
        return (t, id(self.d), id(self.peaks), self.mute, self.keep_pitch, self.silent_gaps)

    def _sound_process(self, t: float):
        """The ffmpeg process that plays the audio graph from t: (process, graph file, where the graph ends)."""
        graph, graph_end = graphs.build_graph(self.d, self.source, self.reference, t, self.keep_pitch, self.silent_gaps,
                                              self.layout, self.peaks, self.mute)  # fmt: skip
        lines = [x for x in graph.split(";\n") if not x.startswith("movie=")]  # the picture is decoded apart
        fd, gpath = tempfile.mkstemp(prefix="shotsync_preview_", suffix=".txt")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(";\n".join(lines).replace("[out1]", "[out0]"))
        sound = subprocess.Popen(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-graph_file", gpath, "-i", "preview",
             "-f", "s16le", "-ar", str(SR), "pipe:1"],
            stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            cwd=tempfile.gettempdir(), creationflags=HIDDEN,
        )  # fmt: skip
        return sound, gpath, graph_end

    def _prepare(self) -> None:
        """Paused: the sound of the paused position started in advance (its first second waits in memory; then
        ffmpeg waits too, the pipe full). Played from there, it starts at once (start); anything else
        (another point, an edit, a mute) makes it be prepared again."""
        if not self.paused or self.paused_at >= self.total - 0.5:
            return
        key = self._sound_key(self.paused_at)
        if self.prep is not None:
            if self.prep["key"] == key and self.prep["proc"].poll() is None:
                return
            self._cancel_prep()
        try:
            proc, gpath, graph_end = self._sound_process(self.paused_at)
        except (OSError, ValueError, KeyError, IndexError):
            return  # (it plays as before, started when play is pressed)
        holder = {"alive": True, "gen": None, "q": queue.Queue(maxsize=200)}
        self.prep = {"key": key, "proc": proc, "graph_end": graph_end, "holder": holder}
        threading.Thread(target=self._read_audio, args=(proc, holder, gpath), daemon=True).start()

    @staticmethod
    def _kill_prep(prep) -> None:
        prep["holder"]["alive"] = False
        try:
            prep["proc"].kill()
        except OSError:
            pass

    def _cancel_prep(self) -> None:
        prep, self.prep = self.prep, None
        if prep is not None:
            self._kill_prep(prep)

    def _video_process(self, t0: float, w: int, h: int, gen: int, n: int | None = None) -> None:
        """The reference picture from frame n (default: the first frame at or after t0) by an ffmpeg process
        (without PyAV, or if it failed)."""
        if n is None:
            n = math.ceil(t0 * self.fps - 1e-6)  # (the frame 'ffmpeg -ss t0' gives first)
        video = subprocess.Popen(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", *hw(), "-ss", f"{frame_seek(self.reference, n, self.fps):.4f}",
             "-i", self.reference, "-map", "0:v:0", "-vf", native(self.reference) + f"scale={w}:{h},format=rgb24",
             "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"],  # each frame once (no repeated frames)
            stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=HIDDEN,
        )  # fmt: skip
        if gen != self.gen:  # (stopped meanwhile)
            video.kill()
            return
        self.procs.append(video)
        threading.Thread(target=self._read_video, args=(video, w, h, gen, n, t0), daemon=True).start()

    def _put(self, q, item, gen: int) -> None:
        while gen == self.gen:
            try:
                q.put(item, timeout=0.2)
                return
            except queue.Full:
                continue

    # Each reference frame is due at its own time, n / fps (as each source frame is, in the editor): not at t0 for
    # the first one, which starts up to a frame after t0. Otherwise the whole reference would run up to a frame early
    # against the source, a different amount at each start (visible at the cuts).

    def _decode_video(self, t0: float, w: int, h: int, gen: int) -> None:
        """The reference picture from t0 with the open decoder (video/stills), each frame once, at its own time."""
        r, n = stills.reader(self.reference), None
        try:
            token, frame = r.play_from(t0)
            while gen == self.gen and frame is not None:
                n = round((frame.time - r.start) * self.fps)  # (the frame's number, from its own time stamp)
                arr = np.ascontiguousarray(frame.to_ndarray(format="rgb24", width=w, height=h))
                self._put(self.frames, (gen, n / self.fps - t0, QImage(arr.data, w, h, w * 3, QImage.Format_RGB888).copy()), gen)
                frame = r.next_frame(token)
        except Exception:  # noqa: BLE001 - PyAV failed on this video: ffmpeg plays on from the next frame
            if r.closed or gen != self.gen:
                return
            stills.broken(self.reference)
            self._video_process(t0, w, h, gen, None if n is None else n + 1)

    def _read_video(self, p, w, h, gen, n, t0):
        size = w * h * 3
        while gen == self.gen:
            data = p.stdout.read(size)
            if len(data) < size:
                break
            self._put(self.frames, (gen, n / self.fps - t0, QImage(data, w, h, w * 3, QImage.Format_RGB888).copy()), gen)
            n += 1

    def _read_audio(self, p, holder, gpath):
        """The samples of the sound process into holder["q"], tagged holder["gen"] (the playback they belong to),
        while holder["alive"]."""
        n = len(self.channels)
        try:
            while holder["alive"]:
                data = p.stdout.read(CHUNK // 4 * 2 * n)  # the same time as a stereo chunk, in all the channels
                if len(data) < 2 * n:
                    break
                x = np.frombuffer(data[: len(data) // (2 * n) * 2 * n], np.int16).reshape(-1, n)
                # the loudest point of each channel in every 20 ms, for the level meters
                k = len(x) // METER_BLOCK * METER_BLOCK
                peaks = np.abs(x[:k].reshape(-1, METER_BLOCK, n)).max(axis=1) if k else np.abs(x).max(axis=0)[None]
                stereo = x if n == 2 and not self.mix[0, 1] else (x.astype(np.float32) @ self.mix)
                data = np.clip(np.rint(stereo), -32768, 32767).astype(np.int16).tobytes()
                while holder["alive"]:
                    try:
                        holder["q"].put((holder["gen"], data, peaks), timeout=0.2)
                        break
                    except queue.Full:
                        continue
        finally:
            try:
                p.kill()  # (stopped by the player: no ffmpeg left waiting)
            except OSError:
                pass
            Path(gpath).unlink(missing_ok=True)

    def levels(self):
        """The level of each channel at what is being heard now (dBFS, the loudest point of the last 60 ms), or
        None when it does not play."""
        if self.paused or self.sink is None:
            return None
        played = (self.now() - self.t0) * SR
        while self.meter and self.meter[0][0] + METER_BLOCK < played - 0.06 * SR:
            self.meter.popleft()
        now = [p for s, p in self.meter if s <= played]
        if not now:
            return [-90.0] * len(self.channels)
        peak = np.max(now, axis=0) / 32768.0
        return [round(float(20 * np.log10(max(v, 3.2e-5))), 1) for v in peak]

    # --- clock and picture (called by the window's timer)

    def now(self) -> float:
        if self.paused or self.sink is None:
            return self.paused_at
        played = self.sink.processedUSecs() / 1e6 - (self.sink.bufferSize() - self.sink.bytesFree()) / BYTES_PER_SECOND
        return self.t0 + max(0.0, played)

    @staticmethod
    def _latest(q, gen: int, clock: float, fps: float):
        """The last frame of queue q that is due at the clock (the earlier ones are skipped), or None, and how
        many were skipped."""
        frame, skipped = None, 0
        while not q.empty():
            g, pts, img = q.queue[0]
            if g == gen and pts > clock + 0.5 / fps:
                break
            q.get_nowait()
            if g != gen:
                continue
            if frame is not None:
                skipped += 1
            frame = img
        return frame, skipped

    def tick(self) -> None:
        self.advance()
        self.time.setText(tc(self.pos))
        if not self.bar.dragging:
            self.bar.set_pos(self.pos, follow=not self.paused)
        self.play_button.setText("▶" if self.paused else "❚❚")

    def advance(self) -> None:
        """Feeds the sound card and shows the frames that are due (called by the window's timer)."""
        if self.sink is not None and not self.paused:
            free = self.sink.bytesFree()
            while free >= CHUNK and not self.audio.empty():
                g, chunk, peaks = self.audio.get_nowait()
                if g == self.gen:
                    self.dev.write(QByteArray(chunk))
                    free -= len(chunk)
                    for p in peaks:  # each block of the meters, with the sample where it starts
                        self.meter.append((self.written, p))
                        self.written += METER_BLOCK
                    self.written += len(chunk) // 4 - len(peaks) * METER_BLOCK
            clock = self.now() - self.t0
            frame, skipped = self._latest(self.frames, self.gen, clock, self.fps)
            self.dropped += skipped
            if frame is not None:
                self.picture.show_frame(frame)
                self.shown += 1
            if self.src_frames is not None:
                frame, _ = self._latest(self.src_frames, self.gen, clock, self.fps)
                if frame is not None:
                    self.picture.show_source(frame)
            if self.graph_end is not None and self.now() >= self.graph_end - 0.1:
                self.start(self.graph_end)  # the graph ends here (too many pieces): the next part of the film
            elif self.now() >= self.total - 0.05:
                self.toggle()  # the end of the film
        self.pos = self.now()

    # --- controls

    def play_from(self, t: float) -> None:
        self.paused = False
        self.start(t)

    def toggle(self) -> None:
        if self.paused:
            self.paused = False
            self.start(self.paused_at)  # exactly where it stopped (the decoders had run ahead)
        else:
            self.paused_at = self.now()
            self.paused = True
            self.stop()
            self._prep_timer.start()

    def seek(self, t: float) -> None:
        self.start(t)

    def step(self, k: int) -> None:
        if not self.paused:
            self.toggle()
        self.paused_at = self.pos = max(0.0, min(self.total - 0.05, self.paused_at + k / self.fps))
        self.show_still(self.paused_at)

    def show_still(self, t: float) -> None:
        w, h = self._frame_size()
        r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{video_start(self.reference) + t:.4f}", "-i", self.reference,
                            "-map", "0:v:0", "-frames:v", "1", "-vf", f"scale={w}:{h},format=rgb24", "-f", "rawvideo",
                            "pipe:1"], capture_output=True, creationflags=HIDDEN, check=False)  # fmt: skip
        if len(r.stdout) >= w * h * 3:
            self.picture.show_frame(QImage(r.stdout[: w * h * 3], w, h, w * 3, QImage.Format_RGB888).copy())

    def keyPressEvent(self, e):
        k = e.key()
        actions = {
            Qt.Key_Space: self.toggle,
            Qt.Key_Left: lambda: self.seek(self.now() - 10),
            Qt.Key_Right: lambda: self.seek(self.now() + 10),
            Qt.Key_Up: lambda: self.seek(self.now() + 60),
            Qt.Key_Comma: lambda: self.step(-1),
            Qt.Key_Period: lambda: self.step(1),
        }
        if k in actions:
            actions[k]()
        else:
            super().keyPressEvent(e)
