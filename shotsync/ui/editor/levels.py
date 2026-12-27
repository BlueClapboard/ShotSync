"""The editor's level of the reference audio where it fills a range without source audio: the same calculation as
the export (audio/reference_level), in the background, so that what is shown and played is what is exported."""

from __future__ import annotations

import threading

from PySide6.QtCore import QTimer


class EditorLevels:
    def _levels_setup(self) -> None:
        self.level_ref = self.analysis.get("loudness") or None  # (None: an analysis from before it)
        from ...audio.extraction import trim_of

        self.source_trim = trim_of(self.level_ref)  # (the source audio that clips, lowered as a whole: dB)
        self.levels = {}  # what the level of a range depends on -> its parts (reference_level.range_level)
        self._level_reader = None
        self._level_gen = 0
        self._level_timer = QTimer(self)
        self._level_timer.setSingleShot(True)
        self._level_timer.setInterval(400)
        self._level_timer.timeout.connect(self._levels_run)
        self._levels_ready.connect(self._levels_done)
        if self.level_ref:
            self._level_timer.start()

    def _levels_schedule(self) -> None:
        if self.level_ref:
            self._level_timer.start()

    @staticmethod
    def _level_key(r) -> tuple:
        a, b, left, right, user, edge, D = r
        rnd = (lambda c: tuple(round(float(v), 6) for v in c) if c else None)  # noqa: E731
        return (round(a, 6), round(b, 6), rnd(left), rnd(right), round(user, 3), bool(edge), round(D, 6))

    def _levels_run(self) -> None:
        """The ranges whose level is not known yet, measured one after the other in the background."""
        todo = [r for r in self.model.reference_ranges() if self._level_key(r) not in self.levels]
        if not todo:
            return
        pos, s = self.model.pos, self.model.sel  # (first the one selected, then the nearest to the playhead)
        todo.sort(key=lambda r: (not (s and s.kind == "gap" and abs(s.a - r[0]) < 1e-6), min(abs(r[0] - pos), abs(r[1] - pos))))
        self._level_gen += 1
        gen, ref = self._level_gen, self.level_ref
        options = self.analysis.get("options", {})
        speed = float(self.analysis.get("audio_speed") or self.analysis.get("speed") or 1.0)

        def run():
            from ...audio.reference_level import Reader, mix_of, range_level

            try:
                if self._level_reader is None:  # (the reference audio as it is heard: with the mix of the source
                    self._level_reader = Reader(self.source, options.get("source_track") or 0, self.reference,  # audio)
                                                options.get("reference_track") or 0, speed, self.keep_pitch,
                                                self.source_trim, mix_of(ref.get("source_mix")))  # fmt: skip
                rd = self._level_reader
                for n, r in enumerate(todo):
                    if gen != self._level_gen:
                        return
                    a, b, left, right, user, edge, D = r
                    self.levels[self._level_key(r)] = range_level(rd, a, b, left, right, ref, user, edge, D)
                    if n % 4 == 3:
                        self._levels_ready.emit()
            except Exception:  # noqa: BLE001 (not measured: shown as before)
                pass
            self._levels_ready.emit()

        threading.Thread(target=run, daemon=True).start()

    def _levels_done(self) -> None:
        self._info()
        if hasattr(self, "rebuild"):
            self.rebuild.start()  # (the player plays the levels found)
        if hasattr(self, "timeline"):
            self.timeline.update()  # (and the waveform of the reference audio is drawn at them)

    def level_of(self, a: float, b: float):
        """The level of the reference audio range [a, b) as it is now: its parts, or None (not known yet, or an
        analysis from before the levels were measured)."""
        for r in self.model.reference_ranges():
            if abs(r[0] - a) < 1e-6 and abs(r[1] - b) < 1e-6:
                return self.levels.get(self._level_key(r))
        return None

    def reference_track_gain_db(self) -> float:
        """The level (dB) the whole reference audio (A2) plays and is drawn at: as loud as the source audio, with the
        gain the analysis measured for it (loudness gain_db: integrated loudness, BS.1770, with its channels; the
        same base as the export's for the reference audio). Raised, its loudest sample stays at -1 dBFS at most (its
        peak, kept with its loudness in the reference's work folder; not known: not raised). 0: no measure."""
        g = (self.analysis.get("loudness") or {}).get("gain_db")
        if g is None:
            return 0.0
        g = float(g)
        if g > 0:
            from pathlib import Path

            import numpy as np

            from ...audio.mixing import CLIP_CEILING_DB
            from ...video.reader import cache_file_track

            track = (self.analysis.get("options") or {}).get("reference_track") or 0
            try:
                with np.load(cache_file_track(Path(self.reference), ".loudness.npz", track, Path(self.reference))) as d:
                    peak = float(d["peak"])
            except (OSError, ValueError, KeyError):
                peak = float("nan")
            g = min(g, max(CLIP_CEILING_DB - peak, 0.0)) if np.isfinite(peak) else 0.0
        return g

    def level_db(self, a: float, b: float):
        """The level (dB) the reference audio range [a, b) plays at, or None (not known yet)."""
        lv = self.level_of(a, b) if hasattr(self, "levels") else None
        return float(lv["total"]) if lv else None

    def reference_levels(self) -> list:
        """[start, end, total dB] of each range whose level is known (for the player)."""
        out = []
        for r in self.model.reference_ranges():
            lv = self.levels.get(self._level_key(r))
            if lv:
                out.append([r[0], r[1], lv["total"]])
        return out
