"""The editor's viewer: the reference and the source picture compared (side by side, picture in picture,
wipe, overlaid, difference), playing with the synced sound or paused on exact frames. Nothing is generated:
both videos are read from the original files with their open decoders (video/stills), as in the preview
window (player).

It is a Qt widget of the editor (ui/editor); it never takes the keyboard, so the keys of the editor
stay with the timeline.
"""

from __future__ import annotations

import math
import os
import queue
import subprocess
import threading
import time

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..video import stills
from ..video.hwdec import hw, native
from ..video.origin import frame_seek, video_start
from . import editcache
from .player import HIDDEN, Player

MODES = ("side", "pip", "wipe", "overlay", "diff")
LABELS = {
    "en": ("SOURCE", "REFERENCE", "Loading…", "No source picture"),
    "es": ("FUENTE", "REFERENCIA", "Cargando…", "Sin imagen de la fuente"),
}
ACTIVE = {}  # active picture area of each video (without black bars), measured once per file
FRAMING = {}  # where the source sits on the reference frame, per pair of videos


def source_frame(d: dict, t: float) -> tuple:
    """Source frame (a number, maybe fractional) for reference time t, and whether t is inside a synced segment.
    The same rule as the frames of 'Ver' (data.source_time): outside a segment, the offset of the nearest
    earlier one."""
    fps_t, ratio = float(d["reference"]["fps"]), float(d.get("ratio", 1.0))
    fn = t * fps_t
    best, inside = None, False
    for seg in d["segments"]:
        n0, n1 = ratio * seg["a0"] + seg["offset_frames"], ratio * seg["a1"] + seg["offset_frames"]
        if n0 - 0.5 <= fn <= n1 + 0.5:
            best, inside = seg, True
            break
        if n0 <= fn or best is None:
            best = seg
    if best is None:
        return fn / ratio, False
    return (fn - best["offset_frames"]) / ratio, inside


def _pieces(d: dict, t: float, total: float):
    """From reference time t to the end: (start, end, offset in reference frames) of each part where the source
    goes on without a jump (the offset changes at the start of each segment)."""
    fps_t, ratio = float(d["reference"]["fps"]), float(d.get("ratio", 1.0))
    starts = sorted((ratio * s["a0"] + s["offset_frames"] - 0.5) / fps_t for s in d["segments"])
    cuts = [x for x in starts if x > t + 1e-6] + [total]
    a = t
    for b in cuts:
        if b - a > 1e-6:
            mid = (a + b) / 2
            off = mid * fps_t - source_frame(d, mid)[0] * ratio
            yield a, b, off
        a = b


def active_area(path: str, reference: str | None = None) -> tuple:
    """Part of the picture (fractions x0, y0, x1, y1, with square pixels) that is not black bars, from nine
    frames spread over the film: a row or column is picture when some frame lights more than a few % of it.
    Kept in the reference's work folder (editcache)."""
    if path in ACTIVE:
        return ACTIVE[path]
    if reference:
        kept = editcache.read(path, ".active.json", reference)
        if kept:
            ACTIVE[path] = tuple(kept)
            return ACTIVE[path]
        with editcache.HEAVY:
            box = active_area(path)
        editcache.write(path, ".active.json", reference, list(box))
        return box
    w, h, peak = 192, 108, None
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                       capture_output=True, text=True, creationflags=HIDDEN, check=False)  # fmt: skip
    try:
        duration = float(r.stdout.strip())
    except ValueError:
        duration = 0.0
    for k in range(1, 10):
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{duration * k / 10:.2f}", "-i", path, "-frames:v", "1",
                            "-vf", f"scale={w}:{h},format=gray", "-f", "rawvideo", "pipe:1"],
                           capture_output=True, creationflags=HIDDEN, check=False)  # fmt: skip
        if len(r.stdout) >= w * h:
            f = np.frombuffer(r.stdout[: w * h], np.uint8).reshape(h, w)
            peak = f if peak is None else np.maximum(peak, f)
    box = (0.0, 0.0, 1.0, 1.0)
    if peak is not None:
        lit = peak > 32
        rows = np.flatnonzero(lit.mean(axis=1) > 0.03)
        cols = np.flatnonzero(lit.mean(axis=0) > 0.03)
        if len(rows) > h // 4 and len(cols) > w // 4:
            box = (cols[0] / w, rows[0] / h, (cols[-1] + 1) / w, (rows[-1] + 1) / h)
    ACTIVE[path] = box
    return box


def _edges(a):
    """Size of the brightness steps (edges): the same in two gradings of the same picture."""
    gx = np.zeros_like(a)
    gy = np.zeros_like(a)
    gx[:, 1:-1] = a[:, 2:] - a[:, :-2]
    gy[1:-1] = a[2:] - a[:-2]
    return np.hypot(gx, gy)


def _resize(a, h, w):
    """Nearest-pixel resize (enough to compare edges)."""
    ys = np.clip(((np.arange(h) + 0.5) * a.shape[0] / h).astype(int), 0, a.shape[0] - 1)
    xs = np.clip(((np.arange(w) + 0.5) * a.shape[1] / w).astype(int), 0, a.shape[1] - 1)
    return a[ys][:, xs]


def estimate_framing(pairs, scales=None):
    """Where the source picture sits on the reference frame: for pairs of the same frame (reference frame in grey,
    source picture without its bars in grey), the size and position of the source that make their edges
    match best, the same for all the pairs (the median). Returns (match 0-1, source height in reference pixels,
    x, y of its top left corner), or None."""
    if scales is None:
        scales = np.exp(np.linspace(np.log(0.6), np.log(1.8), 49))
    H, W = pairs[0][0].shape
    total = {}
    for T, S in pairs:
        Te = _edges(T.astype(np.float64))
        Te -= Te.mean()
        for m in scales:
            hs = int(round(H * m))
            ws = int(round(hs * S.shape[1] / S.shape[0]))
            if hs < 8 or ws < 8:
                continue
            Se = _edges(_resize(S.astype(np.float64), hs, ws))
            Se -= Se.mean()
            n = np.linalg.norm(Se)
            if n == 0:
                continue
            Ph, Pw = H + hs, W + ws
            ft = np.fft.rfft2(Te, (Ph, Pw))
            fs = np.fft.rfft2(Se, (Ph, Pw))
            corr = np.fft.irfft2(ft * np.conj(fs), (Ph, Pw))
            # energy of the reference under the source window at each shift
            e = np.fft.irfft2(np.fft.rfft2(Te ** 2, (Ph, Pw)) * np.conj(np.fft.rfft2(np.ones((hs, ws)), (Ph, Pw))), (Ph, Pw))
            # only shifts where the overlap covers at least half of the reference
            score = corr / (n * np.sqrt(np.maximum(e, 1e-9)))
            # shift (dy,dx): source top-left at (dy,dx) in reference (negative wraps)
            dys = np.arange(Ph)
            dys = np.where(dys > H, dys - Ph, dys)
            dxs = np.arange(Pw)
            dxs = np.where(dxs > W, dxs - Pw, dxs)
            oy = np.clip(np.minimum(dys[:, None] + hs, H) - np.maximum(dys[:, None], 0), 0, None)
            ox = np.clip(np.minimum(dxs[None, :] + ws, W) - np.maximum(dxs[None, :], 0), 0, None)
            score[(oy * ox) < 0.5 * H * W] = -1
            i = np.unravel_index(np.argmax(score), score.shape)
            key = round(float(m), 4)
            total.setdefault(key, []).append((score[i], int(dys[i[0]]), int(dxs[i[1]]), hs))
    best = None
    for m, v in total.items():
        if len(v) < len(pairs):
            continue
        sc = float(np.median([x[0] for x in v]))
        if best is None or sc > best[0]:
            best = (sc, v[0][3], int(np.median([x[2] for x in v])), int(np.median([x[1] for x in v])))
    return best


class CompareView(QWidget):
    """Paints the two pictures in the chosen mode. The reference is the whole frame; the source comes already
    cut to its picture and sized to the reference's picture (src_rect, in reference pixels)."""

    def __init__(self, parent, language: str):
        super().__init__(parent)
        self.labels = LABELS.get(language, LABELS["en"])
        self.reference = self.source = None
        self.src_rect = None
        self.mode, self.alpha, self.wipe = "side", 0.5, 0.5
        self.show_src = self.show_ref = True  # the eye of the source (V2) and reference (V1) tracks
        self.src_off = False  # the reference time is outside every segment: no source picture there
        self.pip_w, self.pip_dx, self.pip_dy = 0.32, 16.0, 16.0  # width (part of the picture), from the corner
        self.drag = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.NoFocus)

    def show_frame(self, img: QImage) -> None:
        self.reference = img
        self.update()

    def show_source(self, img: QImage) -> None:
        self.source = img
        self.update()

    # --- geometry

    def _fit(self, w: float, h: float, box: QRectF) -> QRectF:
        k = min(box.width() / w, box.height() / h)
        return QRectF(box.x() + (box.width() - w * k) / 2, box.y() + (box.height() - h * k) / 2, w * k, h * k)

    def _reference_rect(self) -> QRectF:
        if self.reference is None:
            return QRectF(self.rect())
        return self._fit(self.reference.width(), self.reference.height(), QRectF(self.rect()))

    def _source_in(self, r: QRectF) -> QRectF:
        """Where the source goes over the reference drawn in r."""
        if self.reference is None or self.src_rect is None:
            return r
        k = r.width() / self.reference.width()
        x, y, w, h = self.src_rect
        return QRectF(r.x() + x * k, r.y() + y * k, w * k, h * k)

    def _pip_rect(self) -> QRectF:
        r = self._reference_rect()
        s = self.source
        aspect = (s.height() / s.width()) if s is not None and s.width() else 9 / 16
        w = max(80.0, min(r.width() * 0.9, r.width() * self.pip_w))
        h = w * aspect
        return QRectF(r.right() - self.pip_dx - w, r.bottom() - self.pip_dy - h, w, h)

    # --- painting

    def _chip(self, p: QPainter, text: str, x: float, y: float, right: bool = False) -> None:
        p.setFont(QFont("Segoe UI", 9, QFont.DemiBold))
        w = p.fontMetrics().horizontalAdvance(text) + 14
        box = QRectF(x - w if right else x, y, w, 20)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 150))
        p.drawRoundedRect(box, 5, 5)
        p.setPen(QColor("#e6e8ec"))
        p.drawText(box, Qt.AlignCenter, text)

    subtitle = ""  # the forced subtitle under the playhead (the editor's S1), over the reference picture

    def paintEvent(self, _):
        p = QPainter(self)
        self._paint_pictures(p)
        if self.subtitle and self.reference is not None:
            self._paint_subtitle(p)

    def _paint_subtitle(self, p: QPainter) -> None:
        """The line at the bottom of the reference picture, white with a dark edge, as a player shows it."""
        from PySide6.QtGui import QPainterPath

        p.setClipping(False)
        p.setOpacity(1)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        r = self._reference_rect() if self.mode != "side" else self._fit(
            self.reference.width(), self.reference.height(), QRectF((self.width() - 12) / 2 + 12, 0, (self.width() - 12) / 2, self.height()))
        font = QFont("Segoe UI")
        font.setPixelSize(max(12, round(r.height() * 0.055)))
        font.setWeight(QFont.DemiBold)
        p.setFont(font)
        fm = p.fontMetrics()
        rows = self.subtitle.split("\n")
        lh = fm.height()
        y = r.bottom() - r.height() * 0.06 - lh * (len(rows) - 1)
        path = QPainterPath()
        for row in rows:
            row = fm.elidedText(row, Qt.ElideRight, int(r.width() * 0.94))
            path.addText(QPointF(r.center().x() - fm.horizontalAdvance(row) / 2, y), font, row)
            y += lh
        p.setRenderHint(QPainter.Antialiasing)
        p.strokePath(path, QPen(QColor(0, 0, 0, 220), max(2.0, font.pixelSize() / 8), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.fillPath(path, QColor("#ffffff"))

    def _paint_pictures(self, p: QPainter) -> None:
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#0c0e12"))
        src_label, ref_label, loading, no_source = self.labels
        source = None if self.src_off else self.source  # outside the segments: no source picture
        if self.reference is None:
            p.setPen(QColor("#9aa1ad"))
            p.drawText(self.rect(), Qt.AlignCenter, loading)
            return
        if not (self.show_src and self.show_ref):  # one of the two hidden: the other one alone, whole
            img, label = (source, src_label) if self.show_src else (self.reference, ref_label) if self.show_ref else (None, "")
            if img is not None:
                r = self._fit(img.width(), img.height(), QRectF(self.rect()))
                p.drawImage(r, img)
                self._chip(p, label, r.x() + 8, r.y() + 8)
            elif self.show_src and self.src_off:
                p.setPen(QColor("#9aa1ad"))
                p.drawText(self.rect(), Qt.AlignCenter, no_source)
            return
        if self.mode == "side":
            half = (self.width() - 12) / 2
            left = QRectF(0, 0, half, self.height())
            right = QRectF(half + 12, 0, half, self.height())
            if source is not None:
                r = self._fit(source.width(), source.height(), left)
                p.drawImage(r, source)
                self._chip(p, src_label, r.x() + 8, r.y() + 8)
            elif self.src_off:
                p.setPen(QColor("#9aa1ad"))
                p.drawText(left, Qt.AlignCenter, no_source)
            r = self._fit(self.reference.width(), self.reference.height(), right)
            p.drawImage(r, self.reference)
            self._chip(p, ref_label, r.x() + 8, r.y() + 8)
            return
        r = self._reference_rect()
        p.drawImage(r, self.reference)
        s = self._source_in(r)
        p.setClipRect(r)  # a source bigger than the reference frame (the reference is a part of it) is cut to it
        if self.mode == "pip" and source is not None:
            q = self._pip_rect()
            p.drawImage(q, source)
            p.setPen(QPen(QColor("#e6e8ec"), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRect(q)
            p.setPen(Qt.NoPen)  # the handle to resize it (top left corner)
            p.setBrush(QColor("#e6e8ec"))
            p.drawPolygon([q.topLeft(), q.topLeft() + QPointF(14, 0), q.topLeft() + QPointF(0, 14)])
            self._chip(p, src_label, q.x() + 8, q.bottom() - 28)
            self._chip(p, ref_label, r.x() + 8, r.y() + 8)
        elif self.mode == "wipe" and source is not None:
            x = r.x() + r.width() * self.wipe
            p.save()
            p.setClipRect(QRectF(r.x(), r.y(), x - r.x(), r.height()))
            p.fillRect(r, QColor("#000"))
            p.drawImage(s, source)
            p.restore()
            p.setPen(QPen(QColor("#ffffff"), 2))
            p.drawLine(QPointF(x, r.y()), QPointF(x, r.bottom()))
            p.setBrush(QColor("#ffffff"))
            p.drawEllipse(QPointF(x, r.center().y()), 7, 7)
            self._chip(p, src_label, r.x() + 8, r.y() + 8)
            self._chip(p, ref_label, r.right() - 8, r.y() + 8, right=True)
        elif self.mode == "overlay" and source is not None:
            p.setOpacity(self.alpha)
            p.drawImage(s, source)
            p.setOpacity(1)
            self._chip(p, f"{src_label} {round(self.alpha * 100)} % · {ref_label}", r.x() + 8, r.y() + 8)
        elif self.mode == "diff" and source is not None:
            p.setCompositionMode(QPainter.CompositionMode_Difference)
            p.drawImage(s, source)
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
            self._chip(p, f"{src_label} − {ref_label}", r.x() + 8, r.y() + 8)

    # --- mouse: the picture in picture moves and resizes; the wipe line moves

    def _hit(self, pos):
        if self.mode == "pip" and self.source is not None and not self.src_off:
            q = self._pip_rect()
            if (pos - q.topLeft()).manhattanLength() < 22:
                return "resize"
            if q.contains(pos):
                return "move"
        if self.mode == "wipe" and self._reference_rect().contains(pos):
            return "wipe"
        return None

    def mousePressEvent(self, e):
        pos = e.position()
        what = self._hit(pos)
        if what:
            self.drag = (what, pos, self.pip_w, self.pip_dx, self.pip_dy)
            self.mouseMoveEvent(e)

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self.drag is None:
            what = self._hit(pos)
            shape = {"resize": Qt.SizeFDiagCursor, "move": Qt.SizeAllCursor, "wipe": Qt.SplitHCursor}.get(what)
            self.setCursor(shape if shape is not None else Qt.ArrowCursor)
            return
        what, start, w0, dx0, dy0 = self.drag
        r = self._reference_rect()
        if what == "wipe":
            self.wipe = min(1.0, max(0.0, (pos.x() - r.x()) / max(1.0, r.width())))
        elif what == "move":
            self.pip_dx = min(max(0.0, dx0 - (pos.x() - start.x())), r.width() - 80)
            self.pip_dy = min(max(0.0, dy0 - (pos.y() - start.y())), r.height() - 45)
        elif what == "resize":  # the bottom right corner stays where it is
            right = r.right() - self.pip_dx
            self.pip_w = min(0.9, max(0.12, (right - pos.x()) / max(1.0, r.width())))
        self.update()

    def mouseReleaseEvent(self, _):
        self.drag = None


class EditorPlayer(Player):
    """The playback of the preview (sound, reference picture, clock) plus the source picture, shown in a
    CompareView. Paused, it shows the exact frames of both videos."""

    _still = Signal(int, object, object)

    def __init__(self, d: dict, source: str, reference: str, keep_pitch: bool, silent_gaps: bool, language: str, parent):
        QWidget.__init__(self, parent)
        self._engine_init(d, source, reference, keep_pitch, silent_gaps)
        self.src_frames = queue.Queue(maxsize=48)
        self.picture = CompareView(self, language)
        self.setFocusPolicy(Qt.NoFocus)
        self.paused = True
        self.still_req = 0
        self.still_shown = 0  # the last request whose frame is on screen
        self.still_want = None  # (request, time) waiting for the worker: only the latest is kept
        self.still_busy = False
        self.still_lock = threading.Lock()
        self._still.connect(self._show_still, Qt.QueuedConnection)
        self.src_fps = float(d["source"]["fps"])
        self.ratio = float(d.get("ratio", 1.0))
        self.src_filter = None
        threading.Thread(target=self._measure, daemon=True).start()

    def resizeEvent(self, _):
        self.picture.setGeometry(self.rect())

    # --- the source, cut to its picture and sized to the reference's picture

    def _gray(self, path: str, t: float, vf: str, w: int, h: int):
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{video_start(path) + max(0.0, t):.3f}", "-i", path, "-map", "0:v:0", "-frames:v", "1",
                            "-vf", vf + f",scale={w}:{h},format=gray", "-f", "rawvideo", "pipe:1"],
                           capture_output=True, creationflags=HIDDEN, check=False)  # fmt: skip
        return np.frombuffer(r.stdout[: w * h], np.uint8).reshape(h, w) if len(r.stdout) >= w * h else None

    def _framing(self, crop: str, crop_aspect: float):
        """The source's size and position on the reference frame (in 1280-wide reference pixels), measured on
        frames of the longest synced segments, or None if they do not match clearly."""
        w, h = self._frame_size()
        segs = sorted(self.d["segments"], key=lambda g: g["reference_end"] - g["reference_start"], reverse=True)[:5]
        times = [(g["reference_start"] + g["reference_end"]) / 2 for g in segs]
        best, best_th = None, None
        for width, scales in ((192, None), (384, "fine")):
            th = int(round(width * h / w))
            sh = int(round(th * 1.1))
            pairs = []
            for t in times:
                a = source_frame(self.d, t)[0]
                if a < 0:
                    continue
                tg = self._gray(self.reference, t, "scale='trunc(iw*sar/2)*2':ih", width, th)
                sg = self._gray(self.source, a / self.src_fps, crop, max(8, int(round(sh * crop_aspect))), sh)
                if tg is not None and sg is not None:
                    pairs.append((tg, sg))
            if len(pairs) < 2:
                return None
            if scales == "fine":
                m0 = best[1] / best_th
                scales = m0 * np.exp(np.linspace(-0.04, 0.04, 17))
            found = estimate_framing(pairs, scales)
            if found is None or found[0] < 0.25:
                return None
            best, best_th = found, th
            k = w / width
        hs = best[1] * k
        return (best[2] * k, best[3] * k, hs * crop_aspect, hs)

    def _measure(self) -> None:
        w, h = self._frame_size()
        sx0, sy0, sx1, sy1 = active_area(self.source, self.reference)
        tx0, ty0, tx1, ty1 = active_area(self.reference, self.reference)
        crop = (f"scale='trunc(iw*sar/2)*2':ih,crop=trunc(iw*{sx1 - sx0:.4f}/2)*2:trunc(ih*{sy1 - sy0:.4f}/2)*2:"
                f"trunc(iw*{sx0:.4f}):trunc(ih*{sy0:.4f})")  # fmt: skip
        crop_aspect = ((sx1 - sx0) * self._aspect(self.source)) / max(1e-6, sy1 - sy0)
        key = (self.source, self.reference)
        if key not in FRAMING:  # kept in the reference's work folder for both videos as they are
            kept = editcache.read(self.source, ".framing.json", self.reference, also=self.reference)
            if kept is not None:
                FRAMING[key] = tuple(kept["framed"]) if kept["framed"] else None
        if key in FRAMING:
            framed = FRAMING[key]
        else:
            try:
                with editcache.HEAVY:
                    framed = self._framing(crop, crop_aspect)
            except Exception:  # noqa: BLE001 - only a better fit; without it, the bars rule below
                framed = None
            FRAMING[key] = framed
            framed_list = [float(v) for v in framed] if framed else None
            editcache.write(self.source, ".framing.json", self.reference, {"framed": framed_list}, also=self.reference)
        if framed is not None:
            x, y, fw, fh = framed
            fw, fh = max(2, int(round(fw / 2)) * 2), max(2, int(round(fh / 2)) * 2)
            self.picture.src_rect = (x, y, fw, fh)
            self.src_size = (fw, fh)
            self.src_crop = (sx0, sy0, sx1, sy1)
            self.src_filter = f"{crop},scale={fw}:{fh},format=rgb24"
            if self.paused:
                self._still_async(self.paused_at)
            return
        tw, th = (tx1 - tx0) * w, (ty1 - ty0) * h
        # the source picture fills the reference picture; if their shapes differ more than 10 % (another framing)
        # it keeps its own shape, centred
        sa = ((sx1 - sx0) * self._aspect(self.source)) / max(1e-6, sy1 - sy0)
        if abs(sa / (tw / th) - 1) > 0.10:
            fw, fh = (tw, tw / sa) if sa > tw / th else (th * sa, th)
        else:
            fw, fh = tw, th
        fw, fh = max(2, int(fw) // 2 * 2), max(2, int(fh) // 2 * 2)
        self.picture.src_rect = (tx0 * w + (tw - fw) / 2, ty0 * h + (th - fh) / 2, fw, fh)
        self.src_size = (fw, fh)
        self.src_crop = (sx0, sy0, sx1, sy1)
        self.src_filter = (f"scale='trunc(iw*sar/2)*2':ih,crop=trunc(iw*{sx1 - sx0:.4f}/2)*2:trunc(ih*{sy1 - sy0:.4f}/2)*2:"
                           f"trunc(iw*{sx0:.4f}):trunc(ih*{sy0:.4f}),scale={fw}:{fh},format=rgb24")  # fmt: skip
        if self.paused:
            self._still_async(self.paused_at)

    def _aspect(self, path: str) -> float:
        """Display width / height of a video."""
        import json

        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height,sample_aspect_ratio", "-of", "json", path],
                           capture_output=True, text=True, creationflags=HIDDEN, check=False)  # fmt: skip
        s = json.loads(r.stdout or "{}").get("streams", [{}])[0]
        sar = s.get("sample_aspect_ratio", "1:1")
        num, den = (int(x) for x in sar.split(":")) if ":" in sar and not sar.startswith("0") else (1, 1)
        return s.get("width", 16) * num / den / max(1, s.get("height", 9))

    def _start_extra(self, t: float, gen: int) -> None:
        if self.src_filter is not None:
            threading.Thread(target=self._read_source, args=(t, gen), daemon=True).start()

    def _read_source(self, t0: float, gen: int) -> None:
        """The source frames from reference time t0, part by part (it jumps at the start of each segment): with the
        open decoder (video/stills) or, without PyAV, an ffmpeg process per part."""
        fw, fh = self.src_size
        n = fw * fh * 3
        fps_t = self.fps
        # (the same file for both videos: one decoder cannot read two places at once, ffmpeg reads the source)
        use_av = os.path.normcase(os.path.abspath(self.source)) != os.path.normcase(os.path.abspath(self.reference)) and \
            stills.reader(self.source) is not None
        for a, b, off in _pieces(self.d, t0, self.total):
            if gen != self.gen:
                return
            first = max(0, math.ceil((a * fps_t - off) / self.ratio - 1e-6))  # first source frame of the part
            last = math.floor((b * fps_t - off) / self.ratio - 1e-6)
            if last < first:
                continue
            if use_av:
                done = self._decode_source(first, last, off, t0, gen)
                if done is True:
                    continue
                use_av, first = False, done  # (PyAV failed: ffmpeg from the frame it reached)
                if first > last or gen != self.gen:
                    continue
            p = subprocess.Popen(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", *hw(), "-ss", f"{frame_seek(self.source, first, self.src_fps):.4f}",
                 "-i", self.source, "-map", "0:v:0", "-frames:v", str(last - first + 1), "-vf", native(self.source) + self.src_filter,
                 "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"],  # each frame once (no repeated frames)
                stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=HIDDEN,
            )  # fmt: skip
            self.procs.append(p)
            k = first
            try:
                while gen == self.gen and k <= last:
                    data = p.stdout.read(n)
                    if len(data) < n:
                        break
                    img = QImage(data, fw, fh, fw * 3, QImage.Format_RGB888).copy()
                    pts = (k * self.ratio + off) / fps_t - t0
                    while gen == self.gen:
                        try:
                            self.src_frames.put((gen, pts, img), timeout=0.2)
                            break
                        except queue.Full:
                            continue
                    k += 1
            finally:
                p.kill()

    def _decode_source(self, first: int, last: int, off: float, t0: float, gen: int):
        """Source frames first..last of one part with the open decoder: True, or the frame where PyAV failed."""
        r, k = stills.reader(self.source), first
        try:
            token, frame = r.play_from(max(0.0, (first - 0.5) / self.src_fps))
            while gen == self.gen and k <= last and frame is not None:
                img = self._fit_source(frame)
                pts = (k * self.ratio + off) / self.fps - t0
                self._put(self.src_frames, (gen, pts, img), gen)
                k += 1
                if k <= last:
                    frame = r.next_frame(token)
            return True
        except Exception:  # noqa: BLE001
            if not r.closed:
                stills.broken(self.source)
            return k

    def advance(self) -> None:
        super().advance()
        if not self.paused:  # playing: no source picture outside the segments
            self._source_here(source_frame(self.d, self.pos)[1])

    def _source_here(self, inside: bool) -> None:
        if self.picture.src_off == inside:
            self.picture.src_off = not inside
            self.picture.update()

    # --- paused: the exact frames of both videos. One worker reads them, one at a time, always the latest
    # time asked: dragging the playhead never piles up ffmpeg processes, and every frame read is shown.

    def show_still(self, t: float) -> None:
        self._still_async(t)

    def preview_picture(self, d: dict, t: float) -> None:
        """While a clip of V2 is dragged in the editor (paused): the source frame at t with the segments as they are
        now, at once (the sound takes the change when the mouse lets go: update_data)."""
        if not self.paused:
            return
        self.d = d
        self.scrub(t)

    def scrub(self, t: float) -> None:
        """The playhead being dragged (like Premiere while scrubbing): the pictures follow the mouse, at most ~25 a
        second (exact frames with PyAV; key frames with ffmpeg processes, the exact one when the mouse lets go)."""
        self._still_async(t, fast=True)

    def _still_async(self, t: float, fast: bool = False) -> None:
        with self.still_lock:
            self.still_req += 1
            self.still_want = (self.still_req, t, fast)
            if self.still_busy:
                return
            self.still_busy = True
        threading.Thread(target=self._still_worker, daemon=True).start()

    def _still_worker(self) -> None:
        while True:
            with self.still_lock:
                if self.still_want is None:
                    self.still_busy = False
                    return
                req, t, fast = self.still_want
                self.still_want = None
            began = time.monotonic()
            try:
                self._grab_still(req, t, fast)
            except Exception:  # (a frame that cannot be read: the next one is still read)
                pass
            if fast:  # dragging: at most ~25 pictures a second with an open decoder, ~10 with ffmpeg processes
                rest = (0.04 if stills.available() else 0.1) - (time.monotonic() - began)
                while rest > 0:
                    with self.still_lock:
                        if self.still_want is not None and not self.still_want[2]:
                            break
                    time.sleep(min(rest, 0.02))
                    rest -= 0.02

    def _grab_still(self, req: int, t: float, fast: bool = False) -> None:
        """The frames of both videos at reference time t, with the open decoders (video/stills): the exact frames,
        also while the playhead is dragged. Without PyAV, an ffmpeg process each; then, dragging (fast), only the
        key frame near t is decoded (one picture instead of all those from the key frame on)."""
        w, h = self._frame_size()
        n = int(t * self.fps + 1e-6)  # the frame that starts at or before t (half a frame earlier: see compare_frames)
        ref_t = max(0.0, (n - 0.5) / self.fps)
        src_t = None
        if self.src_filter is not None:
            a = int(round(source_frame(self.d, n / self.fps)[0]))
            src_t = max(0.0, (a - 0.5) / self.src_fps) if a >= 0 else None
        ref = self._still_reference(ref_t, w, h, fast)
        src = self._still_source(src_t, fast) if src_t is not None else None
        self._still_inside = (req, source_frame(self.d, n / self.fps)[1])
        try:
            self._still.emit(req, ref, src)
        except RuntimeError:  # the viewer was replaced meanwhile (the editor's changes): nothing to show
            pass

    @staticmethod
    def _decoded(path: str, t: float):
        """The frame of the open decoder of path at t (None: PyAV cannot read it, ffmpeg does; False: past the end)."""
        r = stills.reader(path)
        if r is None:
            return None
        try:
            frame = r.exact(t)
            return frame if frame is not None else False
        except Exception:  # noqa: BLE001 - PyAV failed on this video: ffmpeg reads it from now on
            if not r.closed:  # (closed meanwhile, the editor going away: not the video's fault)
                stills.broken(path)
            return None

    @staticmethod
    def _qimage(arr) -> QImage:
        arr = np.ascontiguousarray(arr)
        h, w = arr.shape[:2]
        return QImage(arr.data, w, h, w * 3, QImage.Format_RGB888).copy()

    def _still_reference(self, t: float, w: int, h: int, fast: bool):
        frame = self._decoded(self.reference, t)
        if frame is False:
            return None
        if frame is not None:
            try:
                return self._qimage(frame.to_ndarray(format="rgb24", width=w, height=h))
            except Exception:  # noqa: BLE001
                stills.broken(self.reference)
        return self._ffmpeg_reference(t, w, h, fast)

    def _still_source(self, t: float, fast: bool):
        """The source frame at t, cut to its picture (src_crop) and sized as src_size, like src_filter."""
        frame = self._decoded(self.source, t)
        if frame is False:
            return None
        if frame is not None:
            try:
                return self._fit_source(frame)
            except Exception:  # noqa: BLE001
                stills.broken(self.source)
        return self._ffmpeg_source(t, fast)

    def _fit_source(self, frame) -> QImage:
        """A decoded source frame cut to its picture (src_crop) and sized as src_size, like src_filter."""
        import cv2

        fw, fh = self.src_size
        sx0, sy0, sx1, sy1 = self.src_crop
        kx, ky = fw / max(1.0, frame.width * (sx1 - sx0)), fh / max(1.0, frame.height * (sy1 - sy0))
        W, H = max(2, round(frame.width * kx)), max(2, round(frame.height * ky))  # (sized first: less to convert)
        arr = frame.to_ndarray(format="rgb24", width=W, height=H)
        x0, y0 = int(W * sx0), int(H * sy0)
        part = arr[y0 : y0 + max(1, round(H * (sy1 - sy0))), x0 : x0 + max(1, round(W * (sx1 - sx0)))]
        if part.shape[1] != fw or part.shape[0] != fh:
            part = cv2.resize(part, (fw, fh), interpolation=cv2.INTER_AREA)
        return self._qimage(part)

    def _ffmpeg_reference(self, t: float, w: int, h: int, fast: bool):
        quick = ["-threads", "2", "-skip_frame", "nokey"] if fast else []
        r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", *quick, "-ss", f"{video_start(self.reference) + t:.4f}",
                            "-i", self.reference, "-map", "0:v:0", "-frames:v", "1", "-vf", f"scale={w}:{h},format=rgb24",
                            "-f", "rawvideo", "pipe:1"], capture_output=True, creationflags=HIDDEN, check=False)  # fmt: skip
        return QImage(r.stdout[: w * h * 3], w, h, w * 3, QImage.Format_RGB888).copy() if len(r.stdout) >= w * h * 3 else None

    def _ffmpeg_source(self, t: float, fast: bool):
        quick = ["-threads", "2", "-skip_frame", "nokey"] if fast else []
        fw, fh = self.src_size
        r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", *quick, "-ss", f"{video_start(self.source) + t:.4f}", "-i", self.source,
                            "-map", "0:v:0", "-frames:v", "1", "-vf", self.src_filter, "-f", "rawvideo", "pipe:1"],
                           capture_output=True, creationflags=HIDDEN, check=False)  # fmt: skip
        return QImage(r.stdout[: fw * fh * 3], fw, fh, fw * 3, QImage.Format_RGB888).copy() if len(r.stdout) >= fw * fh * 3 else None

    def _show_still(self, req: int, ref, src) -> None:
        if req <= self.still_shown or not self.paused:  # (an older frame, or playing again meanwhile)
            return
        self.still_shown = req
        if ref is not None:
            self.picture.show_frame(ref)
        r, inside = getattr(self, "_still_inside", (None, True))
        if r == req:
            self._source_here(inside)
        self.picture.show_source(src)

    # --- for the editor window

    def set_tracks(self, t: dict) -> None:
        """The eye and the mute of the tracks: which pictures are shown, which audio is heard (a change of the
        audio plays again from where it is)."""
        self.picture.show_src, self.picture.show_ref = bool(t.get("show_src", True)), bool(t.get("show_ref", True))
        self.picture.update()
        mute = (bool(t.get("mute_src")), bool(t.get("mute_ref")))
        if mute != self.mute:
            self.mute = mute
            if not self.paused:
                self.start(self.now())
            else:
                self._prep_timer.start()  # (the prepared sound, again with the new mute)

    def set_view(self, mode: str, alpha: float) -> None:
        if mode in MODES:
            self.picture.mode = mode
        self.picture.alpha = min(1.0, max(0.0, alpha))
        self.picture.update()

    def status(self) -> dict:
        a, inside = source_frame(self.d, self.pos)
        return {"playing": not self.paused, "pos": self.pos, "src_t": int(round(a)) / self.src_fps, "inside": inside,
                "levels": self.levels(), "channels": self.channels}  # fmt: skip
