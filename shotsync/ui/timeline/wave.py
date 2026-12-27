"""The waveforms of the timeline: the peaks of each audio read in the background, and the real samples close up."""

from __future__ import annotations

import math
import threading

from .common import CHUNK, SR


class Wave:
    """The waveform of one video, at the real level of its audio: 10 ms points (lowest, highest of all its
    channels) for far away, and the real samples of each channel read from the original as they are needed close
    up (data.waveform and data.samples): the lowest and the highest of all the channels while a pixel still holds
    several samples, and, through the samples, the wave of the channel with the most signal in the part shown."""

    def __init__(self, path: str, reference: str, on_ready):
        self.path, self.reference, self.on_ready = path, reference, on_ready
        self.mm, self.n, self.rate, self.speed = None, 0, 100, 1.0
        self.loading = True  # (being read or prepared: data.waveform can take minutes the first time; the track says so)
        self.fine: dict = {}  # chunk number -> (start, int16 samples × channels) or None while it is read
        self.sign = 1  # -1: drawn inverted, as it is heard (the polarity of the source audio: audio/polarity)
        self.lock = threading.Lock()
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self) -> None:
        try:
            from ..data import PEAKS_RATE, waveform

            data, speed = waveform(self.path, self.reference)
        except Exception:  # noqa: BLE001 (no waveform: the track says so)
            data, speed = b"", 0
        if data:
            import numpy as np

            with self.lock:
                mm = np.frombuffer(data, np.int8).reshape(-1, 2)
                self.mm = _flip_peaks(mm) if self.sign < 0 else mm
                self.n, self.rate, self.speed = len(self.mm), PEAKS_RATE, float(speed or 1.0)
        self.loading = False
        self.on_ready()

    def peak(self, u0: float, u1: float):
        """The highest level (0 to 1) of the 10 ms points between u0 and u1 s, or None (no waveform, or nothing there)."""
        with self.lock:
            if self.mm is None:
                return None
            i0, i1 = max(0, math.floor(u0 * self.rate)), min(self.n, math.ceil(u1 * self.rate))
            if i1 <= i0:
                return None
            return int(abs(self.mm[i0:i1].astype("int16")).max()) / 127

    def set_sign(self, sign: int) -> None:
        """Draws the wave inverted (sign -1) or as it is (1): what is already read and what arrives later."""
        sign = -1 if sign < 0 else 1
        with self.lock:
            if sign == self.sign:
                return
            self.sign = sign
            if self.mm is not None:
                self.mm = _flip_peaks(self.mm)
            self.fine = {c: (x[0], _flip_samples(x[1])) if x else x for c, x in self.fine.items()}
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

            from ..data import samples

            data, start, channels = samples(self.path, self.reference, c * CHUNK, CHUNK + 0.02)
            x = np.frombuffer(data, np.int16)
            x = x[: len(x) // channels * channels].reshape(-1, channels)
            with self.lock:
                self.fine[c] = (float(start), _flip_samples(x) if self.sign < 0 else x)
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

    def loudest(self, u0: float, u1: float):
        """The channel with the most signal (its highest sample) between u0 and u1, or None while a part of it is
        still being read."""
        import numpy as np

        best = None
        for c in range(math.floor(u0 / CHUNK), math.floor(u1 / CHUNK) + 1):
            x = self.chunk(c)
            if not x:
                return None
            start, data = x
            i0 = max(0, math.floor((max(u0, c * CHUNK) - start) * SR))
            i1 = min(len(data), math.ceil((min(u1, (c + 1) * CHUNK) - start) * SR))
            seg = data[i0 : max(i1, i0 + 1)]
            if len(seg):
                m = np.abs(seg.astype(np.int32)).max(axis=0)
                best = m if best is None or len(best) != len(m) else np.maximum(best, m)
        return 0 if best is None else int(best.argmax())

    def fine_sample(self, n: int, channel: int = 0):
        u = n / SR
        x = self.chunk(math.floor(u / CHUNK))
        if not x:
            return None
        start, data = x
        i = round((u - start) * SR)
        return data[i, min(channel, data.shape[1] - 1)] / 32767 if 0 <= i < len(data) else 0.0


def _flip_peaks(mm):
    """The (lowest, highest) points of an inverted wave: (-highest, -lowest)."""
    import numpy as np

    return np.stack([-mm[:, 1].astype(np.int16), -mm[:, 0].astype(np.int16)], axis=1).clip(-127, 127).astype(np.int8)


def _flip_samples(x):
    import numpy as np

    return (-x.astype(np.int32)).clip(-32767, 32767).astype(np.int16)
