"""The frames of a video, at any moment, quickly: the editor's pictures while paused, while the playhead is
dragged and while it plays (as a professional editor does it). Each video keeps one decoder open (PyAV, the ffmpeg libraries in
Python), on the graphics card's video decoder when it can (Windows: Direct3D 11; macOS: VideoToolbox), instead
of starting an ffmpeg process for every picture:

- exact: the first frame at or after a time, as 'ffmpeg -ss t' gives it. A time a little after the last frame
  read is reached by decoding on from there, without seeking (stepping frame by frame, dragging forward).
  Measured on a 1080p Blu-ray (H.264): 45-95 ms for a frame anywhere on the graphics card (the processor stays
  free), 1-2 ms for the next frame; fast enough for exact frames while the playhead is dragged.
- play_from / next_frame: the frames in order from a time, for playback (the same open decoder: playing starts
  at once, and goes on from the frame shown while paused). (Decoding only
  the key frame was slower there, and gave a later frame: its key frames are not where the index says.)

PyAV (the av package, Python 3.12 or later) is a dependency of the program: the windows refuse to open without
it and say how to install it (missing()). If one video cannot be read with it (an unusual format), reader() gives
None for that video and the editor reads its frames with an ffmpeg process. The Performance setting "hardware
decoding" (resources.hw_decode) turns the graphics card off here too."""

from __future__ import annotations

import sys
import threading
from collections import OrderedDict

from ..resources import hw_decode
from .origin import video_start

FORWARD = 1.5  # s: a frame up to this much after the last one read is reached by decoding on, without seeking
_KEEP = 4  # decoders kept open (the source and the reference of the last films opened)
_READERS: OrderedDict = OrderedDict()
_LOCK = threading.Lock()
_BROKEN: set = set()  # videos PyAV could not read: ffmpeg reads them


def available() -> bool:
    try:
        import av  # noqa: F401
    except Exception:  # noqa: BLE001 - not installed, or its libraries cannot load
        return False
    return True


def missing() -> str | None:
    """The command that installs PyAV in this Python if it is not there (for the message of the windows), or None.
    (pythonw has no console: the command names the python next to it.)"""
    if available():
        return None
    exe = sys.executable
    if exe.lower().endswith("pythonw.exe"):
        exe = exe[: -len("pythonw.exe")] + "python.exe"
    return f'"{exe}" -m pip install av' if " " in exe else f"{exe} -m pip install av"


def _device() -> str | None:
    """The graphics card's decoder of this system in PyAV's own ffmpeg, or None (the processor)."""
    if not hw_decode():
        return None
    if sys.platform == "win32":
        return "d3d11va"
    if sys.platform == "darwin":
        return "videotoolbox"
    return None  # Linux: PyAV's own ffmpeg has none (vaapi/cuda need an ffmpeg built for them)


def reader(path: str) -> StillReader | None:
    """The open decoder of a video (opened the first time), or None if PyAV cannot read it."""
    key = str(path)
    with _LOCK:
        if key in _BROKEN:
            return None
        r = _READERS.get(key)
        if r is not None:
            _READERS.move_to_end(key)
            return r
    if not available():
        return None
    try:
        r = StillReader(key)
    except Exception:  # noqa: BLE001 - a format or a file PyAV cannot open: ffmpeg reads it
        from .. import applog

        applog.log.warning("PyAV could not open %s: ffmpeg reads it", key, exc_info=True)
        with _LOCK:
            _BROKEN.add(key)
        return None
    with _LOCK:
        _READERS[key] = r
        while len(_READERS) > _KEEP:
            _, old = _READERS.popitem(last=False)
            old.close()
    return r


def broken(path: str) -> None:
    """PyAV failed while reading this video: it is closed and ffmpeg reads it from now on."""
    key = str(path)
    from .. import applog

    applog.log.warning("PyAV could not read %s: ffmpeg reads it from now on", key, exc_info=sys.exc_info()[0] is not None)
    with _LOCK:
        _BROKEN.add(key)
        r = _READERS.pop(key, None)
    if r is not None:
        r.close()


def close_all() -> None:
    """The decoders are closed (the editor goes away); in the background, after any frame being read."""
    with _LOCK:
        old = list(_READERS.values())
        _READERS.clear()
    if old:
        threading.Thread(target=lambda: [r.close() for r in old], daemon=True).start()


class StillReader:
    """One video's first picture stream with its decoder open. Used by one thread at a time (its own lock)."""

    def __init__(self, path: str):
        import av

        self.lock = threading.Lock()
        self.closed = False
        device = _device()
        self.container = None
        if device:
            try:
                from av.codec.hwaccel import HWAccel

                self.container = av.open(path, hwaccel=HWAccel(device_type=device, allow_software_fallback=True))
                self.hw = device
            except Exception:  # noqa: BLE001 - an older PyAV, or no such decoder: the processor
                self.container = None
        if self.container is None:
            self.container = av.open(path)
            self.hw = None
        self.stream = self.container.streams.video[0]
        ctx = self.stream.codec_context
        try:
            ctx.thread_type = "AUTO"  # (on the processor: frames decoded in parallel, as ffmpeg does)
        except Exception:  # noqa: BLE001
            pass
        self.tb = float(self.stream.time_base)
        # the times asked count from the first picture (frame f at f/fps, as the analysis counts the frames):
        # the start of the file plus where its picture starts in it (video.origin)
        st = self.container.start_time  # (µs)
        self.start = (st / 1_000_000 if st is not None else 0.0) + video_start(path)
        self.fps = float(self.stream.average_rate or self.stream.guessed_rate or 24)
        self.packets = None  # the demuxer, where it is
        self.pending = []  # frames decoded and not handed out yet
        self.last = None  # the last frame handed out, and the one before it (its time tells which frame comes next)
        self.prev_time = None
        self.flowing = False  # the decoder can go on from the last frame (after a seek)
        self.owner = None  # the playback reading the frames in order (play_from); any other read ends it

    def close(self) -> None:
        with self.lock:
            self.closed = True
            try:
                self.container.close()
            except Exception:  # noqa: BLE001
                pass

    # --- decoding

    def _seek(self, t: float) -> None:
        """To the key frame at or before file time t (the decoder starts again from there)."""
        self.container.seek(max(0, int(t / self.tb)), stream=self.stream, backward=True, any_frame=False)
        self.packets = self.container.demux(self.stream)
        self.pending = []
        self.last = self.prev_time = None
        self.flowing = True

    def _next(self):
        """The next frame in order, or None at the end of the video."""
        while not self.pending:
            if self.packets is None:
                self.packets = self.container.demux(self.stream)
            try:
                packet = next(self.packets)
            except StopIteration:
                return None
            self.pending = [f for f in packet.decode() if f.pts is not None]
            if packet.size == 0 and not self.pending:  # (the end: the decoder gave back all it had)
                return None
        frame = self.pending.pop(0)
        self.prev_time = self.last.time if self.last is not None else None
        self.last = frame
        return frame

    def exact(self, t: float):
        """The first frame at or after video time t (s from 0, like 'ffmpeg -ss t'), or None past the end."""
        with self.lock:
            self.owner = None
            return self._exact(t)

    def play_from(self, t: float):
        """Playback: the first frame at or after t, and a token for next_frame (the frames that follow, in order).
        Another read (another playback, a frame while paused) takes the decoder: next_frame then gives None."""
        with self.lock:
            token = self.owner = object()
            return token, self._exact(t)

    def next_frame(self, token):
        """The next frame of the playback of token, or None (the end of the video, or the decoder was taken)."""
        with self.lock:
            return self._next() if token is self.owner else None

    def _exact(self, t: float):
        """(with the lock held)"""
        want = self.start + t
        last = self.last
        if self.flowing and last is not None:
            if last.time >= want - 1e-6 and (self.prev_time is None or self.prev_time < want - 1e-6):
                return last  # (the same frame again)
            if last.time < want <= last.time + FORWARD:
                return self._decode_to(want)
        self._seek(want)
        frame = self._decode_to(want)
        if frame is not None and self.prev_time is None and frame.time > want + 1.0 / self.fps:
            self._seek(want - 5.0)  # (the key frame found was after t: the index of the file is coarse)
            frame = self._decode_to(want)
        return frame

    def _decode_to(self, want: float):
        while True:
            frame = self._next()
            if frame is None or frame.time >= want - 1e-6:
                return frame
