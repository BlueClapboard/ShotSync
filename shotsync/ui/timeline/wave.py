"""The waveforms of the timeline: the peaks of each audio read in the background, and the real samples close up."""

from __future__ import annotations

import math
import threading

from .common import CHUNK, SR


class Wave:
    """The waveform of one video: 10 ms points (lowest, highest) for far away, and the real samples read
    from the original as they are needed close up (data.waveform and data.samples)."""

    def __init__(self, path: str, target: str, on_ready):
        self.path, self.target, self.on_ready = path, target, on_ready
        self.mm, self.n, self.rate, self.speed = None, 0, 100, 1.0
        self.fine: dict = {}  # chunk number -> (start, int16 samples) or None while it is read
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self) -> None:
        try:
            from ..data import PEAKS_RATE, waveform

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

            from ..data import samples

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
